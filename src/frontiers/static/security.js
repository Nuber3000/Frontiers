"use strict";
(() => {
  let loading, active;
  const t = (...args) => window.FrontiersI18n.t(...args);
  function load() {
    if (window.turnstile) return Promise.resolve();
    if (!loading) loading = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
      const timer = setTimeout(() => { script.remove(); loading = null; reject(new Error(t("Сервис проверки недоступен. Повторите попытку позже."))); }, 15000);
      script.onload = () => { clearTimeout(timer); resolve(); };
      script.onerror = () => { clearTimeout(timer); script.remove(); loading = null; reject(new Error(t("Сервис проверки недоступен. Повторите попытку позже."))); };
      document.head.append(script);
    });
    return loading;
  }
  function verify(challenge) {
    if (active) return Promise.reject(new Error(t("Сначала завершите проверку.")));
    active = (async () => {
      await load();
      return new Promise((resolve, reject) => {
        const dialog = document.createElement("dialog"), title = document.createElement("h2");
        const widget = document.createElement("div"), message = document.createElement("p"), cancel = document.createElement("button");
        title.textContent = t("Проверка безопасности");
        message.textContent = t("Подтвердите, что вы не робот.");
        message.setAttribute("role", "status");
        cancel.textContent = t("Отмена"); cancel.type = "button";
        dialog.append(title, message, widget, cancel); document.body.append(dialog);
        let id, settled = false;
        function finish(error) {
          if (settled) return;
          settled = true;
          if (id !== undefined) window.turnstile.remove(id);
          dialog.close(); dialog.remove();
          if (error) reject(error); else resolve();
        }
        cancel.onclick = () => finish(new Error(t("Проверка отменена.")));
        dialog.addEventListener("cancel", event => { event.preventDefault(); cancel.click(); });
        dialog.showModal();
        try {
          id = window.turnstile.render(widget, {
            sitekey: challenge.site_key, action: challenge.action, cData: challenge.challenge,
            theme: "dark", language: window.FrontiersI18n.language,
            callback: async token => {
              cancel.disabled = true;
              try {
                const response = await fetch((window.FrontiersCoordinatorOrigin || "") + "/api/security/verify", {
                  method: "POST", credentials: window.FrontiersCoordinatorOrigin ? "include" : "same-origin", headers: {"Content-Type":"application/json"},
                  body: JSON.stringify({challenge: challenge.challenge, token}), signal: AbortSignal.timeout(10000),
                });
                const result = await response.json();
                if (!response.ok) throw new Error(t(typeof result.detail === "string" ? result.detail : "Проверка не пройдена. Повторите действие."));
                finish();
              } catch (error) { finish(error); }
            },
            "error-callback": () => finish(new Error(t("Сервис проверки недоступен. Повторите попытку позже."))),
            "expired-callback": () => finish(new Error(t("Проверка устарела. Повторите действие."))),
          });
        } catch (error) { finish(error); }
      });
    })().finally(() => { active = null; });
    return active;
  }
  window.FrontiersSecurity = {verify};
})();
