from fastapi import APIRouter

from app.api import chat, health, ingest, projects, tickets

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(projects.router)
api_router.include_router(ingest.router)
api_router.include_router(tickets.router)
api_router.include_router(chat.router)
