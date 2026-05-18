async function ensureOffscreen() {
  if (chrome.offscreen?.hasDocument) {
    const has = await chrome.offscreen.hasDocument();
    if (has) return;
  }
  try {
    await chrome.offscreen.createDocument({
      url: "offscreen/offscreen.html",
      reasons: [chrome.offscreen.Reason.WORKERS],
      justification: "Maintain websocket connection to local server"
    });
  } catch (e) {
    console.error("offscreen createDocument failed", e);
  }
}

chrome.runtime.onInstalled.addListener(() => {
  void ensureOffscreen();
});

chrome.runtime.onStartup.addListener(() => {
  void ensureOffscreen();
});

async function ensureGeminiTab(openUrl) {
  const urlPrefix = "https://gemini.google.com/";
  const tabs = await chrome.tabs.query({ url: `${urlPrefix}*` });
  if (tabs.length > 0 && tabs[0].id != null) {
    const tabId = tabs[0].id;
    await chrome.tabs.update(tabId, { active: true });
    await chrome.windows.update(tabs[0].windowId, { focused: true });
    return tabId;
  }
  const tab = await chrome.tabs.create({ url: openUrl || "https://gemini.google.com/app" });
  return tab.id;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || msg.target !== "background") return;

  if (msg.type === "server_command") {
    const command = msg.command;
    if (!command || typeof command.type !== "string") return;

    if (command.type === "send_prompt") {
      (async () => {
        const tabId = await ensureGeminiTab(command.open_url);
        if (tabId == null) return;
        await chrome.tabs.sendMessage(tabId, {
          target: "content",
          type: "send_prompt",
          request_id: command.request_id,
          prompt: command.prompt
        });
      })();
      return;
    }

    if (command.type === "stop") {
      (async () => {
        const tabId = await ensureGeminiTab(command.open_url);
        if (tabId == null) return;
        await chrome.tabs.sendMessage(tabId, {
          target: "content",
          type: "stop",
          request_id: command.request_id
        });
      })();
      return;
    }
  }

  if (msg.type === "prompt_delta" || msg.type === "prompt_done" || msg.type === "prompt_error") {
    chrome.runtime.sendMessage({
      target: "offscreen",
      ...msg
    });
    return;
  }

  if (msg.type === "ping") {
    sendResponse({ ok: true });
    return true;
  }
});
