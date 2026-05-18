# alllink（Gemini 网页版 MVP）

## 快速开始（用 fake extension 验证服务端链路）

1. 安装依赖

```bash
python -m pip install -r server/requirements.txt
```

2. 启动服务端

```bash
python -m uvicorn server.app.main:app --host 127.0.0.1 --port 9000
```

3. 另开一个终端启动 fake extension（模拟浏览器扩展回传）

```bash
python tools/fake_extension.py
```

4. 跑通流式 smoke test

```bash
python tools/smoke_chat_stream.py
python tools/smoke_responses_stream.py
```

服务端状态检查：

```bash
curl http://127.0.0.1:9000/
curl http://127.0.0.1:9000/healthz
```

## 连接 Gemini 网页版（Chrome/Edge 扩展）

1. 打开浏览器扩展管理页，开启开发者模式，选择“加载已解压的扩展程序”
2. 选择目录：d:\lingdong\alllink\extension
3. 打开 https://gemini.google.com/app 并完成登录
4. 将你的 OpenAI 客户端 base_url 指向：http://127.0.0.1:9000
