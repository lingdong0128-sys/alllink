let activeRequestId = null;
let pollTimer = null;
let lastText = "";
let lastChangeAt = 0;

function isVisible(el) {
  if (!el) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}

function findPromptInput() {
  const candidates = Array.from(
    document.querySelectorAll('textarea, div[contenteditable="true"]')
  ).filter((el) => isVisible(el) && !el.disabled);

  const preferred = candidates.find((el) => {
    const label = (el.getAttribute("aria-label") || "").toLowerCase();
    return label.includes("prompt") || label.includes("message") || label.includes("输入");
  });
  return preferred || candidates[0] || null;
}

function findSendButton() {
  const buttons = Array.from(document.querySelectorAll("button")).filter(isVisible);
  const byLabel = buttons.find((b) => {
    const label = (b.getAttribute("aria-label") || "").toLowerCase();
    const text = (b.innerText || "").trim().toLowerCase();
    return label.includes("send") || label.includes("提交") || label.includes("发送") || text === "send" || text === "发送";
  });
  if (byLabel) return byLabel;
  const submit = document.querySelector('button[type="submit"]');
  if (submit && isVisible(submit)) return submit;
  return null;
}

function findStopButton() {
  const buttons = Array.from(document.querySelectorAll("button")).filter(isVisible);
  return (
    buttons.find((b) => {
      const label = (b.getAttribute("aria-label") || "").toLowerCase();
      const text = (b.innerText || "").trim().toLowerCase();
      return label.includes("stop") || text.includes("stop") || text.includes("停止");
    }) || null
  );
}

function getConversationText() {
  const main = document.querySelector("main");
  const el = main || document.body;
  return (el.innerText || "").replace(/\r\n/g, "\n");
}

function setInputValue(input, text) {
  if (input.tagName.toLowerCase() === "textarea") {
    input.focus();
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return;
  }
  input.focus();
  input.innerText = text;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function sendPrompt(requestId, prompt) {
  const input = findPromptInput();
  if (!input) {
    chrome.runtime.sendMessage({
      target: "background",
      type: "prompt_error",
      request_id: requestId,
      message: "找不到输入框（请确认已进入 gemini.google.com/app 且已登录）"
    });
    return;
  }

  activeRequestId = requestId;
  lastText = getConversationText();
  lastChangeAt = Date.now();

  setInputValue(input, prompt);

  const sendBtn = findSendButton();
  if (sendBtn) {
    sendBtn.click();
  } else {
    input.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true })
    );
  }

  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(() => {
    if (!activeRequestId) return;
    const text = getConversationText();
    if (text.length > lastText.length) {
      const delta = text.slice(lastText.length);
      lastText = text;
      lastChangeAt = Date.now();
      chrome.runtime.sendMessage({
        target: "background",
        type: "prompt_delta",
        request_id: activeRequestId,
        text: delta
      });
    }

    const stopBtn = findStopButton();
    const quietMs = Date.now() - lastChangeAt;
    if (!stopBtn && quietMs > 1200) {
      const doneId = activeRequestId;
      activeRequestId = null;
      clearInterval(pollTimer);
      pollTimer = null;
      chrome.runtime.sendMessage({
        target: "background",
        type: "prompt_done",
        request_id: doneId
      });
    }
  }, 300);
}

function stopPrompt(requestId) {
  if (!activeRequestId || activeRequestId !== requestId) return;
  const stopBtn = findStopButton();
  if (stopBtn) stopBtn.click();
  const doneId = activeRequestId;
  activeRequestId = null;
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  chrome.runtime.sendMessage({
    target: "background",
    type: "prompt_done",
    request_id: doneId
  });
}

chrome.runtime.onMessage.addListener((msg) => {
  if (!msg || msg.target !== "content") return;
  if (msg.type === "send_prompt") {
    sendPrompt(msg.request_id, msg.prompt || "");
    return;
  }
  if (msg.type === "stop") {
    stopPrompt(msg.request_id);
    return;
  }
});

