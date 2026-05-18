import asyncio
import json
import signal
from typing import Any, Dict

import websockets


async def handle_message(ws, msg: Dict[str, Any]):
    msg_type = msg.get("type")
    if msg_type == "send_prompt":
        request_id = msg.get("request_id")
        prompt = msg.get("prompt", "")
        text = f"Echo: {prompt}"
        for chunk in [text[i : i + 12] for i in range(0, len(text), 12)]:
            await ws.send(json.dumps({"type": "prompt_delta", "request_id": request_id, "text": chunk}))
            await asyncio.sleep(0.05)
        await ws.send(json.dumps({"type": "prompt_done", "request_id": request_id}))
        return
    if msg_type == "stop":
        request_id = msg.get("request_id")
        await ws.send(json.dumps({"type": "prompt_done", "request_id": request_id}))


async def main():
    stop = asyncio.Event()

    def _stop(*_):
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    async with websockets.connect("ws://127.0.0.1:9000/ws/extension") as ws:
        await ws.send(json.dumps({"type": "hello", "agent": "fake-extension", "version": "0.1.0"}))

        async def reader():
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                await handle_message(ws, msg)

        task = asyncio.create_task(reader())
        await stop.wait()
        task.cancel()


if __name__ == "__main__":
    asyncio.run(main())

