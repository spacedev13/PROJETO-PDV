from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.responses import Response

from pdv.api import origin_allowed, router
from pdv.config import settings
from pdv.db import SessionLocal
from pdv.network import device_allowed, forwarded_client_ip
from pdv.realtime import hub, outbox_loop
from pdv.security import authenticate
from pdv.services import DomainError
from pdv.ui import install_ui

logger = logging.getLogger("pdv")


def migrate() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, "head")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    migrate()
    stop = asyncio.Event()
    worker = asyncio.create_task(outbox_loop(stop), name="pdv-outbox")
    try:
        yield
    finally:
        stop.set()
        await worker


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
)


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request.state.request_id = f"req_{uuid.uuid4().hex}"
    request.state.client_ip = forwarded_client_ip(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
    )
    if request.url.path not in {"/api/v1/health/live"} and not device_allowed(
        request.state.client_ip
    ):
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "code": "DEVICE_BLOCKED",
                    "message": "Este dispositivo não está autorizado para acessar o PDV.",
                },
                "request_id": request.state.request_id,
            },
        )
    content_length = request.headers.get("content-length")
    is_product_image_upload = (
        request.method == "PUT"
        and request.url.path.startswith("/api/v1/products/")
        and request.url.path.endswith("/image")
    )
    max_body_bytes = (
        settings.product_image_max_bytes + 65_536
        if is_product_image_upload
        else settings.request_body_max_bytes
    )
    if content_length and int(content_length) > max_body_bytes:
        return JSONResponse(
            status_code=413,
            content={
                "error": {
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": "Corpo da requisição excede o limite.",
                },
                "request_id": request.state.request_id,
            },
        )
    response = await call_next(request)
    response.headers["X-Request-Id"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {"code": exc.code, "message": exc.message, "details": exc.details},
            "request_id": getattr(request.state, "request_id", None),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, _: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {"code": "VALIDATION_ERROR", "message": "Dados de entrada inválidos."},
            "request_id": getattr(request.state, "request_id", None),
        },
    )


app.include_router(router)


@app.websocket("/api/v1/stream")
async def stream(websocket: WebSocket) -> None:
    client_ip = forwarded_client_ip(
        websocket.client.host if websocket.client else None,
        websocket.headers.get("x-forwarded-for"),
    )
    if not device_allowed(client_ip):
        await websocket.close(code=1008)
        return
    origin = websocket.headers.get("origin")
    if origin and not origin_allowed(origin):
        await websocket.close(code=1008)
        return
    db = SessionLocal()
    try:
        principal = authenticate(db, websocket.cookies.get(settings.cookie_name))
        if principal is None:
            await websocket.close(code=1008)
            return
        await hub.connect(websocket, principal.restaurant_id)
        await websocket.send_json({"type": "connected"})
        while True:
            message = await websocket.receive_json()
            if message.get("type") == "ping":
                if authenticate(db, websocket.cookies.get(settings.cookie_name)) is None:
                    await websocket.close(code=1008)
                    return
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(websocket)
        db.close()


install_ui(app)


def main() -> None:
    uvicorn.run("pdv.main:app", host="0.0.0.0", port=8080, proxy_headers=False)
