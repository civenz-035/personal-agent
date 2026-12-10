from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import agent, chat, health
from app.config import get_settings

settings = get_settings()
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(
    title=settings.app_name,
    description="My own modular AI Agent",
    version="0.1.0",
)

app.include_router(health.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(agent.router, prefix="/api")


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
