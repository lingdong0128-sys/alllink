from __future__ import annotations

import time
import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class Strategy(BaseModel):
    """
    前后端约定的定位策略。

    被 backend.dom_locator 返回并由 backend.app 下发给插件（where_input/where_output）。
    插件应根据 kind/value 在页面中定位元素，并用 confidence 表示该策略的可信度（0~1）。
    """

    kind: Literal["css", "xpath", "aria", "text_anchor"]
    value: str
    confidence: float = Field(ge=0.0, le=1.0)


class HelloPayload(BaseModel):
    """
    hello 消息的 payload。

    被插件在首次连接 WebSocket 后发送，backend.app.ws_endpoint 会使用其中字段完成鉴权与会话绑定。
    """

    plugin_version: str = ""
    page_url: str = ""
    provider: str = ""
    tab_id: str = ""
    auth_token: str = ""


class DomSnapshotPayload(BaseModel):
    """
    dom_snapshot 消息的 payload。

    被插件上传给后端用于 DOM 定位。
    当前最小环路实现主要使用 html 字段，其他字段为协议预留。
    """

    scope: str = ""
    dom: str = ""
    html: str = ""
    dom_hash: str = ""
    page_url: str = ""


class WherePayload(BaseModel):
    """
    where_input / where_output 消息的 payload。

    被 backend.app 下发给插件，用于告知“怎么定位输入框/输出区域”。
    strategy 为主策略；fallback 为可选备用策略列表。
    """

    strategy: Strategy
    fallback: list[Strategy] = Field(default_factory=list)


class AckError(BaseModel):
    """
    ack/error 的错误信息结构。

    被 backend.app._send_ack 或插件侧回执携带，用于说明失败原因与附加细节。
    """

    code: str = ""
    message: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)


class AckPayload(BaseModel):
    """
    ack 消息的 payload。

    ok=true 表示成功；ok=false 时 error 会携带 AckError。
    """

    ok: bool
    error: Optional[AckError] = None


class Envelope(BaseModel):
    """
    统一消息信封（WebSocket 双向通用）。

    被插件与后端共同遵循：
    - type：消息类型（hello/dom_snapshot/where_input/ack 等）
    - request_id：消息唯一标识，用于 ack 对应与并发区分
    - chat_id：会话路由键（同一个标签页/同一个 provider 建议稳定不变）
    - user_id：客户端模式预留
    - ts：毫秒时间戳
    - payload：业务数据
    """

    type: str
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    chat_id: str = ""
    user_id: str = ""
    ts: int = Field(default_factory=lambda: int(time.time() * 1000))
    payload: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def build(cls, *, type: str, chat_id: str = "", user_id: str = "", payload: Optional[dict[str, Any]] = None) -> "Envelope":
        """
        快速构造一条 Envelope。

        被 backend.app 发送消息时调用，用于减少重复字段填写。
        """

        return cls(type=type, chat_id=chat_id, user_id=user_id, payload=payload or {})
