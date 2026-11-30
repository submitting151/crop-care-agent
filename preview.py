"""Serve the built UI and its API on a single private Codespaces port."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from crop_agent.web_api import create_app

api = create_app()


@asynccontextmanager
async def lifespan(_app):
    async with api.router.lifespan_context(api):
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/api', api)
app.mount('/', StaticFiles(directory=Path(__file__).parent / 'frontend' / 'dist', html=True), name='dashboard')
