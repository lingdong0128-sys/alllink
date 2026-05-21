from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass, field
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .dom_locator import locate
from .protocol import AckError, AckPayload, DomSnapshotPayload, Envelope, HelloPayload, WherePayload


@dataclass
class Session:
    """
    WebSocket 会话态数据。

    该对象由 ws_endpoint 在鉴权成功后创建，
    用于把同一个浏览器标签页/同一个 provider 的后续消息关联到同一个 chat_id，
    并管理“指令消息 -> 等待 ack”的异步回执等待器。
    """

    chat_id: str
    provider: str = ""
    tab_id: str = ""
    page_url: str = ""
    ack_waiters: dict[str, asyncio.Future[bool]] = field(default_factory=dict)


def _auth_ok(token: str) -> bool:
    """
    校验插件首次 hello 包里的 auth_token 是否通过。

    被 ws_endpoint 调用用于鉴权：
    - 若环境变量 ALLLINK_AUTH_TOKEN 为空：默认放行（方便本地开发）
    - 否则：要求 token 与期望值完全一致
    """

    expected = (os.getenv("ALLLINK_AUTH_TOKEN") or "").strip()
    if not expected:
        return True
    return token == expected


async def _send(ws: WebSocket, env: Envelope) -> None:
    """
    发送一条 Envelope 消息到 WebSocket 客户端。

    被 _send_ack、_send_and_wait_ack、ws_endpoint 调用。
    """

    await ws.send_json(env.model_dump())


async def _send_ack(ws: WebSocket, request_id: str, ok: bool, code: str = "", message: str = "") -> None:
    """
    发送 ack 回执。

    被 ws_endpoint 调用，用于实现：
    - 客户端发来的任意消息（除 ack 自身）服务端都快速回复一条 ack 表示“已收到”
    - 首包不是 hello 时，返回 ack(ok=false) + 关闭连接

    参数：
    - request_id: 需要回执的那条消息的 request_id
    - ok: 是否成功
    - code/message: ok=false 时用于说明错误
    """

    payload = AckPayload(ok=ok)
    if not ok:
        payload.error = AckError(code=code, message=message, detail={})
    await _send(
        ws,
        Envelope.build(type="ack", payload={"ok": payload.ok, "error": (payload.error.model_dump() if payload.error else None)})
        .model_copy(update={"request_id": request_id}),
    )


async def _send_and_wait_ack(session: Session, ws: WebSocket, env: Envelope, timeout_s: float = 5.0) -> bool:
    """
    发送一条“指令类”消息并等待客户端 ack。

    被 ws_endpoint 调用，用于发送：
    - where_input：要求插件定位输入框并准备本地输入框
    - where_output：要求插件定位输出区域用于抓取模型输出

    实现要点：
    - 以 env.request_id 作为键，把 Future 放进 session.ack_waiters
    - 当 ws_endpoint 收到 type=ack 且 request_id 匹配时，会 set_result
    - 超时或异常都会清理等待器，避免内存泄漏
    """

    fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
    session.ack_waiters[env.request_id] = fut
    await _send(ws, env)
    try:
        return await asyncio.wait_for(fut, timeout=timeout_s)
    finally:
        session.ack_waiters.pop(env.request_id, None)


app = FastAPI()


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    """
    WebSocket 主入口：实现最小环路里的初始化阶段（hello/auth + dom_snapshot 定位 + where_* 下发）。

    被 FastAPI 框架调用（路由：/ws），与 alllink思路.txt 的最小环路一致：
    1) 插件连接后发送 hello（包含 auth_token/provider/tab_id/page_url）
    2) 服务端鉴权：返回 auth_ok 或 auth_fail
    3) 插件发送 dom_snapshot（包含 html）
    4) 服务端调用 dom_locator.locate 解析 html，得到 input/output 定位策略
    5) 服务端下发 where_input 与 where_output，并等待插件 ack
    """

    await ws.accept()

    session: Optional[Session] = None

    try:
        # 首包必须是 hello：用于鉴权与建立 chat_id/tab_id/provider 绑定
        first_raw = await asyncio.wait_for(ws.receive_text(), timeout=10.0)
        first = Envelope.model_validate_json(first_raw)
        if first.type != "hello":
            await _send_ack(ws, first.request_id, False, "bad_hello", "first message must be hello")
            await ws.close(code=1008)
            return

        # 兼容 payload 缺字段：把 auth_token 缺失的情况当作空字符串处理
        hello_payload = dict(first.payload)
        hello_payload["auth_token"] = hello_payload.get("auth_token") or ""
        hello = HelloPayload.model_validate(hello_payload)
        if not _auth_ok(hello.auth_token):
            await _send(ws, Envelope.build(type="auth_fail", payload={"reason": "auth_failed"}))
            await ws.close(code=1008)
            return

        # chat_id 优先采用 provider:tab_id，保证“同一个标签页”稳定映射同一个会话路由键
        chat_id = f"{hello.provider}:{hello.tab_id}" if (hello.provider and hello.tab_id) else str(uuid.uuid4())
        session = Session(chat_id=chat_id, provider=hello.provider, tab_id=hello.tab_id, page_url=hello.page_url)

        await _send(ws, Envelope.build(type="auth_ok", chat_id=chat_id, payload={"reason": ""}))
        await _send_ack(ws, first.request_id, True)

        while True:
            raw = await ws.receive_text()
            env = Envelope.model_validate_json(raw)

            if env.type == "ack":
                # 被插件调用用于确认“指令类消息”已执行/已接收
                rid = env.request_id
                ok = bool((env.payload or {}).get("ok", True))
                waiter = session.ack_waiters.get(rid) if session else None
                if waiter and not waiter.done():
                    waiter.set_result(ok)
                continue

            # 被插件调用用于确认“服务端已收到这条消息”，避免前端侧重发
            await _send_ack(ws, env.request_id, True)

            if env.type == "dom_snapshot" and session:
                # 被插件调用用于上传 DOM/HTML 快照，服务端据此定位输入/输出区域
                snap = DomSnapshotPayload.model_validate(env.payload)
                session.page_url = snap.page_url or session.page_url

                # 调用 dom_locator.locate 用于生成 where_input/where_output 的 selector 策略
                input_strategy, output_strategy = await locate(snap.html)

                where_input = Envelope.build(
                    type="where_input",
                    chat_id=session.chat_id,
                    payload=WherePayload(strategy=input_strategy, fallback=[]).model_dump(),
                )
                ok1 = await _send_and_wait_ack(session, ws, where_input, timeout_s=10.0)
                if not ok1:
                    await ws.close(code=1011)
                    return

                where_output = Envelope.build(
                    type="where_output",
                    chat_id=session.chat_id,
                    payload=WherePayload(strategy=output_strategy, fallback=[]).model_dump(),
                )
                ok2 = await _send_and_wait_ack(session, ws, where_output, timeout_s=10.0)
                if not ok2:
                    await ws.close(code=1011)
                    return

    except WebSocketDisconnect:
        return
    except Exception:
        try:
            await ws.close(code=1011)
        finally:
            return
