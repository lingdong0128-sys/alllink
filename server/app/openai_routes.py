from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .extension_hub import ExtensionHub, ExtensionEvent
from .openai_schemas import ChatCompletionsRequest, ResponsesRequest


def _extract_text_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("text"), str):
                    parts.append(item["text"])
        return "\n".join(parts)
    return str(content)


def messages_to_prompt(req: ChatCompletionsRequest) -> str:
    lines = []
    for m in req.messages:
        text = _extract_text_content(m.content)
        if not text:
            continue
        lines.append(f"{m.role}: {text}")
    return "\n".join(lines).strip()


def responses_input_to_prompt(req: ResponsesRequest) -> str:
    inp = req.input
    if inp is None:
        return ""
    if isinstance(inp, str):
        return inp
    if isinstance(inp, list):
        parts = []
        for item in inp:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("content"), str):
                parts.append(item["content"])
            else:
                parts.append(str(item))
        return "\n".join(parts).strip()
    if isinstance(inp, dict) and isinstance(inp.get("content"), str):
        return inp["content"]
    return str(inp)


def sse(data: Dict[str, Any]) -> bytes:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


def sse_done() -> bytes:
    return b"data: [DONE]\n\n"


async def _stream_from_queue(
    request: Request,
    hub: ExtensionHub,
    request_id: str,
    queue: "asyncio.Queue[ExtensionEvent]",
    formatter,
) -> AsyncIterator[bytes]:
    try:
        while True:
            if await request.is_disconnected():
                await hub.stop(request_id)
                return

            ev = await queue.get()
            if ev.type == "prompt_delta":
                yield formatter(ev.text)
                continue
            if ev.type == "prompt_done":
                yield sse_done()
                return
            if ev.type == "prompt_error":
                err = ev.message or "extension error"
                yield sse({"error": {"message": err, "type": "extension_error"}})
                yield sse_done()
                return
    finally:
        await hub.close_stream(request_id)


def build_router(hub: ExtensionHub) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/models")
    async def list_models() -> Dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {"id": "gemini-web", "object": "model", "owned_by": "local"},
            ],
        }

    @router.post("/v1/chat/completions")
    async def chat_completions(req: ChatCompletionsRequest, request: Request):
        if not await hub.is_connected():
            raise HTTPException(status_code=503, detail="extension not connected")

        prompt = messages_to_prompt(req)
        request_id = await hub.new_request_id()
        q = await hub.open_stream(request_id)

        await hub.send(
            {
                "type": "send_prompt",
                "provider": "gemini",
                "request_id": request_id,
                "prompt": prompt,
                "open_url": "https://gemini.google.com/app",
            }
        )

        if req.stream:
            def format_delta(text: str) -> bytes:
                return sse(
                    {
                        "id": request_id,
                        "object": "chat.completion.chunk",
                        "model": req.model or "gemini-web",
                        "choices": [{"index": 0, "delta": {"content": text}}],
                    }
                )

            return StreamingResponse(
                _stream_from_queue(request, hub, request_id, q, format_delta),
                media_type="text/event-stream",
            )

        chunks = []
        while True:
            ev = await q.get()
            if ev.type == "prompt_delta":
                chunks.append(ev.text)
                continue
            if ev.type == "prompt_done":
                break
            if ev.type == "prompt_error":
                raise HTTPException(status_code=502, detail=ev.message or "extension error")

        content = "".join(chunks)
        await hub.close_stream(request_id)
        return JSONResponse(
            {
                "id": request_id,
                "object": "chat.completion",
                "model": req.model or "gemini-web",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
            }
        )

    @router.post("/v1/responses")
    async def responses(req: ResponsesRequest, request: Request):
        if not await hub.is_connected():
            raise HTTPException(status_code=503, detail="extension not connected")

        prompt = responses_input_to_prompt(req)
        request_id = await hub.new_request_id()
        q = await hub.open_stream(request_id)

        await hub.send(
            {
                "type": "send_prompt",
                "provider": "gemini",
                "request_id": request_id,
                "prompt": prompt,
                "open_url": "https://gemini.google.com/app",
            }
        )

        if req.stream:
            def format_delta(text: str) -> bytes:
                return sse(
                    {
                        "type": "response.output_text.delta",
                        "response_id": request_id,
                        "delta": text,
                    }
                )

            return StreamingResponse(
                _stream_from_queue(request, hub, request_id, q, format_delta),
                media_type="text/event-stream",
            )

        chunks = []
        while True:
            ev = await q.get()
            if ev.type == "prompt_delta":
                chunks.append(ev.text)
                continue
            if ev.type == "prompt_done":
                break
            if ev.type == "prompt_error":
                raise HTTPException(status_code=502, detail=ev.message or "extension error")

        content = "".join(chunks)
        await hub.close_stream(request_id)
        return JSONResponse(
            {
                "id": request_id,
                "object": "response",
                "model": req.model or "gemini-web",
                "output_text": content,
            }
        )

    return router

