from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Optional, Tuple

import httpx

from .protocol import Strategy


_ATTR_RE = re.compile(r'([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s"\'=<>`]+)))?')


def _parse_attrs(raw: str) -> dict[str, str]:
    """
    解析 HTML 标签的属性串为字典。

    被 _find_first_tag 调用，用于把类似 `id="x" class="a b"` 的文本解析为：
    {"id":"x","class":"a b"}。
    """

    out: dict[str, str] = {}
    for m in _ATTR_RE.finditer(raw):
        k = (m.group(1) or "").strip().lower()
        if not k:
            continue
        v = m.group(2) or m.group(3) or m.group(4) or ""
        out[k] = v
    return out


def _css_for(tag: str, attrs: dict[str, str]) -> str:
    """
    根据标签名与属性字典生成一个尽量稳定的 CSS 选择器。

    被 _heuristic_locate 调用，用于把定位结果转成可下发给插件的 Strategy.value。
    选择顺序遵循“越唯一越优先”：
    - id -> #id
    - name/aria-label/placeholder -> 属性选择器
    - class -> .a.b
    - 否则退化为 tag 名
    """

    if attrs.get("id"):
        return f'#{attrs["id"]}'
    if attrs.get("name"):
        name = attrs["name"].replace('"', '\\"')
        return f'{tag}[name="{name}"]'
    if attrs.get("aria-label"):
        label = attrs["aria-label"].replace('"', '\\"')
        return f'{tag}[aria-label="{label}"]'
    if attrs.get("placeholder"):
        ph = attrs["placeholder"].replace('"', '\\"')
        return f'{tag}[placeholder="{ph}"]'
    if attrs.get("class"):
        classes = [c for c in re.split(r"\s+", attrs["class"].strip()) if c]
        if classes:
            return "." + ".".join(classes)
    return tag


def _find_first_tag(html: str, tag_names: set[str], predicate: Optional[Any] = None) -> Optional[Tuple[str, dict[str, str]]]:
    """
    在 HTML 文本中查找第一个满足条件的标签。

    被 _heuristic_locate 调用，用于快速“扫一遍 HTML”，找最可能的输入框/输出框候选。

    参数：
    - html: 原始 HTML 字符串
    - tag_names: 允许命中的标签名集合（如 {"textarea"}）
    - predicate: 额外过滤函数，签名为 (tag, attrs) -> bool
    返回：
    - 命中则返回 (tag, attrs)；否则返回 None
    """

    for m in re.finditer(r"<\s*([a-zA-Z0-9:_-]+)([^>]*)>", html):
        tag = (m.group(1) or "").lower()
        if tag not in tag_names:
            continue
        attrs = _parse_attrs(m.group(2) or "")
        if predicate is not None and not predicate(tag, attrs):
            continue
        return tag, attrs
    return None


def _heuristic_locate(html: str) -> tuple[Strategy, Strategy]:
    """
    基于启发式规则定位输入框与输出区域（不依赖大模型）。

    被 locate 调用，作为默认策略（ALLLINK_DOM_MODE=heuristic）或 llm 失败时的兜底。

    规则概览（越靠前优先级越高）：
    - 输入框：优先找 textarea；其次找 type=text/search 的 input；否则退化为 textarea（低置信度）
    - 输出框：优先找 role=log 的容器；其次找带 aria-live 的容器；否则退化为 body（低置信度）
    """

    html = html or ""

    # 被 locate 调用用于识别输入框：先 textarea 再 input(text/search)
    input_hit = _find_first_tag(
        html,
        {"textarea"},
    )
    if input_hit is None:
        input_hit = _find_first_tag(
            html,
            {"input"},
            predicate=lambda _t, a: (a.get("type") or "").lower() in {"", "text", "search"},
        )

    if input_hit is None:
        input_strategy = Strategy(kind="css", value="textarea", confidence=0.2)
    else:
        tag, attrs = input_hit
        input_strategy = Strategy(kind="css", value=_css_for(tag, attrs), confidence=0.7)

    # 被 locate 调用用于识别输出区域：优先 role=log（很多站点对话区会这样标注）
    output_hit = _find_first_tag(
        html,
        {"div", "main", "section", "article"},
        predicate=lambda _t, a: (a.get("role") or "").lower() == "log",
    )
    if output_hit is None:
        output_hit = _find_first_tag(
            html,
            {"div", "main", "section", "article"},
            predicate=lambda _t, a: "aria-live" in a,
        )
    if output_hit is None:
        output_strategy = Strategy(kind="css", value="body", confidence=0.2)
    else:
        tag, attrs = output_hit
        output_strategy = Strategy(kind="css", value=_css_for(tag, attrs), confidence=0.6)

    return input_strategy, output_strategy


