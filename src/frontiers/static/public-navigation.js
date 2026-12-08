"use strict";
(() => {
  // Retain the document, audio player and controls while replacing page content.
  let articleActive = document.body.classList.contains("public-page");
  let labels = JSON.parse(document.getElementById("public-controls-translations")?.textContent || "{}");
  let currentURL = location.href, request = null, serial = 0, bootstrapping = null;
  let gameLoaded = !articleActive;
  const persistent = new Set(["sound-dialog", "game-tooltip", "navigation-error", "fullscreen-help"]);
  let homeFrames = articleActive ? null : gameFrames();
  if (articleActive) gameFrames().forEach(element => { element.dataset.articleFrame = ""; });
  const hiddenStates = new Map(), scrollPositions = new Map();
  const controls = document.getElementById("display-controls");
  const languageButton = document.getElementById("language-button");
  const fullscreenButton = document.getElementById("fullscreen-button");
  const metadataSelector = 'title, meta[name="description"], link[rel="canonical"], link[rel="alternate"][hreflang], meta[property^="og:"], meta[name^="twitter:"], script[type="application/ld+json"]';
  const t = message => articleActive ? labels[message] || message : window.FrontiersI18n.t(message);
  if (!window.FrontiersI18n) window.FrontiersI18n = {t: message => labels[message] || message};
  window.FrontiersAudio.bindControls();
  if ("scrollRestoration" in history) history.scrollRestoration = "manual";

  function gameFrames() {
    return [...document.body.children].filter(element =>
      !element.hasAttribute("data-article-frame") && !persistent.has(element.id) && element.tagName !== "SCRIPT");
  }
  function route(url) {
    if (url.origin !== location.origin) return null;
    if (url.pathname === "/") return {language: document.documentElement.lang, page: ""};
    const match = /^\/(ru|en)\/(about|rules|guide)?$/.exec(url.pathname);
    return match ? {language: match[1], page: match[2] || ""} : null;
  }
  function syncLanguageButton() {
    if (articleActive) languageButton.hidden = false;
    const other = document.documentElement.lang === "ru" ? "en" : "ru";
    languageButton.textContent = other.toUpperCase();
    const label = other === "en" ? "Switch to English" : "Переключить на русский";
    languageButton.setAttribute("aria-label", label);
    languageButton.dataset.tooltip = label;
  }
  const standaloneQuery = window.matchMedia("(display-mode: standalone)");
  const fullscreenQuery = window.matchMedia("(display-mode: fullscreen)");
  const isIPhone = /iPhone|iPod/.test(navigator.userAgent);
  function fullscreenAPI() {
    if (document.fullscreenEnabled && document.documentElement.requestFullscreen && document.exitFullscreen)
      return {enter: () => document.documentElement.requestFullscreen(), exit: () => document.exitFullscreen()};
    if (document.webkitFullscreenEnabled && document.documentElement.webkitRequestFullscreen && document.webkitExitFullscreen)
      return {enter: () => document.documentElement.webkitRequestFullscreen(), exit: () => document.webkitExitFullscreen()};
    return null;
  }
  const isFullscreen = () => !!(document.fullscreenElement || document.webkitFullscreenElement);
  const isStandalone = () => navigator.standalone === true || standaloneQuery.matches || fullscreenQuery.matches;
  let fullscreenHelp = null;
  const installationCopy = {
    ru: ["Игра без панелей Safari", "На iPhone запустите Frontiers с экрана «Домой», чтобы играть без адресной строки и панели Safari.",
      "В Safari нажмите «Поделиться» — значок со стрелкой вверх.",
      "Выберите «На экран „Домой“». Если есть переключатель открытия как веб-приложения, включите его.",
      "Нажмите «Добавить» и откройте Frontiers по значку на экране «Домой».", "Понятно", "Как играть на весь экран"],
    en: ["Play without Safari bars", "On iPhone, launch Frontiers from your Home Screen to play without Safari's address bar and toolbar.",
      "In Safari, tap Share — the icon with an upward arrow.",
      "Choose Add to Home Screen. Enable Open as Web App if the switch is shown.",
      "Tap Add, then open Frontiers using its Home Screen icon.", "Got it", "How to play fullscreen"],
  };
  function showFullscreenHelp() {
    if (!fullscreenHelp) {
      fullscreenHelp = document.createElement("dialog");
      fullscreenHelp.id = "fullscreen-help"; fullscreenHelp.className = "sound-dialog fullscreen-help";
      fullscreenHelp.setAttribute("aria-labelledby", "fullscreen-help-title");
      document.body.append(fullscreenHelp);
    }
    const copy = installationCopy[document.documentElement.lang === "en" ? "en" : "ru"];
    const title = document.createElement("h2"), description = document.createElement("p"), steps = document.createElement("ol"), close = document.createElement("button");
    title.id = "fullscreen-help-title"; title.textContent = copy[0]; description.textContent = copy[1];
    for (const text of copy.slice(2, 5)) { const item = document.createElement("li"); item.textContent = text; steps.append(item); }
    close.type = "button"; close.className = "primary"; close.textContent = copy[5]; close.addEventListener("click", () => fullscreenHelp.close());
    fullscreenHelp.replaceChildren(title, description, steps, close);
    fullscreenHelp.showModal();
  }
  let changingFullscreen = false;
  function syncFullscreen() {
    const active = isFullscreen(), native = fullscreenAPI();
    const install = !native && isIPhone && !isStandalone() && !window.FrontiersTelegram;
    fullscreenButton.hidden = !native && !install;
    fullscreenButton.disabled = changingFullscreen;
    fullscreenButton.setAttribute("aria-pressed", String(active));
    const copy = installationCopy[document.documentElement.lang === "en" ? "en" : "ru"];
    const label = install ? copy[6] : t(active ? "Выйти из полноэкранного режима" : "На весь экран");
    fullscreenButton.setAttribute("aria-label", label);
    fullscreenButton.dataset.tooltip = install ? label : t(active ? "Выйти из полноэкранного режима (Esc)" : "На весь экран");
    fullscreenButton.dataset.fullscreenMode = install ? "install" : "native";
    if (install) fullscreenButton.setAttribute("aria-haspopup", "dialog"); else fullscreenButton.removeAttribute("aria-haspopup");
    const paths = active ? "M3 8h5V3M16 3v5h5M3 16h5v5M16 21v-5h5" : "M8 3H3v5M16 3h5v5M3 16v5h5M16 21h5v-5";
    fullscreenButton.innerHTML = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + paths + '"/></svg>';
  }
  fullscreenButton.addEventListener("click", async () => {
    if (changingFullscreen) return;
    const native = fullscreenAPI();
    if (!native) { if (isIPhone && !isStandalone()) showFullscreenHelp(); return; }
    changingFullscreen = true; syncFullscreen();
    try {
      if (isFullscreen()) await native.exit(); else await native.enter();
    } catch {
      // Keep navigation and controls available if the browser denies fullscreen.
    } finally { changingFullscreen = false; syncFullscreen(); }
  });
  document.addEventListener("fullscreenchange", syncFullscreen);
  document.addEventListener("webkitfullscreenchange", syncFullscreen);
  standaloneQuery.addEventListener?.("change", syncFullscreen);
  fullscreenQuery.addEventListener?.("change", syncFullscreen);
  languageButton.addEventListener("click", () => {
    if (!articleActive) return; // The game's handler preserves its current state.
    const other = document.documentElement.lang === "ru" ? "en" : "ru";
    try { localStorage.setItem("frontiers.language", other); } catch {}
    const url = new URL(location.href);
    url.pathname = url.pathname.replace(/^\/(ru|en)\//, "/" + other + "/");
    navigate(url.href);
  });

  function replaceMetadata(doc) {
    document.head.querySelectorAll(metadataSelector).forEach(element => element.remove());
    doc.head.querySelectorAll(metadataSelector).forEach(element => document.head.append(document.importNode(element, true)));
  }
  async function ensureStyles(doc) {
    const existing = new Set([...document.querySelectorAll('link[rel="stylesheet"]')].map(link => link.href));
    await Promise.all([...doc.querySelectorAll('link[rel="stylesheet"]')].filter(link => !existing.has(new URL(link.getAttribute("href"), location.href).href)).map(link => new Promise((resolve, reject) => {
      const style = document.importNode(link, true);
      style.onload = resolve;
      style.onerror = () => { style.remove(); reject(new Error("Styles unavailable")); };
      document.head.insertBefore(style, document.querySelector('link[href="/static/public.css"]'));
    })));
  }
  async function ensureGame(doc) {
    if (gameLoaded) return;
    const data = doc.getElementById("public-translations");
    if (data && !document.getElementById(data.id)) document.head.append(document.importNode(data, true));
    for (const original of doc.querySelectorAll("script[src]")) {
      const source = new URL(original.getAttribute("src"), location.href).href;
      if ([...document.scripts].some(script => script.src === source)) continue;
      await new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = source;
        script.onload = resolve;
        script.onerror = () => { script.remove(); reject(new Error("Game script unavailable")); };
        document.head.append(script);
      });
    }
    gameLoaded = true;
  }
  function hideGame() {
    if (!homeFrames || articleActive) return;
    homeFrames = gameFrames();
    for (const element of homeFrames) {
      hiddenStates.set(element, element.hidden);
      if (element instanceof HTMLDialogElement && element.open) element.close();
      element.dataset.gameFrame = "";
      element.hidden = true;
    }
  }
  function removeArticles() {
    document.querySelectorAll("[data-article-frame]").forEach(element => element.remove());
  }
  function showArticle(doc) {
    hideGame(); removeArticles();
    for (const original of doc.body.children) {
      if (original.tagName === "SCRIPT" || persistent.has(original.id)) continue;
      const element = document.importNode(original, true);
      element.querySelector("#display-controls")?.remove();
      element.dataset.articleFrame = "";
      document.body.append(element);
    }
    document.querySelector(".public-header").append(controls);
    document.body.classList.remove("in-room", "in-lobby", "in-match");
    document.body.classList.add("public-page");
  }
  function showHome(doc) {
    removeArticles();
    if (!homeFrames) {
      for (const original of doc.body.children) {
        if (original.tagName === "SCRIPT" || persistent.has(original.id)) continue;
        const element = document.importNode(original, true);
        element.querySelector("#display-controls")?.remove();
        document.body.append(element);
      }
      homeFrames = gameFrames();
    } else {
      for (const element of homeFrames) {
        element.hidden = hiddenStates.get(element) ?? element.hidden;
        element.removeAttribute("data-game-frame");
      }
    }
    document.body.classList.remove("public-page");
    document.querySelector(".topbar").append(controls);
  }
  function showError() {
    let message = document.getElementById("navigation-error");
    if (!message) {
      message = document.createElement("div"); message.id = "navigation-error";
      message.setAttribute("role", "alert"); document.body.append(message);
    }
    message.textContent = document.documentElement.lang === "ru" ? "Не удалось открыть страницу. Проверьте соединение и попробуйте ещё раз." : "Could not open the page. Check your connection and try again.";
    message.hidden = false;
  }
  async function navigate(href, {pop = false, replace = false, keepScroll = false} = {}) {
    const url = new URL(href, location.href), target = route(url);
    if (!target) return false;
    const token = ++serial;
    request?.abort();
    const controller = new AbortController(); request = controller;
    const timeout = setTimeout(() => controller.abort(), 15000);
    scrollPositions.set(currentURL, [scrollX, scrollY]);
    try {
      const response = await fetch(url.href, {signal: controller.signal});
      if (!response.ok) throw new Error("Page unavailable");
      const doc = new DOMParser().parseFromString(await response.text(), "text/html");
      if (target.page ? !doc.querySelector("main.public-content") : !doc.getElementById("landing")) throw new Error("Invalid page");
      await ensureStyles(doc);
      if (bootstrapping) await bootstrapping;
      if (token !== serial) return false;
      if (target.page) showArticle(doc); else showHome(doc);
      articleActive = !!target.page;
      labels = JSON.parse(doc.getElementById("public-controls-translations")?.textContent || "{}");
      if (!pop) history[replace ? "replaceState" : "pushState"](null, "", url.href);
      document.documentElement.lang = target.language;
      document.documentElement.dataset.pageLanguage = target.language;
      window.FrontiersI18n.setLanguage?.(target.language);
      // Game localization updates its own URL; the requested public URL wins.
      history.replaceState(null, "", url.href);
      replaceMetadata(doc);
      if (!articleActive && !gameLoaded) {
        bootstrapping = ensureGame(doc);
        try { await bootstrapping; } finally { bootstrapping = null; }
      }
      if (token !== serial) return false;
      if (!articleActive) window.dispatchEvent(new Event("frontiers:resume-game"));
      currentURL = location.href;
      syncLanguageButton(); syncFullscreen(); window.FrontiersAudio.syncControls();
      document.getElementById("navigation-error")?.setAttribute("hidden", "");
      const position = pop || keepScroll ? scrollPositions.get(url.href) || [0, 0] : [0, 0];
      window.scrollTo(...position);
      if (!pop && !keepScroll) {
        const heading = document.querySelector(articleActive ? "[data-article-frame] h1" : "#landing h1");
        if (heading) { heading.tabIndex = -1; heading.focus({preventScroll: true}); }
      }
      return true;
    } catch {
      if (token === serial) {
        if (pop) history.replaceState(null, "", currentURL);
        showError();
      }
      return false;
    } finally {
      clearTimeout(timeout);
      if (request === controller) request = null;
    }
  }
  document.addEventListener("click", event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("a[href]");
    if (!link || link.hasAttribute("download") || (link.target && link.target !== "_self")) return;
    const url = new URL(link.href);
    if (!route(url) || (url.hash && url.pathname === location.pathname && url.search === location.search)) return;
    event.preventDefault(); navigate(url.href);
  });
  window.addEventListener("popstate", () => { if (route(new URL(location.href))) navigate(location.href, {pop: true}); });
  window.FrontiersNavigation = {
    navigate, syncFullscreen,
    syncLocation() { currentURL = location.href; return navigate(currentURL, {replace: true, keepScroll: true}); },
    get articleActive() { return articleActive; },
    get navigating() { return request !== null; },
  };
  syncLanguageButton(); syncFullscreen();
})();
