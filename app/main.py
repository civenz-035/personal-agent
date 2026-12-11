from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import agent, channels, chat, commands, health, workspace, whatsapp
from app.channels import ChannelPolicyStore
from app.commands import CommandRegistry
from app.config import get_settings, validate_settings
from app.core.lifecycle import get_run_manager
from app.core.prompt_files import get_prompt_files

settings = get_settings()
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Validate runtime configuration on startup and drain active runs on shutdown."""
    validate_settings(get_settings())
    get_prompt_files().ensure_defaults()
    CommandRegistry().ensure_defaults()
    ChannelPolicyStore().ensure_defaults()
    yield
    await get_run_manager().shutdown(timeout_sec=5.0)


app = FastAPI(
    title=settings.app_name,
    description="My own modular AI Agent",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(agent.router, prefix="/api")
app.include_router(workspace.router, prefix="/api")
app.include_router(channels.router, prefix="/api")
app.include_router(commands.router, prefix="/api")
app.include_router(whatsapp.router)


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    """Send the browser to the chat UI."""
    return RedirectResponse(url="/ui/")


if WEB_DIR.is_dir():
    app.mount(
        "/ui",
        StaticFiles(directory=str(WEB_DIR), html=True),
        name="ui",
    )
