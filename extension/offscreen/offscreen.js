let ws = null;
let backoffMs = 500;

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;

  ws = new WebSocket("ws://127.0.0.1:9000/ws/extension");

  ws.addEventListener("open", () => {
    backoffMs = 500;
    ws.send(JSON.stringify({ type: "hello", agent: "alllink-extension", version: "0.1.0" }));
  });

  ws.addEventListener("message", (ev) => {
    let data;
    try {
      data = JSON.parse(ev.data);
    } catch (_) {
      return;
    }
    chrome.runtime.sendMessage({
      target: "background",
      type: "server_command",
      command: data
    });
  });

  ws.addEventListener("close", () => {
    scheduleReconnect();
  });

  ws.addEventListener("error", () => {
    console.error("ws error");
    try {
      ws.close();
    } catch (_) {}
  });
}

function scheduleReconnect() {
  const ms = backoffMs;
  backoffMs = Math.min(backoffMs * 2, 5000);
  setTimeout(() => connect(), ms);
}

chrome.runtime.onMessage.addListener((msg) => {
  if (!msg || msg.target !== "offscreen") return;
  if (!ws || ws.readyState !== WebSocket.OPEN) return;

  if (msg.type === "prompt_delta") {
    ws.send(JSON.stringify({ type: "prompt_delta", request_id: msg.request_id, text: msg.text || "" }));
    return;
  }
  if (msg.type === "prompt_done") {
    ws.send(JSON.stringify({ type: "prompt_done", request_id: msg.request_id }));
    return;
  }
  if (msg.type === "prompt_error") {
    ws.send(JSON.stringify({ type: "prompt_error", request_id: msg.request_id, message: msg.message || "error" }));
    return;
  }
});

connect();