@dataclass(frozen=True)
class LlmConfig:
    """
    LLM 定位模式所需的配置。

    被 _load_llm_config 调用构造，并被 _llm_locate 使用。
    """

    base_url: str
    api_key: str
    model: str
    timeout_s: float = 20.0


def _load_llm_config() -> Optional[LlmConfig]:
    """
    从环境变量读取 LLM 配置。

    被 _llm_locate 调用，用于决定是否启用 LLM 定位：
    - ALLLINK_LLM_BASE_URL
    - ALLLINK_LLM_API_KEY
    - ALLLINK_LLM_MODEL
    任意缺失则返回 None，表示不可用。
    """

    base_url = (os.getenv("ALLLINK_LLM_BASE_URL") or "").strip()
    api_key = (os.getenv("ALLLINK_LLM_API_KEY") or "").strip()
    model = (os.getenv("ALLLINK_LLM_MODEL") or "").strip()
    if not (base_url and api_key and model):
        return None
    return LlmConfig(base_url=base_url.rstrip("/"), api_key=api_key, model=model)


def _extract_first_json(text: str) -> Optional[dict[str, Any]]:
    """
    从模型输出文本中提取第一个 JSON 对象并解析为 dict。

    被 _llm_locate 调用，用于兼容常见模型输出形态：
    - 纯 JSON
    - ```json ... ``` 代码块包裹
    - JSON 前后夹杂说明文字

    注意：这里只支持“顶层对象是 {}”的场景（符合 DOM 定位返回格式）。
    """

    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
    if fenced:
        text = fenced.group(1) or ""
    start = text.find("{")
    if start < 0:
        return None
    end = text.rfind("}")
    if end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except Exception:
        return None


async def _llm_locate(html: str) -> Optional[Tuple[Strategy, Strategy]]:
    """
    调用大模型根据 HTML 定位输入框与输出区域。

    被 locate 调用（当 ALLLINK_DOM_MODE=llm）用于更智能地定位复杂页面。
    工作步骤：
    1) 读取环境变量配置（_load_llm_config）
    2) 以 system prompt 约束输出必须为严格 JSON
    3) 调用 `{base_url}/v1/chat/completions` 获取模型回答
    4) 用 _extract_first_json 提取并解析 JSON
    5) 用 Strategy.model_validate 校验并转为强类型 Strategy
    """

    cfg = _load_llm_config()
    if cfg is None:
        return None

    prompt = (
        "你是一个网页端大模型对话框 DOM 定位器。请从用户提供的 HTML 中定位：\n"
        "1) 用户输入框（input/textarea 等）\n"
        "2) 大模型输出区域（对话内容容器）\n"
        "返回严格 JSON 对象（不要 Markdown、不要解释），格式如下：\n"
        '{"input":{"kind":"css","value":"...","confidence":0.0},'
        '"output":{"kind":"css","value":"...","confidence":0.0}}\n'
        "kind 必须为 css/xpath/aria/text_anchor 之一；confidence 取 0~1。"
    )
    payload = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": prompt},
            # 被 _llm_locate 调用用于控制请求大小，避免超出模型上下文或服务端限制
            {"role": "user", "content": html[:200000]},
        ],
        "temperature": 0,
    }

    async with httpx.AsyncClient(timeout=cfg.timeout_s) as client:
        resp = await client.post(
            f"{cfg.base_url}/v1/chat/completions",
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

    content = (
        (((data or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    )
    parsed = _extract_first_json(content)
    if not parsed:
        return None

    try:
        inp = parsed.get("input") or {}
        out = parsed.get("output") or {}
        input_strategy = Strategy.model_validate(inp)
        output_strategy = Strategy.model_validate(out)
        return input_strategy, output_strategy
    except Exception:
        return None


async def locate(html: str) -> tuple[Strategy, Strategy]:
    """
    DOM 定位统一入口：返回 (input_strategy, output_strategy)。

    被 backend.app.ws_endpoint 调用，用于在收到 dom_snapshot 后生成：
    - where_input.payload.strategy
    - where_output.payload.strategy

    模式：
    - ALLLINK_DOM_MODE=llm：优先尝试 _llm_locate，失败则回退 heuristic
    - 其他值/默认：直接走 heuristic
    """

    mode = (os.getenv("ALLLINK_DOM_MODE") or "heuristic").strip().lower()
    if mode == "llm":
        res = await _llm_locate(html)
        if res is not None:
            return res
    return _heuristic_locate(html)
