"use strict";
(() => {
  // Only included by /telegram. Launch data is never put into storage or URLs.
  const app = window.Telegram?.WebApp;
  const coordinator = window.FrontiersCoordinatorOrigin || "";
  const request = (path,options={})=>fetch(coordinator+path,{credentials:coordinator?"include":"same-origin",...options});
  const ready = (async () => {
    if (!app?.initData) throw new Error("Откройте игру через бота Telegram.");
    app.ready(); app.expand();
    const config = await request("/api/serverless/config", {cache:"no-store"}).then(r=>r.json());
    let cloudProof = "";
    if (config.enabled) {
      const {challenge} = await request("/api/serverless/launch", {cache:"no-store"}).then(r=>r.json());
      const result = await call("session", {challenge});
      cloudProof = result.proof;
    }
    const response = await request("/api/telegram/session", {
      method: "POST", cache: "no-store",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(cloudProof ? {cloud_proof:cloudProof} : {init_data: app.initData}), signal: AbortSignal.timeout(10000),
    });
    const result = await response.json();
    if (!response.ok && cloudProof && [401,403].includes(response.status)
        && coordinator && new URL(coordinator).origin !== location.origin) {
      // A client may reject even partitioned cross-site cookies. Retry as first party.
      location.replace(new URL("/telegram" + location.search + location.hash, coordinator).href);
      return new Promise(() => {});
    }
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Не удалось подтвердить вход из Telegram.");
    return result;
  })();
  ready.catch(() => {}); // boot() owns the visible error and keeps entry disabled.
  function call(name, input) {
    return new Promise((resolve,reject) => {
      if (!app?.Serverless?.call) return reject(new Error("Обновите Telegram для игры через Serverless."));
      const timeout = setTimeout(()=>reject(new Error("Сервер Telegram не ответил.")),15000);
      app.Serverless.call(name,input,(error,result)=>{
        clearTimeout(timeout);
        if (error) reject(new Error(error.message || "Сервер Telegram не ответил."));
        else resolve(result);
      });
    });
  }
  window.FrontiersTelegram = Object.freeze({ready,call});
})();
