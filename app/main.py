from fastapi import FastAPI
from app.api.routes import agent, chat, health

app = FastAPI(
    title="Personal Agent Runtime",
    description="My own modular AI Agent",
    version="0.1.0",
)

app.include_router(health.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(agent.router, prefix="/api")
