from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional

from fastapi import WebSocket


@dataclass(frozen=True)
class ExtensionEvent:
    type: str
    request_id: str
    text: str = ""
    message: str = ""


class ExtensionHub:
    def __init__(self) -> None:
        self._ws: Optional[WebSocket] = None
        self._ws_lock = asyncio.Lock()
        self._queues: Dict[str, asyncio.Queue[ExtensionEvent]] = {}
        self._queues_lock = asyncio.Lock()

    async def is_connected(self) -> bool:
        return self._ws is not None

    async def attach(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._ws_lock:
            if self._ws is not None and self._ws is not ws:
                try:
                    await self._ws.close()
                except Exception:
                    pass
            self._ws = ws

    async def detach(self, ws: WebSocket) -> None:
        async with self._ws_lock:
            if self._ws is ws:
                self._ws = None
        async with self._queues_lock:
            for request_id, q in self._queues.items():
                try:
                    q.put_nowait(
                        ExtensionEvent(
                            type="prompt_error",
                            request_id=request_id,
                            message="extension disconnected",
                        )
                    )
                except Exception:
                    pass

    async def new_request_id(self) -> str:
        return uuid.uuid4().hex

    async def open_stream(self, request_id: str) -> asyncio.Queue[ExtensionEvent]:
        q: asyncio.Queue[ExtensionEvent] = asyncio.Queue()
        async with self._queues_lock:
            self._queues[request_id] = q
        return q

    async def close_stream(self, request_id: str) -> None:
        async with self._queues_lock:
            self._queues.pop(request_id, None)

    async def send(self, message: Dict[str, Any]) -> None:
        async with self._ws_lock:
            ws = self._ws
        if ws is None:
            raise RuntimeError("extension not connected")
        await ws.send_text(json.dumps(message, ensure_ascii=False))

    async def stop(self, request_id: str) -> None:
        try:
            await self.send({"type": "stop", "request_id": request_id})
        except Exception:
            pass

    async def handle_incoming(self, raw: str) -> None:
        try:
            data = json.loads(raw)
        except Exception:
            return

        msg_type = data.get("type")
        if msg_type in ("prompt_delta", "prompt_done", "prompt_error"):
            request_id = str(data.get("request_id") or "")
            if not request_id:
                return
            async with self._queues_lock:
                q = self._queues.get(request_id)
            if q is None:
                return

            if msg_type == "prompt_delta":
                text = str(data.get("text") or "")
                await q.put(ExtensionEvent(type="prompt_delta", request_id=request_id, text=text))
                return
            if msg_type == "prompt_done":
                await q.put(ExtensionEvent(type="prompt_done", request_id=request_id))
                return
            if msg_type == "prompt_error":
                message = str(data.get("message") or "unknown error")
                await q.put(
                    ExtensionEvent(type="prompt_error", request_id=request_id, message=message)
                )
                return

        if msg_type == "hello":
            return

        if msg_type == "log":
            return


def now_ms() -> int:
    return int(time.time() * 1000)
