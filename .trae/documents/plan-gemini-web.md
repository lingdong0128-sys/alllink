## 计划：Gemini 网页版（OpenAI 兼容中转 + Chrome/Edge 扩展）

### Summary
- 目标：在本机启动一个 OpenAI 兼容 HTTP API 服务端，并通过 Chrome/Edge 扩展把请求转发到 Gemini 网页版完成生成，再把结果以 OpenAI（含流式）格式返回给调用方。
- MVP 范围：仅支持 Gemini 网页版一个 Provider；优先功能可用，不做安全加固（仅监听 127.0.0.1、默认允许工具调用并记录日志）。
- 核心交付：Python 服务端（HTTP+SSE+WebSocket）+ Manifest V3 扩展（内容脚本+后台常驻连接）+ 一键烟雾测试脚本。

### Current State Analysis
- 仓库当前仅包含 [alllink思路.txt](file:///d:/lingdong/alllink/alllink%E6%80%9D%E8%B7%AF.txt)，尚无任何代码结构、依赖清单或可运行入口。
- 需要从零搭建：
  - Python 服务端：对外伪装 OpenAI API、对内与扩展保持 WebSocket 双向通道。
  - Chrome/Edge 扩展：控制 gemini.google.com 页面输入与读取输出。

### Assumptions & Decisions（已确认）
- 浏览器：Chrome/Edge（Chromium）。
- Provider：Gemini 网页版（gemini.google.com），登录/验证码由用户手动完成，扩展仅检测状态并提示。
- 鉴权：无（仅本机），服务端只监听 127.0.0.1。
- OpenAI 端点优先：/v1/chat/completions 与 /v1/responses 都要（含 stream），再补 /v1/models。
- 通道：服务端与扩展使用 WebSocket 实时通信。
- 沙盒（MVP）：默认允许 + 记录日志（后续再做白名单/确认弹窗）。

### Architecture（MVP）
- Python 服务端（单端口，建议 127.0.0.1:9000）
  - HTTP：OpenAI 兼容路由（/v1/chat/completions、/v1/responses、/v1/models）
  - SSE：对调用方输出流式 token（chat.completions 与 responses 的 stream）
  - WebSocket：/ws/extension（扩展常驻连接）
  - 可选控制台：/（显示连接状态、最近请求、日志）
- Chrome/Edge 扩展（Manifest V3）
  - offscreen document：维护长期 WebSocket 连接（避免 service worker 休眠断开）
  - service worker：负责 Tab 管理与与 content script 的消息转发
  - content script：运行在 gemini.google.com 页面内，负责 DOM 定位、输入、点击发送、抓取输出、停止生成

### Data Flow（以 /v1/chat/completions stream 为例）
1. 调用方 → 服务端：POST /v1/chat/completions（stream=true）
2. 服务端 → 扩展（WS）：sendPrompt 指令（包含会话 id、prompt 文本、是否需要切换/打开 Gemini Tab）
3. 扩展：
   - 确保 Gemini tab 存在并激活
   - content script 将 prompt 写入输入框并发送
   - 监听页面输出增量，将 delta chunk 通过 WS 回传
4. 服务端：
   - 将 delta chunk 转换为 OpenAI SSE event（data: {...}\n\n）
   - 在完成时发送 [DONE]

### Proposed Changes（文件与实现要点）

#### 1) 新增 Python 服务端工程
- 新增目录：d:/lingdong/alllink/server/
- 依赖选择（MVP，明确写入 requirements.txt）：
  - fastapi
  - uvicorn[standard]
  - websockets（或使用 starlette 内置 WebSocket；以实际实现选其一并固定）
  - pydantic
  - httpx（可选：用于后续联网工具；MVP 可先不引入）
- 关键文件（预期新增）：
  - server/requirements.txt：固定依赖版本区间（避免环境漂移）
  - server/app/main.py：FastAPI app，挂载 OpenAI HTTP 路由、WS 路由、健康检查
  - server/app/openai_schemas.py：最小必要的请求/响应模型（chat 与 responses）
  - server/app/openai_routes.py：
    - POST /v1/chat/completions：支持 stream=true/false
    - POST /v1/responses：支持 stream=true/false
    - GET /v1/models：返回 gemini-web 伪模型列表
  - server/app/extension_hub.py：
    - 维护 extension 连接（单连接或多连接，MVP 先支持 1 个）
    - request_id -> asyncio.Queue 映射，用于流式回传
    - 超时、断线处理（请求失败可明确报错给调用方）
  - server/app/providers/gemini_web.py：
    - Provider 抽象（MVP 只有 GeminiWebProvider）
    - 生成一个统一的“扩展指令”数据结构（open_tab、send_prompt、stop、get_state）
  - server/app/tools/（MVP 先留空或仅做示例工具）：
    - tools_registry.py：工具注册与调用入口（默认允许 + 记录日志）
    - logs/：工具调用与请求日志落盘（避免只靠 stdout）

#### 2) 新增 Chrome/Edge 扩展工程（Gemini Adapter）
- 新增目录：d:/lingdong/alllink/extension/
- 关键文件（预期新增）：
  - extension/manifest.json：
    - manifest_version: 3
    - permissions: tabs, scripting, storage
    - host_permissions: https://gemini.google.com/*
    - background.service_worker: background/service_worker.js
    - content_scripts：匹配 gemini.google.com，注入 content/content_script.js
    - offscreen：用于长期 WS（通过 chrome.offscreen API 创建）
  - extension/background/service_worker.js：
    - 启动时创建 offscreen document
    - 接收 offscreen 的“服务端指令”，并路由到对应 tab 的 content script
    - 提供 ensureGeminiTab：查找/创建/激活 Gemini tab
  - extension/offscreen/offscreen.html + offscreen.js：
    - 连接 ws://127.0.0.1:9000/ws/extension
    - 发送 hello（含版本、扩展 id、能力集）
    - 接收指令并转发给 service worker
    - 接收 content script 回传的 delta，转发给服务端
  - extension/content/content_script.js：
    - 注入 Gemini Adapter（selector/状态机）
    - 实现 sendPrompt、stop、readStream（通过 MutationObserver 捕捉输出区域变化）
    - 识别未登录状态/页面异常并返回可读错误
  - extension/content/providers/gemini.js：
    - DOM 定位策略（不依赖脆弱 class，优先 aria-label/role/contenteditable 特征）
    - 输入与发送策略：
      - 聚焦输入框 → 设置文本（模拟用户输入事件）→ 触发发送按钮或回车
    - 输出抓取策略：
      - 找到“最新 assistant 消息容器”
      - 对文本变化做增量 diff（MVP 可先直接发送整段文本并由服务端做增量）

#### 3) Smoke Test（可复现验收）
- 新增：d:/lingdong/alllink/tools/
  - tools/smoke_chat_stream.py：向 /v1/chat/completions 发起 stream 请求并打印 SSE
  - tools/smoke_responses_stream.py：向 /v1/responses 发起 stream 请求并打印 SSE
- 新增：d:/lingdong/alllink/README.md（或 docs/quickstart.md）
  - 安装 Python 依赖、启动服务端、加载扩展、打开 Gemini、运行 smoke test 的完整步骤

### Interfaces（固定协议，便于实现与调试）

#### WebSocket：服务端 ↔ 扩展
- URL：ws://127.0.0.1:9000/ws/extension
- 消息格式：JSON（UTF-8）
- 基本事件（MVP）：
  - extension->server：hello, prompt_delta, prompt_done, prompt_error, log
  - server->extension：ensure_tab, send_prompt, stop
- request_id：由服务端生成，贯穿一次 OpenAI 请求的全链路，用于路由与排错。

#### OpenAI 兼容（MVP 语义）
- /v1/models：返回一个或多个模型 id（例如 gemini-web）
- /v1/chat/completions：
  - messages[] 合并为一个 prompt（MVP：system+user 拼接；后续可做更精细的 role 处理）
  - stream=true：SSE 输出 delta
  - stream=false：一次性返回最终文本
- /v1/responses：
  - input 合并成 prompt
  - stream=true：SSE 输出 response.output_text.delta（按 OpenAI 风格近似）
  - stream=false：返回 output_text 完整内容

### Edge Cases & Failure Modes（MVP 必须处理）
- 扩展未连接：HTTP 请求直接返回 503（明确提示“请加载扩展并打开 Gemini”）
- Gemini 未登录/被重定向：扩展返回错误，服务端映射为 401/400 并给出可读提示
- 页面结构变化导致定位失败：扩展返回“找不到输入框/输出区”的错误与诊断信息（不包含敏感内容）
- 生成中断：服务端支持 stop（若调用方断开 stream 或显式取消）
- 并发：MVP 限制单路并发（同一时刻只跑一个 request_id），后续用 tab 池扩展

### Verification（执行阶段要跑的验证步骤）
- 环境准备：
  - Python >= 3.10（若实际环境不同，执行阶段再按现状调整依赖）
- 启动验证：
  - 启动服务端并确认 /healthz 或 /v1/models 可访问
  - Chrome 加载 unpacked 扩展并确认显示“已连接”
  - 打开 gemini.google.com 并完成登录
- 功能验证：
  - 运行 smoke_chat_stream.py：看到 SSE 增量输出，最终 [DONE]
  - 运行 smoke_responses_stream.py：看到 responses 风格的增量输出
- 回归验证：
  - 断开扩展连接后请求应返回 503
  - Gemini 未打开时应自动打开或给出提示

### Implementation Steps（执行阶段顺序）
1. 初始化目录结构（server/、extension/、tools/、README）
2. 实现服务端：extension WS hub → /v1/models → /v1/chat/completions（非流式）→ 流式 SSE
3. 实现扩展最小链路：offscreen WS 常驻 → ensure_tab → content script sendPrompt → 输出抓取回传
4. 补齐 /v1/responses 与 stop
5. 补齐日志与 smoke tests，整理 quickstart 文档

