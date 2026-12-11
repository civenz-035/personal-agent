"""M1-M5 AgentLoop: bounded loop with tools, memory, HITL security gate, retries & streaming."""
import asyncio
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional
from uuid import uuid4

from app.core.types import AgentEvent, AgentEventType, AgentResult, AgentStep, ToolExecutionRecord
from app.core.prompt_files import PromptFiles, get_prompt_files
from app.memory.context import ContextManager
from app.observability.retry import RetryPolicy, with_retry
from app.observability.tracer import RunTrace, SQLiteTraceStore, StepTrace
from app.providers.base import BaseProvider, ProviderResponse, ToolCall
from app.security.policy import RiskLevel, SecurityPolicy

ToolExecutor = Callable[[ToolCall], Awaitable[str]]
ToolRiskLookup = Callable[[str], RiskLevel]

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful personal AI agent. "
    "Use the available tools when needed, and give a clear final answer when done. "
    "For files, prefer the dedicated tools (write_file, read_file, list_dir, "
    "search_text) over shell commands; only use run_command when no file tool fits."
)


class AgentLoop:
    """Bounded ReAct-style agent runtime loop with HITL security gate and observability."""

    def __init__(
        self,
        provider: BaseProvider,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        workspace_context: str = "",
        memory_context: str = "",
        skills_context: str = "",
        max_steps: int = 5,
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_executor: Optional[ToolExecutor] = None,
        context_manager: Optional[ContextManager] = None,
        security_policy: Optional[SecurityPolicy] = None,
        tool_risk_lookup: Optional[ToolRiskLookup] = None,
        retry_policy: Optional[RetryPolicy] = None,
        trace_store: Optional[SQLiteTraceStore] = None,
        session_id: Optional[str] = None,
        on_event: Optional[Callable[[AgentEvent], Awaitable[None]]] = None,
        run_id: Optional[str] = None,
        run_timeout_sec: Optional[float] = None,
        cancel_event: Optional[asyncio.Event] = None,
        prompt_files: Optional[PromptFiles] = None,
    ):
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        self.provider = provider
        self.system_prompt = system_prompt
        self.workspace_context = workspace_context
        self.memory_context = memory_context
        self.skills_context = skills_context
        self.max_steps = max_steps
        self.tools = tools
        self.tool_executor = tool_executor
        self.context_manager = context_manager or ContextManager()
        self.context_history_count = 0
        self.security_policy = security_policy
        self.tool_risk_lookup = tool_risk_lookup
        self.retry_policy = retry_policy or RetryPolicy()
        self.trace_store = trace_store
        self.session_id = session_id
        self.on_event = on_event
        self.run_id = run_id
        self.run_timeout_sec = run_timeout_sec
        self.cancel_event = cancel_event
        self.prompt_files = prompt_files

    def _core_rules(self) -> str:
        """Merge the built-in prompt with the operator's SOUL.md and AGENTS.md."""
        try:
            files = self.prompt_files or get_prompt_files()
            extra = files.section().strip()
        except Exception:  # pragma: no cover - a broken prompt file must not break runs
            extra = ""
        if not extra:
            return self.system_prompt
        return f"{self.system_prompt}\n\n{extra}"

    async def _emit(
        self,
        event: AgentEventType,
        step_number: int = 0,
        **data: Any,
    ) -> None:
        if self.on_event is not None:
            await self.on_event(
                AgentEvent(event=event, step_number=step_number, data=data)
            )

    def _get_risk_level(self, tool_name: str) -> RiskLevel:
        if self.tool_risk_lookup is None:
            return RiskLevel.READ_ONLY
        return self.tool_risk_lookup(tool_name)

    async def _execute_tool(self, tool_call: ToolCall) -> ToolExecutionRecord:
        """Run a single tool call safely, returning an error observation on failure."""
        if self.security_policy is not None:
            decision = self.security_policy.evaluate(
                tool_call.name, self._get_risk_level(tool_call.name)
            )
            if decision == "deny":
                return ToolExecutionRecord(
                    tool_call_id=tool_call.id,
                    name=tool_call.name,
                    output=f"Error: tool '{tool_call.name}' is blocked by security policy.",
                    is_error=True,
                )

        if self.tool_executor is None:
            return ToolExecutionRecord(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output=f"Error: no tool_executor configured to run '{tool_call.name}'.",
                is_error=True,
            )
        try:
            output = self.context_manager.cap_tool_output(
                str(await self.tool_executor(tool_call))
            )
            return ToolExecutionRecord(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output=output,
                is_error=False,
            )
        except Exception as exc:
            return ToolExecutionRecord(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output=f"Error executing '{tool_call.name}': {exc}",
                is_error=True,
            )

    def _requires_approval(self, tool_calls: List[ToolCall]) -> bool:
        """Return True if any tool call in this batch requires HITL approval."""
        if self.security_policy is None:
            return False
        for tc in tool_calls:
            decision = self.security_policy.evaluate(
                tc.name, self._get_risk_level(tc.name)
            )
            if decision == "require_approval":
                return True
        return False

    async def _execute_tool_batch(
        self,
        step_num: int,
        tool_calls: List[ToolCall],
        messages: List[Dict[str, Any]],
        assistant_content: Optional[str] = None,
    ) -> AgentStep:
        """Execute a batch of tool calls and append tool observations to messages."""
        records: List[ToolExecutionRecord] = []
        for tc in tool_calls:
            await self._emit(
                "tool_call",
                step_number=step_num,
                tool_call_id=tc.id,
                name=tc.name,
                arguments=tc.arguments,
            )
            record = await self._execute_tool(tc)
            records.append(record)
            await self._emit(
                "tool_result",
                step_number=step_num,
                tool_call_id=tc.id,
                name=tc.name,
                output=record.output,
                is_error=record.is_error,
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "name": tc.name,
                    "content": record.output,
                }
            )
        return AgentStep(
            step_number=step_num,
            assistant_content=assistant_content,
            tool_calls=tool_calls,
            tool_results=records,
        )

    def _finalize_trace(
        self,
        trace_id: str,
        model: str,
        stop_reason: str,
        total_steps: int,
        run_start: float,
        step_traces: List[StepTrace],
    ) -> Dict[str, int]:
        """Aggregate usage, save RunTrace if trace_store is configured, and return usage."""
        prompt_tokens = sum(s.prompt_tokens for s in step_traces)
        completion_tokens = sum(s.completion_tokens for s in step_traces)
        total_tokens = sum(s.total_tokens for s in step_traces)
        total_latency_ms = (time.perf_counter() - run_start) * 1000.0

        if self.trace_store is not None:
            self.trace_store.save(
                RunTrace(
                    trace_id=trace_id,
                    session_id=self.session_id,
                    model=model,
                    stop_reason=stop_reason,
                    total_steps=total_steps,
                    total_latency_ms=total_latency_ms,
                    total_prompt_tokens=prompt_tokens,
                    total_completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    steps=step_traces,
                )
            )

        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }

    async def _complete_step(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str],
        temperature: float,
        max_tokens: int,
        step_num: int,
    ) -> "ProviderResponse":
        """Call the provider, forwarding text tokens when live events are enabled."""
        stream_method = getattr(self.provider, "complete_stream", None)
        if self.on_event is None or stream_method is None:
            return await with_retry(
                lambda: self.provider.complete(
                    messages=messages,
                    tools=self.tools,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                ),
                policy=self.retry_policy,
            )

        emitted = {"any": False}

        async def _forward(text: str) -> None:
            if not text:
                return
            emitted["any"] = True
            await self._emit("token", step_number=step_num, text=text)

        try:
            return await stream_method(
                messages=messages,
                tools=self.tools,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                on_delta=_forward,
            )
        except Exception:
            # A failed stream cannot be replayed without duplicating text.
            # Fall back only when nothing reached the user yet.
            if emitted["any"]:
                raise
            return await with_retry(
                lambda: self.provider.complete(
                    messages=messages,
                    tools=self.tools,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                ),
                policy=self.retry_policy,
            )

    async def _run_steps(
        self,
        start_step: int,
        messages: List[Dict[str, Any]],
        steps: List[AgentStep],
        model: Optional[str],
        temperature: float,
        max_tokens: int,
    ) -> AgentResult:
        """Shared step loop used by both run() and resume()."""
        trace_id = uuid4().hex
        run_id = self.run_id or trace_id
        run_start = time.perf_counter()
        step_traces: List[StepTrace] = []
        last_model = model or self.provider.default_model

        await self._emit(
            "run_started",
            step_number=0,
            run_id=run_id,
            trace_id=trace_id,
            model=last_model,
            max_steps=self.max_steps,
        )

        async def _step_loop() -> AgentResult:
            nonlocal last_model
            for step_num in range(start_step, self.max_steps + 1):
                if self.cancel_event is not None and self.cancel_event.is_set():
                    raise asyncio.CancelledError("Run cancelled")

                await self._emit("step_started", step_number=step_num)
                llm_start = time.perf_counter()
                response = await self._complete_step(
                    messages=messages,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    step_num=step_num,
                )
                llm_latency_ms = (time.perf_counter() - llm_start) * 1000.0

                last_model = response.model
                assistant_msg = response.message
                messages.append(assistant_msg.to_openai_dict())

                usage_raw = response.usage or {}
                p_tok = int(usage_raw.get("prompt_tokens", 0) or 0)
                c_tok = int(usage_raw.get("completion_tokens", 0) or 0)
                t_tok = int(usage_raw.get("total_tokens", p_tok + c_tok) or 0)

                # Stop condition 1: No tool calls -> LLM produced the final answer
                if not assistant_msg.tool_calls:
                    steps.append(
                        AgentStep(
                            step_number=step_num,
                            assistant_content=assistant_msg.content,
                        )
                    )
                    step_traces.append(
                        StepTrace(
                            step_number=step_num,
                            llm_latency_ms=llm_latency_ms,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                            total_tokens=t_tok,
                        )
                    )
                    usage = self._finalize_trace(
                        trace_id, last_model, "final_answer", step_num, run_start, step_traces
                    )
                    result = AgentResult(
                        answer=assistant_msg.content or "",
                        stop_reason="final_answer",
                        total_steps=step_num,
                        model=last_model,
                        run_id=run_id,
                        trace_id=trace_id,
                        usage=usage,
                        steps=steps,
                        messages=messages,
                    )
                    await self._emit(
                        "final_answer",
                        step_number=step_num,
                        answer=result.answer,
                        run_id=run_id,
                        trace_id=trace_id,
                        usage=usage,
                    )
                    return result

                # Stop condition 1b: malformed tool arguments. Asking a human to
                # approve broken JSON is meaningless, so return the parse error as
                # an observation and let the model retry with valid arguments.
                if any(
                    "_raw_invalid_json" in tc.arguments
                    for tc in assistant_msg.tool_calls
                ):
                    records: List[ToolExecutionRecord] = []
                    for tc in assistant_msg.tool_calls:
                        await self._emit(
                            "tool_call",
                            step_number=step_num,
                            tool_call_id=tc.id,
                            name=tc.name,
                            arguments=tc.arguments,
                        )
                        raw = tc.arguments.get("_raw_invalid_json")
                        if raw is None:
                            output = (
                                "Error: not executed because another tool call in "
                                "this step had malformed JSON arguments."
                            )
                        else:
                            output = (
                                f"Error: arguments for '{tc.name}' were not valid "
                                f"JSON: {str(raw)[:300]} - call the tool again with "
                                "a complete JSON object."
                            )
                        record = ToolExecutionRecord(
                            tool_call_id=tc.id,
                            name=tc.name,
                            output=output,
                            is_error=True,
                        )
                        records.append(record)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "content": output,
                            }
                        )
                        await self._emit(
                            "tool_result",
                            step_number=step_num,
                            tool_call_id=tc.id,
                            name=tc.name,
                            output=output,
                            is_error=True,
                        )
                    steps.append(
                        AgentStep(
                            step_number=step_num,
                            assistant_content=assistant_msg.content,
                            tool_calls=assistant_msg.tool_calls,
                            tool_results=records,
                        )
                    )
                    step_traces.append(
                        StepTrace(
                            step_number=step_num,
                            llm_latency_ms=llm_latency_ms,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                            total_tokens=t_tok,
                            tool_calls=[tc.name for tc in assistant_msg.tool_calls],
                        )
                    )
                    continue

                # Stop condition 2: Security Gate requires Human-in-the-Loop approval
                if self._requires_approval(assistant_msg.tool_calls):
                    step_traces.append(
                        StepTrace(
                            step_number=step_num,
                            llm_latency_ms=llm_latency_ms,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                            total_tokens=t_tok,
                            tool_calls=[tc.name for tc in assistant_msg.tool_calls],
                        )
                    )
                    usage = self._finalize_trace(
                        trace_id,
                        last_model,
                        "awaiting_approval",
                        step_num,
                        run_start,
                        step_traces,
                    )
                    result = AgentResult(
                        answer="Paused: awaiting human approval for pending tool call(s).",
                        stop_reason="awaiting_approval",
                        total_steps=step_num,
                        model=last_model,
                        run_id=run_id,
                        trace_id=trace_id,
                        usage=usage,
                        pending_tool_calls=assistant_msg.tool_calls,
                        steps=steps,
                        messages=messages,
                    )
                    await self._emit(
                        "awaiting_approval",
                        step_number=step_num,
                        run_id=run_id,
                        trace_id=trace_id,
                        pending_tool_calls=[
                            tc.model_dump() for tc in assistant_msg.tool_calls
                        ],
                    )
                    return result

                # Act + Observe
                tool_start = time.perf_counter()
                step_record = await self._execute_tool_batch(
                    step_num=step_num,
                    tool_calls=assistant_msg.tool_calls,
                    messages=messages,
                    assistant_content=assistant_msg.content,
                )
                tool_latency_ms = (time.perf_counter() - tool_start) * 1000.0
                steps.append(step_record)

                step_traces.append(
                    StepTrace(
                        step_number=step_num,
                        llm_latency_ms=llm_latency_ms,
                        prompt_tokens=p_tok,
                        completion_tokens=c_tok,
                        total_tokens=t_tok,
                        tool_calls=[tc.name for tc in assistant_msg.tool_calls],
                        tool_errors=sum(1 for r in step_record.tool_results if r.is_error),
                        tool_latency_ms=tool_latency_ms,
                    )
                )

            # Stop condition 3: Bounded loop guard
            usage = self._finalize_trace(
                trace_id, last_model, "max_steps", self.max_steps, run_start, step_traces
            )
            result = AgentResult(
                answer="Stopped: reached max_steps without a final answer.",
                stop_reason="max_steps",
                total_steps=self.max_steps,
                model=last_model,
                run_id=run_id,
                trace_id=trace_id,
                usage=usage,
                steps=steps,
                messages=messages,
            )
            await self._emit(
                "max_steps",
                step_number=self.max_steps,
                answer=result.answer,
                run_id=run_id,
                trace_id=trace_id,
                usage=usage,
            )
            return result

        try:
            if self.run_timeout_sec is not None:
                return await asyncio.wait_for(_step_loop(), timeout=self.run_timeout_sec)
            return await _step_loop()
        except asyncio.TimeoutError:
            usage = self._finalize_trace(
                trace_id, last_model, "timeout", len(steps), run_start, step_traces
            )
            result = AgentResult(
                answer=f"Stopped: run timed out after {self.run_timeout_sec}s.",
                stop_reason="timeout",
                total_steps=len(steps),
                model=last_model,
                run_id=run_id,
                trace_id=trace_id,
                usage=usage,
                steps=steps,
                messages=messages,
            )
            await self._emit(
                "timeout",
                step_number=len(steps),
                answer=result.answer,
                run_id=run_id,
                trace_id=trace_id,
                usage=usage,
            )
            return result
        except asyncio.CancelledError:
            usage = self._finalize_trace(
                trace_id, last_model, "cancelled", len(steps), run_start, step_traces
            )
            result = AgentResult(
                answer="Stopped: run was cancelled by user.",
                stop_reason="cancelled",
                total_steps=len(steps),
                model=last_model,
                run_id=run_id,
                trace_id=trace_id,
                usage=usage,
                steps=steps,
                messages=messages,
            )
            await self._emit(
                "cancelled",
                step_number=len(steps),
                answer=result.answer,
                run_id=run_id,
                trace_id=trace_id,
                usage=usage,
            )
            return result

    async def run_stream(
        self,
        user_input: str,
        history: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> AsyncIterator[AgentEvent]:
        """Run the agent loop while yielding live AgentEvents as they occur."""
        queue: asyncio.Queue = asyncio.Queue()
        previous_handler = self.on_event

        async def _enqueue(ev: AgentEvent) -> None:
            await queue.put(ev)
            if previous_handler is not None:
                await previous_handler(ev)

        self.on_event = _enqueue

        async def _worker() -> AgentResult:
            try:
                return await self.run(
                    user_input=user_input,
                    history=history,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except Exception as exc:
                await queue.put(
                    AgentEvent(event="error", step_number=0, data={"detail": str(exc)})
                )
                raise
            finally:
                await queue.put(None)

        task = asyncio.create_task(_worker())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            await task
        finally:
            self.on_event = previous_handler

    async def run(
        self,
        user_input: str,
        history: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> AgentResult:
        """Execute the agent loop until final answer, approval pause, or max_steps."""
        prepared_history = await self.context_manager.summarize_history(
            self.provider, history or [], model=model
        )
        summary_parts = [
            str(message.get("content", ""))
            for message in prepared_history
            if message.get("role") == "system"
            and str(message.get("content", "")).startswith("Earlier conversation summary:")
        ]
        prepared_history = [
            message for message in prepared_history if message.get("role") != "system"
        ]
        self.context_history_count = len(prepared_history)
        messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": self.context_manager.assemble_system_prompt(
                    self._core_rules(),
                    workspace_context=self.workspace_context,
                    memory=self.memory_context,
                    conversation_summary="\n".join(summary_parts),
                    skills_context=self.skills_context,
                ),
            }
        ]
        if prepared_history:
            messages.extend(prepared_history)
        messages.append({"role": "user", "content": user_input})

        return await self._run_steps(
            start_step=1,
            messages=messages,
            steps=[],
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def resume(
        self,
        messages: List[Dict[str, Any]],
        pending_tool_calls: List[ToolCall],
        steps: List[AgentStep],
        current_step: int,
        approved: bool,
        reason: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ) -> AgentResult:
        """Resume a paused AgentLoop after human approval or rejection."""
        working_messages = [dict(m) for m in messages]
        working_steps = list(steps)

        if approved:
            step_record = await self._execute_tool_batch(
                step_num=current_step,
                tool_calls=pending_tool_calls,
                messages=working_messages,
            )
        else:
            rejection_text = (
                f"Action rejected by user: {reason or 'User denied permission.'}"
            )
            records: List[ToolExecutionRecord] = []
            for tc in pending_tool_calls:
                records.append(
                    ToolExecutionRecord(
                        tool_call_id=tc.id,
                        name=tc.name,
                        output=rejection_text,
                        is_error=True,
                    )
                )
                working_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": rejection_text,
                    }
                )
            step_record = AgentStep(
                step_number=current_step,
                tool_calls=pending_tool_calls,
                tool_results=records,
            )

        working_steps.append(step_record)

        return await self._run_steps(
            start_step=current_step + 1,
            messages=working_messages,
            steps=working_steps,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
