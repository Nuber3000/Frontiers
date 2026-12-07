"use strict";
(() => {
  // Only included by /telegram. Launch data is never put into storage or URLs.
  const app = window.Telegram?.WebApp;
  const ready = (async () => {
    if (!app?.initData) throw new Error("Откройте игру через бота Telegram.");
    app.ready(); app.expand();
    const response = await fetch("/api/telegram/session", {
      method: "POST", credentials: "same-origin", cache: "no-store",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({init_data: app.initData}), signal: AbortSignal.timeout(10000),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Не удалось подтвердить вход из Telegram.");
    return result;
  })();
  ready.catch(() => {}); // boot() owns the visible error and keeps entry disabled.
  window.FrontiersTelegram = Object.freeze({ready});
})();
