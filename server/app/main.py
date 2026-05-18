from __future__ import annotations

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from .extension_hub import ExtensionHub
from .openai_routes import build_router


hub = ExtensionHub()


app = FastAPI()
app.include_router(build_router(hub))


@app.get("/")
async def index():
    return {
        "name": "alllink",
        "ok": True,
        "extension_connected": await hub.is_connected(),
        "endpoints": [
            "/healthz",
            "/v1/models",
            "/v1/chat/completions",
            "/v1/responses",
            "/ws/extension",
            "/docs",
        ],
    }


@app.get("/healthz")
async def healthz():
    return {"ok": True, "extension_connected": await hub.is_connected()}


@app.websocket("/ws/extension")
async def ws_extension(ws: WebSocket):
    await hub.attach(ws)
    try:
        while True:
            raw = await ws.receive_text()
            await hub.handle_incoming(raw)
    except WebSocketDisconnect:
        pass
    finally:
        await hub.detach(ws)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_, exc: Exception):
    return JSONResponse({"error": {"message": str(exc)}}, status_code=500)
