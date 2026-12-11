"""Chat routes - LLM chat endpoints."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import List, Optional

from app.providers.bedrock_mantle import BedrockMantleProvider
from app.security import Role, require_auth

router = APIRouter()


class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: List[Message]
    model: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 4096


class ChatResponse(BaseModel):
    role: str
    content: str
    model: str


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(require_auth(Role.ADMIN))],
)
async def chat(request: ChatRequest):
    """Send a chat completion request."""
    try:
        async with BedrockMantleProvider() as provider:
            response = await provider.chat(
                messages=[m.dict() for m in request.messages],
                model=request.model,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
            )
            return ChatResponse(
                role=response["choices"][0]["message"]["role"],
                content=response["choices"][0]["message"]["content"],
                model=response.get("model", request.model or provider.default_model),
            )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
