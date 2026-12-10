from fastapi import FastAPI
from app.api.routes import agent, chat, health
from app.config import get_settings

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    description="My own modular AI Agent",
    version="0.1.0",
)

app.include_router(health.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(agent.router, prefix="/api")
