"use strict";
window.FrontiersOffline = (() => {
  let registration = null, ready = false, total = 0, busy = false, initialization = null, downloadProgress = null;
  let showInfo, notify, changed = () => {};
  const tr = (ru, en) => document.documentElement.lang === "en" ? en : ru;
  const node = (tag, text = "") => { const element = document.createElement(tag); element.textContent = text; return element; };
  const supported = () => "serviceWorker" in navigator && window.isSecureContext;
  function message(type, progress) {
    return new Promise((resolve, reject) => {
      const worker = navigator.serviceWorker.controller || registration?.active;
      if (!worker) { reject(new Error("worker_not_ready")); return; }
      const channel = new MessageChannel();
      let timeout;
      const reset = () => { clearTimeout(timeout); timeout = setTimeout(() => { channel.port1.close(); reject(new Error("download_timeout")); }, 300000); }; reset();
      channel.port1.onmessage = ({data}) => {
        reset();
        if (data.progress) { progress?.(data.progress); return; }
        clearTimeout(timeout); channel.port1.close();
        if (data.error) reject(new Error(data.error)); else resolve(data);
      };
      worker.postMessage({type}, [channel.port2]);
    });
  }
  function update() { changed(); window.dispatchEvent(new Event("frontiers:offline-state")); }
  async function start() {
    if (!supported() || location.pathname === "/telegram") return;
    try {
      registration = await navigator.serviceWorker.getRegistration("/");
      if (navigator.onLine) {
        try { registration = await navigator.serviceWorker.register("/service-worker.js", {scope: "/", updateViaCache: "none"}); }
        catch (error) { if (!registration) throw error; }
      }
      if (!registration) return;
      registration.addEventListener("updatefound", () => {
        const worker = registration.installing;
        worker?.addEventListener("statechange", () => {
          if (worker.state === "installed" && registration.waiting && navigator.serviceWorker.controller) {
            notify?.(tr("Доступна новая версия. Завершите матч и закройте окна Frontiers, затем откройте игру снова.", "An update is ready. Finish your match, close the Frontiers windows, then reopen the game."));
            update();
          }
        });
      });
      await navigator.serviceWorker.ready;
      const status = await message("status"); ready = status.ready; total = status.total; update();
    } catch { /* Online play remains available if storage/worker installation fails. */ }
  }
  function show() {
    const section = node("section"); section.className = "profile-dialog offline-dialog";
    section.append(node("h2", tr("Офлайн-игра", "Offline play")), node("p", tr("Скачайте игру один раз, чтобы запускать матчи с ботом без интернета. Сохраняются правила, все фракции, иллюстрации, анимации и звуки.", "Download the game once to start bot matches without an internet connection. Rules, all factions, artwork, animations and sounds are included.")));
    const status = node("p"), progress = node("progress"), download = node("button"), updateNotice = node("p");
    updateNotice.className = "muted small";
    status.id = "offline-status"; status.setAttribute("role", "status"); progress.id = "offline-progress"; progress.max = 100; progress.value = 0; progress.hidden = !busy;
    download.id = "offline-download"; download.type = "button"; download.className = "primary";
    const render = () => {
      updateNotice.hidden = !registration?.waiting;
      updateNotice.textContent = tr("Обновление загружено. Завершите матч, закройте все окна Frontiers и запустите игру снова.", "An update has downloaded. Finish your match, close all Frontiers windows and reopen the game.");
      download.textContent = busy ? tr("Загрузка…", "Downloading…") : ready ? tr("Проверить готовность", "Check readiness") : tr("Скачать игру", "Download game");
      download.disabled = busy || !navigator.onLine || !(registration?.active || navigator.serviceWorker?.controller);
      progress.hidden = !busy;
      if (downloadProgress) progress.value = downloadProgress.total ? downloadProgress.bytes / downloadProgress.total * 100 : 0;
      if (!supported()) status.textContent = tr("Офлайн-режим недоступен в этом браузере.", "Offline mode is unavailable in this browser.");
      else if (busy && downloadProgress) status.textContent = tr(`Скачано ${Math.floor(downloadProgress.bytes/1048576)} из ${Math.ceil(downloadProgress.total/1048576)} МБ`, `Downloaded ${Math.floor(downloadProgress.bytes/1048576)} of ${Math.ceil(downloadProgress.total/1048576)} MB`);
      else if (ready) status.textContent = tr("Игра готова к запуску без интернета.", "The game is ready to launch offline.");
      else if (!navigator.onLine) status.textContent = tr("Подключитесь к интернету, чтобы скачать офлайн-игру.", "Connect to the internet to download the offline game.");
      else status.textContent = registration ? tr(`Размер загрузки: около ${Math.ceil(total/1048576)} МБ.`, `Download size: about ${Math.ceil(total/1048576)} MB.`) : tr("Подготавливаем загрузку…", "Preparing download…");
    };
    download.addEventListener("click", async () => {
      if (busy) return; busy = true; downloadProgress = null; progress.hidden = false; render();
      try {
        const estimate = await navigator.storage?.estimate?.();
        if (estimate?.quota && estimate.quota - estimate.usage < total * 1.1) throw new Error("storage_full");
        await message("prepare", value => { downloadProgress = value; changed(); });
        ready = true; await navigator.storage?.persist?.().catch(() => false); update();
      } catch (error) {
        notify(error.message === "storage_full" ? tr("Недостаточно места для офлайн-игры. Освободите память и повторите загрузку.", "Not enough storage for the offline game. Free some space and try again.") : tr("Не удалось скачать игру полностью. Проверьте соединение и повторите загрузку.", "The full download failed. Check your connection and try again."));
      } finally { busy = false; changed(); }
    });
    section.append(status, progress, download, updateNotice, node("p", tr("Колоды сохраняются на устройстве. Изменения колод аккаунта отправятся на сервер после подключения. Поиск соперника и рейтинг требуют интернета.", "Decks are saved on this device. Account deck changes upload when you reconnect. Matchmaking and rating require an internet connection.")));
    changed = render; render(); showInfo(section);
  }
  window.addEventListener("online", update); window.addEventListener("offline", update);
  navigator.serviceWorker?.addEventListener("controllerchange", () => { message("status").then(status => { ready = status.ready; total = status.total; update(); }).catch(() => {}); });
  initialization = start();
  return {get ready() { return ready; }, get supported() { return supported(); },
    async init(open, toast) {
      showInfo = open; notify = toast;
      document.getElementById("offline-button")?.addEventListener("click", show);
      initialization.then(update);
    }, show};
})();
