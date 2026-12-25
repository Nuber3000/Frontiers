"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const i18n = window.FrontiersI18n;
  const {t} = i18n;
  const gameHomePath = () => window.FrontiersTelegram ? "/telegram" : i18n.homePath();
  const audio = window.FrontiersAudio;
  const ROWS = ["melee", "ranged", "siege"];
  const ROW_NAMES = {melee: "Ближний бой", ranged: "Дальний бой", siege: "Осада"};
  const ROW_GLYPHS = {melee: "⚔", ranged: "➶", siege: "♜"};
  const WEATHER = {frost: ["melee"], fog: ["ranged"], rain: ["siege"], storm: ["ranged", "siege"]};
  const EFFECT_TEXT = {
    ensoulment: "На поле собирает души карт соперника, уничтоженных Казнью, включая автоматически казнённых шпионов. За каждые 3 души возвращает выбранный отряд из вашего сброса, кроме героев и шпионов. В ход соперника выбор откладывается до начала вашего хода. Если воскрешать некого, заполненный счётчик обнуляется.",
    spy: "Выходит на сторону соперника и даёт вам две карты из колоды.",
    medic: "Возвращает выбранный отряд из вашего сброса. Герои недоступны.",
    revival: "Возвращает выбранный отряд из вашего сброса кроме героев и шпионов.",
    bond: "Базовая сила умножается на число одинаковых отрядов в вашем ряду.",
    morale: "Добавляет 1 к силе других ваших отрядов в ряду, кроме героев.",
    muster: "Призывает связанные отряды из вашей руки и колоды.",
    horn: "Удваивает силу других ваших отрядов в ряду. Эффекты штандартов не складываются.",
    mushroom: "Обращает Берсерков своего ряда во вторую форму.",
    berserker: "Мухомор обращает отряд во вторую форму. Превращение сохраняется.",
    stormborn: "Невосприимчив к погоде. При Шторме удваивает свою силу. Складывается с усилением ряда.",
    avenger: "При уходе в сброс призывает отряд.",
    scorch_melee: "Казнит сильнейшие рукопашные отряды соперника, если сила его ряда не меньше 10.",
    scorch_ranged: "Казнит сильнейшие дальнобойные отряды соперника, если сила его ряда не меньше 10.",
    scorch_siege: "Казнит сильнейшие осадные отряды соперника, если сила его ряда не меньше 10.",
  };
  let tutorial, pendingEntry = null;
  let catalogSource, catalog, definitions = new Map(), state = null, socket = null;
  let connectionText = "Карточная дуэль для двоих", connectionMode = "";
  let localWorker = null, localReply = null, localRequestId = 0;
  let botLaunch = null;
  const BOT_LOADING_STAGES = {runtime: "Загружаем движок для игры с ботом…", rules: "Подготавливаем правила и карты…", ready: "Открываем выбор колоды…"};
  let profile = null, activeSavedDeck = null, storageWarningShown = false;
  let selected = null, swaps = new Set(), deck = [], leader = "sun", dirtyDeck = false;
  let connected = false, busy = false, pendingVersion = null, reconnectDelay = 700;
  let retryTimer = null, heartbeat = null, toastTimer = null;
  let deckFilter = "all";
  let starterChoice = null, starterMatch = null;
  let mulliganIndex = 0, resultDismissed = false, resultSignature = "";
  let resultMinimized = false, resultTimer = null, resultReadyAt = 0;
  let noticeQueue = [], currentNotice = null, noticeAnimation = null, noticeSerial = 0;
  let leaderPreview = null, leaderPreviewAnimation = null;
  let viewingBoardDuringChoice = false;
  const burningCards = new Map();
  const artworkCache = new Map();
  const animatedArtwork = new WeakMap();
  let tableCardNodes = null;
  const decodedArtwork = new Map();
  const scorchFire = new window.FrontiersFire();
  const weatherEffects = new window.FrontiersWeather();
  let scorchFrame = null, scorchTick = null;
  const opponentPlayer = new window.FrontiersOpponentPlay();
  let opponentPresentation = null, lastPresentedPlay = "";
  const opponentStates = [];
  const FILTERS = [["all", "cards", "Все карты"], ["melee", "melee", "Ближний бой"],
    ["ranged", "ranged", "Дальний бой"], ["siege", "siege", "Осада"],
    ["hero", "crown", "Герои"], ["weather", "sun", "Погода"], ["special", "banner", "Особые"]];
  const ICON_PATHS = {
    expand: ["M8 3H3v5M16 3h5v5M3 16v5h5M16 21h5v-5"],
    collapse: ["M3 8h5V3M16 3v5h5M3 16h5v5M16 21v-5h5"],
    cards: ["M7 5h12v16H7z", "M4 17H2V2h12v1", "M10 8h6M10 11h6"],
    ting: ["M2 7h10v15H2z", "M6 3h10v15h-2", "M19 3v9m-3-3 3 3 3-3"],
    melee: ["M8 15 18 3l3-1-1 3L10 17Z", "m6 13 6 6M5 18l3 3M7 17l-3 4M3 20l1 1"],
    ranged: ["M5 3C14 1 23 10 21 21", "M5 3 7 17 21 21", "M3 21 20 4m-5 1 5-1-1 5M4 17h3v3"],
    agile: ["M8 2.5C16 1 23.5 8 21.5 17.5L20.2 16.5C21.5 8.5 15.8 2.5 8.4 3.8Z", "M8 3 10 13 21 17", "M9 15 22 2m-4 1 4-1-1 4", "M2 10.5 5 12l5 5-2 2-5-5-1-3.5Z", "M6.5 19.5l5-5M9.4 18.4l3 3M11.5 22l2-2"],
    siege: ["M3 16h18v2H3ZM7 16l5-9 6 9M4 5l15 7M4 3l-1 4M11 5l2 2", "M8 20a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0ZM22 20a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0Z"],
    crown: ["m3 7 4 4 5-7 5 7 4-4-2 12H5L3 7Z", "M6 16h12"],
    sun: ["M16 12a4 4 0 1 0-8 0 4 4 0 0 0 8 0Z", "M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2"],
    banner: ["M5 22V3m0 1c5-5 9 5 15 0v11c-6 5-10-5-15 0"],
    spy: ["M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z", "M15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0Z"],
    medic: ["M9 3h6v6h6v6h-6v6H9v-6H3V9h6V3Z"],
    revival: ["M7 9l5-5 5 5", "M12 4v12", "M7 14c-2.5.8-4 2-4 3.5C3 19.4 7 21 12 21s9-1.6 9-3.5c0-1.5-1.5-2.7-4-3.5"],
    bond: ["m9 8 3-3a4 4 0 0 1 6 6l-3 3M15 16l-3 3a4 4 0 0 1-6-6l3-3M8 16l8-8"],
    morale: ["M12 3 3 12h6v9h6v-9h6L12 3Z"],
    muster: ["M15 6a3 3 0 1 0-6 0 3 3 0 0 0 6 0ZM7 8a2 2 0 1 0-4 0 2 2 0 0 0 4 0ZM21 8a2 2 0 1 0-4 0 2 2 0 0 0 4 0Z", "M8 21v-5a4 4 0 0 1 8 0v5M3 19v-5a2 2 0 0 1 3-2M21 19v-5a2 2 0 0 0-3-2"],
    bear: ["M3 2 7 1l3 3h4l3-3 4 1 2 4-3 4 2 5-3 5-7 3-7-3-3-5 2-5-3-4 2-4Z M4 5l2-1 1 2-2 1-1-2Z M17 6l1-2 2 1-1 2-2-1Z M5 9l5 2-3 1-2-3Z M14 11l5-2-2 3-3-1Z M5 13l4 2-1 2 3 3-4-1-2-6Z M15 15l4-2-2 6-4 1 3-3-1-2Z M9 16l3 1 3-1-1 3-2 2-2-2-1-3Z", "M9 12h6l-3 3-3-3Z"],
    avenger: ["M3 22V10a9 9 0 0 1 18 0v12l-3-2-3 2-3-2-3 2-3-2-3 2Z", "M6.5 10.5l4 1.5-1 2-2-1-1-2.5ZM17.5 10.5l-4 1.5 1 2 2-1 1-2.5Z"],
    unknown: ["M12 2 22 12 12 22 2 12 12 2Z", "M9 9a3 3 0 1 1 4 3v3M13 18h.1"],
    frost: ["M12 1v22M2.47 6.5 21.53 17.5M2.47 17.5 21.53 6.5",
      "M8 2.5 12 6.5 16 2.5M8 21.5 12 17.5 16 21.5",
      "M18.23 3.79 16.76 9.25 22.23 10.71M5.77 20.21 7.24 14.75 1.77 13.29",
      "M5.77 3.79 7.24 9.25 1.77 10.71M18.23 20.21 16.76 14.75 22.23 13.29"],
    fog: ["M3 6h18M1 10h17M6 14h17M3 18h16"],
    rain: ["M4 12a3.5 3.5 0 0 1 0-7 5 5 0 0 1 9-1 4 4 0 0 1 5 8H4Z", "m6 16-2 4m8-4-2 4m8-4-2 4"],
    storm: ["M13 2 5 14h7l-1 8 8-13h-7l1-7Z"],
    ensoulment: ["M12 2C7 7 6 10 6 14a6 6 0 0 0 12 0c0-4-1-7-6-12Z", "M9 13h.1M15 13h.1M9 17q3 3 6 0", "M3 9 1 7m20 0-2 2"],
    udul_portal: ["M12 2C2 2 2 22 12 22S22 2 12 2Z", "M12 6c-5 0-5 12 0 12s5-12 0-12", "M7 15 3 12l2 7 4 2m8-6 4-3-2 7-4 2"],
    stormborn: ["M4 10a3 3 0 0 1 0-6 4 4 0 0 1 7-1 3 3 0 0 1 4 3", "M17 3 11 12h5l-1 6 7-10h-5V3Z", "M2 16h8M2 20l3 2 3-2 3 2 3-2 3 2 4-2"],
    scorch: ["M8 20v-3c-7-4-5-15 4-15s11 11 4 15v3H8Z", "M7 9h3v3H7ZM14 9h3v3h-3ZM12 12l-1 3h2l-1-3ZM10 17v3m4-3v3"],
    mushroom: ["M2 12a10 10 0 0 1 20 0H2ZM9 12v8h6v-8M7 21h10", "M7 8h.1M14 5h.1M17 9h.1"],
    decoy: ["M5 4h14M12 4v18M3 10l9-2 9 2M8 10l-1 9h10l-1-9", "M15 4a3 3 0 1 0-6 0"],
    opponent: ["M6 9V7a6 6 0 0 1 12 0v2l-2 6-4 3-4-3-2-6Z", "m8 9 3 1m2 0 3-1M2 23v-3l6-4m8 0 6 4v3M12 18v5"],
  };
  const ABILITY_ICONS = {
    spy: "spy", medic: "medic", bond: "bond", morale: "morale", muster: "muster",
    horn: "banner", mushroom: "mushroom", berserker: "bear", avenger: "avenger",
    stormborn: "stormborn", ensoulment: "ensoulment",
    scorch_melee: "scorch_melee", scorch_ranged: "scorch_ranged", scorch_siege: "scorch_siege",
  };
  function icon(key, className = "") {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", `icon ${className}`);
    if (key === "ranged") svg.classList.add("bow-icon");
    if (key === "agile") svg.classList.add("agile-icon");
    if (key === "avenger") svg.classList.add("ghost-icon");
    if (key === "bear") svg.classList.add("bear-icon");
    if (key === "frost") svg.classList.add("frost-icon");
    svg.dataset.icon = key;
    svg.setAttribute("aria-hidden", "true");
    function paths(parent, shapes) {
      for (const d of shapes) {
        const path = document.createElementNS(svg.namespaceURI, "path"); path.setAttribute("d", d); parent.append(path);
      }
    }
    if (["scorch_melee", "scorch_ranged", "scorch_siege"].includes(key)) {
      const skull = document.createElementNS(svg.namespaceURI, "g");
      skull.setAttribute("transform", "translate(-1 -1) scale(.87)");
      paths(skull, ICON_PATHS.scorch); svg.append(skull);
      const marker = document.createElementNS(svg.namespaceURI, "g");
      marker.setAttribute("transform", "translate(12 12) scale(.5)");
      const backing = document.createElementNS(svg.namespaceURI, "circle");
      for (const [attribute, value] of Object.entries({cx: "12", cy: "12", r: "13", fill: "#e2d9bd", stroke: "none"})) backing.setAttribute(attribute, value);
      marker.append(backing); paths(marker, ICON_PATHS[key.slice(7)]); svg.append(marker);
    } else {
      paths(svg, ICON_PATHS[key] || ICON_PATHS.unknown);
    }
    return svg;
  }
  function artClass(card, faction = renderingFaction()) {
    if (card.key === "decoy" && faction === "udul") return "art-udul_decoy";
    return card.key === "horn" && ["shiron", "skone", "ellifarn", "udul"].includes(faction) ? `art-${faction}_horn` : `art-${card.key}`;
  }
  function renderLandingBacks() {
    const factions = Object.entries(catalog.factions).filter(([, info]) => info.playable);
    $("faction-backs").replaceChildren(...factions.map(([key]) => {
      const back = node("div", "hero-card deck-pile");
      back.dataset.faction = key;
      back.append(factionMark(key, "pile-crest"));
      return back;
    }));
  }
  function factionMark(faction, className = "") {
    const mark = node("span", className);
    if (faction === "skone") {
      mark.classList.add("valknut-mark");
      mark.setAttribute("role", "img"); mark.setAttribute("aria-label", t("Валькнут"));
    } else if (faction === "udul") {
      mark.classList.add("udul-mark");
      mark.setAttribute("role", "img"); mark.setAttribute("aria-label", t("Эмблема Удул Сурэг"));
    }
    else mark.textContent = catalog.factions[faction]?.emblem || "⚜";
    return mark;
  }
  function cardName(card, faction = renderingFaction()) {
    return card.key === "horn" && ["skone", "ellifarn", "udul"].includes(faction) ? t("Командный рог") : t(card.name);
  }
  function factionInfo(key = leader) {
    return catalog.factions[catalog.leaders[key]?.faction || "burgundy"];
  }
  function factionKey(key = leader) { return catalog.leaders[key]?.faction || "burgundy"; }
  function renderingFaction() {
    return state?.game && document.body.classList.contains("in-match")
      ? factionKey(state.game.players[state.me].leader) : factionKey();
  }
  function leaderPortrait(key = "sun") {
    // Варианты одного лидера имеют разные иллюстрации без искажения пропорций.
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "leader-art");
    svg.setAttribute("viewBox", "0 0 300 400");
    svg.setAttribute("preserveAspectRatio", "xMidYMid slice");
    svg.setAttribute("aria-hidden", "true");
    const image = document.createElementNS(svg.namespaceURI, "image");
    const portraitAlign = key.startsWith("ellifarn_") ? "xMidYMin slice" : "xMidYMid slice";
    for (const [attribute, value] of Object.entries({href: `/static/${catalog?.leaders[key]?.portrait || `images/burgundy/leader_${key}.webp`}`, x: "0", y: "0", width: "300", height: "400", preserveAspectRatio: portraitAlign})) image.setAttribute(attribute, value);
    svg.append(image); return svg;
  }

  function node(tag, className = "", text = null) {
    const result = document.createElement(tag);
    if (className) result.className = className;
    if (text !== null) result.textContent = text;
    return result;
  }
  function powerValue(value) {
    const number = node("span", "power-value", String(value));
    number.style.setProperty("--power-digits", String(number.textContent.length));
    return number;
  }
  function button(text, handler, className = "") {
    const result = node("button", className, text);
    result.type = "button";
    result.addEventListener("click", handler);
    return result;
  }
  function readStorage(key) { try { return localStorage.getItem(key); } catch { return null; } }
  function writeStorage(key, value) { try { localStorage.setItem(key, value); } catch {} }
  function locally(action) {
    try { action(); }
    catch (error) { if (!storageWarningShown) { toast(error.message); storageWarningShown = true; } }
  }
  function currentDeck() { return {faction: factionKey(), leader, cards: [...deck]}; }
  function deckChanged() {
    dirtyDeck = true;
    if (!state?.tutorial_deck) locally(() => profile.saveDraft(currentDeck()));
    renderLobby();
  }
  function loadSavedDeck(item) {
    leader = item.leader; deck = [...item.cards]; activeSavedDeck = item.id || null;
    deckChanged();
  }
  function ratingText(match) {
    const rating = profile.ratingOf(match);
    if (rating) return t("Рейтинг: {0} · {1} → {2}", rating.delta > 0 ? `+${rating.delta}` : rating.delta < 0 ? `−${Math.abs(rating.delta)}` : "0", rating.before, rating.after);
    return match.ranked === false ? t("Рейтинг: 0 · Нерейтинговый матч") : t("Рейтинг: изменение недоступно");
  }
  function renderLobbyRating() {
    const user = window.FrontiersAccounts.user;
    $("lobby-rating").hidden = !user || !!state?.tutorial_deck;
    $("lobby-rating").textContent = user ? t("Рейтинг: {0}", user.rating) : "";
  }
  function renderDashboard() {
    const user = window.FrontiersAccounts.user;
    $("landing").classList.toggle("account-home", !!user);
    $("player-dashboard").hidden = !user;
    const leaderboard = $("leaderboard-button");
    const actions = user ? $("dashboard-actions") : document.querySelector(".entry-actions");
    if (leaderboard.parentElement !== actions) {
      leaderboard.classList.toggle("text-button", !user);
      actions.append(leaderboard);
    }
    if (!user) return;
    $("dashboard-player-name").textContent = user.username;
    $("dashboard-player-name").setAttribute("aria-label", t("Профиль игрока {0}", user.username));
    $("dashboard-rating").textContent = t("Рейтинг: {0}", user.rating);
    $("dashboard-games").textContent = t("Рейтинговые матчи: {0}", user.games);
  }

  const friendsPath = "/api/account/friends";
  let socialVersion = 0, socialPending = false, friendsView = null;
  function showSocial(data) {
    const notice = $("social-notice");
    const messages = [];
    if (data.invites.length) messages.push(t("Вас вызывают на дуэль: {0}", data.invites.map(invite => invite.name).join(", ")));
    if (data.incoming.length) messages.push(t("Заявки в друзья: {0}", data.incoming.length));
    notice.textContent = messages.join(" · ");
    notice.hidden = !messages.length;
    friendsView?.(data);
  }

  async function refreshSocial(force = false) {
    if (!window.FrontiersAccounts.user || document.hidden || !navigator.onLine || (!force && socialPending)) return;
    const version = ++socialVersion;
    socialPending = true;
    try {
      const data = await api(friendsPath, undefined, AbortSignal.timeout(6000));
      if (version === socialVersion) showSocial(data);
    } catch (error) {
      if (version === socialVersion) friendsView?.(null, i18n.errorText(error.message));
    } finally {
      if (version === socialVersion) socialPending = false;
    }
  }
  setInterval(() => refreshSocial(), 10000);
  document.addEventListener("visibilitychange", () => refreshSocial());
  window.addEventListener("online", () => refreshSocial());
  window.addEventListener("offline", () => {
    $("social-notice").hidden = true;
    friendsView?.(null, t("Для списка друзей нужен интернет."));
  });
  $("info-dialog").addEventListener("close", () => { friendsView = null; });

  async function changeSocial(url, name) {
    const version = ++socialVersion;
    socialPending = true;
    try {
      const result = await api(url, {username: name}, AbortSignal.timeout(6000));
      if (version === socialVersion) showSocial(result);
    } finally {
      if (version === socialVersion) socialPending = false;
    }
  }

  function showFriends() {
    const content = node("section", "profile-dialog social-dialog");
    const status = node("p", "muted", navigator.onLine ? t("Загрузка…") : t("Для списка друзей нужен интернет."));
    status.setAttribute("role", "status");
    const form = node("form", "save-deck-form");
    const username = node("input");
    username.id = "friend-username";
    username.autocomplete = "off";
    username.required = true;
    username.minLength = 3;
    username.maxLength = 24;
    username.pattern = "[A-Za-z0-9_]+";
    const label = node("label", "", t("Имя аккаунта друга"));
    label.htmlFor = username.id;
    const add = node("button", "primary", t("Отправить заявку"));
    add.type = "submit";
    form.append(label, username, add);
    const groups = node("div", "social-groups");
    content.append(node("h2", "", t("Друзья")), form, status, groups);
    showInfo(content);

    let saving = false, previous = "";
    async function change(url, name) {
      if (saving) return;
      saving = true;
      add.disabled = true;
      status.textContent = "";
      try {
        await changeSocial(url, name);
        if (url === friendsPath) username.value = "";
      } catch (error) {
        status.textContent = i18n.errorText(error.message);
      } finally {
        saving = false;
        add.disabled = false;
      }
    }
    function play(name, code) {
      if (busy || matchSearch || state) {
        status.textContent = t("Сначала завершите поиск соперника.");
        return;
      }
      $("info-dialog").close();
      if (!$("player-name").value.trim()) $("player-name").value = window.FrontiersAccounts.user.username;
      if (code) $("room-code").value = code;
      enterRoom(!!code, false, code ? null : name);
    }
    friendsView = (data, error) => {
      if (!data) { previous = ""; groups.replaceChildren(); status.textContent = error; return; }
      const signature = JSON.stringify(data);
      if (previous === signature) return;
      previous = signature;
      groups.replaceChildren();
      status.textContent = "";
      function group(title, kind, entries, actions) {
        if (!entries.length) return;
        const list = node("ul", "dashboard-list " + kind);
        for (const entry of entries) {
          const row = node("li");
          const name = entry.name || entry;
          const detail = kind === "friends" ? button("", () => showPlayerProfile(name), "friend-link") : node("div");
          detail.append(node("strong", "", name));
          if (kind === "friends") {
            detail.setAttribute("aria-label", t("Профиль игрока {0}", name));
            detail.append(node("small", entry.online ? "online" : "muted", entry.online ? t("В сети") : t("Не в сети")));
          }
          const controls = node("div", "social-actions");
          controls.append(...actions(entry));
          row.append(detail, controls);
          list.append(row);
        }
        groups.append(node("h3", "", t(title)), list);
      }
      const remove = (name, label) => button(t(label), () => change(friendsPath + "/remove", name));
      group("Приглашения на дуэль", "invites", data.invites, invite => [
        button(t("Принять дуэль"), () => play(invite.name, invite.code), "primary"),
        button(t("Отклонить"), () => change("/api/account/duels/" + encodeURIComponent(invite.code) + "/decline", invite.name)),
      ]);
      group("Входящие заявки", "incoming", data.incoming, name => [
        button(t("Принять"), () => change(friendsPath + "/accept", name), "primary"), remove(name, "Отклонить"),
      ]);
      group("Мои друзья", "friends", data.friends, friend => {
        const invite = button(t("Вызвать на дуэль"), () => play(friend.name), "primary");
        invite.disabled = !friend.online;
        const del = remove(friend.name, "Удалить");
        del.setAttribute("aria-label", t("Удалить из друзей: {0}", friend.name));
        return [invite, del];
      });
      group("Отправленные заявки", "outgoing", data.outgoing, name => [remove(name, "Отозвать")]);
      group("Сохранённые контакты", "saved", data.saved, name => [
        button(t("Отправить заявку"), () => change(friendsPath, name)), remove(name, "Удалить"),
      ]);
      if (!groups.children.length) groups.append(node("p", "muted", t("В списке пока нет друзей.")));
    };
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (form.reportValidity()) change(friendsPath, username.value.trim());
    });
    refreshSocial(true);
  }

  const percentFormat = () => new Intl.NumberFormat(document.documentElement.lang, {maximumFractionDigits: 2});

  function achievementList(achievements, earnedOnly = false) {
    const list = node("ul", "dashboard-list");
    const format = percentFormat();
    for (const {metric, faction, progress, goal, percent} of achievements) {
      let title;
      if (metric === "faction") title = t("Сыграть {0} матчей за фракцию «{1}»", goal, catalog.factions[faction].name);
      else if (metric === "strength") title = t("Набрать {0} силы за раунд", goal);
      else if (metric === "games") title = t(goal === 1 ? "Сыграть первый рейтинговый матч" : "Сыграть 10 рейтинговых матчей");
      else title = t(goal === 1 ? "Одержать первую рейтинговую победу" : "Одержать 5 рейтинговых побед");
      const row = node("li");
      if (faction) {
        row.dataset.faction = faction;
        const emblem = factionMark(faction, "achievement-emblem");
        emblem.setAttribute("aria-hidden", "true");
        row.append(emblem);
      }
      const details = node("div");
      details.append(node("strong", "", title), node("small", "muted", t("Получили {0}% игроков", format.format(percent))));
      const achieved = earnedOnly || progress >= goal;
      row.append(details, node("span", achieved ? "achievement-earned" : "muted",
        achieved ? t("Получено") : String(progress) + " / " + goal));
      list.append(row);
    }
    return list;
  }

  function profileActions(name) {
    const actions = node("div", "profile-actions");
    actions.setAttribute("role", "status");
    const account = window.FrontiersAccounts;
    if (!account.user) {
      actions.append(button(t("Войти, чтобы добавить в друзья"), account.show, "primary"));
    } else if (account.user.username === name) {
      actions.textContent = t("Это ваш профиль");
    } else {
      const message = node("span", "muted", t("Загрузка…"));
      let incoming;
      const send = button("", async () => {
        send.disabled = true;
        message.textContent = "";
        try {
          await changeSocial(incoming ? friendsPath + "/accept" : friendsPath, name);
        } catch (error) {
          message.textContent = i18n.errorText(error.message);
        } finally {
          send.disabled = false;
        }
      }, "primary");
      send.hidden = true;
      actions.append(send, message);
      friendsView = (data, error) => {
        const friend = data?.friends.some(entry => entry.name === name);
        const pending = data?.outgoing.includes(name);
        send.hidden = !data || friend || pending;
        if (send.hidden) {
          message.textContent = error || t(friend ? "Уже в друзьях" : "Заявка отправлена");
          return;
        }
        incoming = data.incoming.includes(name);
        send.textContent = t(incoming ? "Принять заявку" : "Отправить заявку");
        message.textContent = "";
      };
      refreshSocial(true);
    }
    return actions;
  }

  async function showPlayerProfile(name, source = "friends") {
    friendsView = null;
    const fromLeaderboard = source === "leaderboard";
    const own = source === "dashboard";
    const content = node("section", "profile-dialog achievements-dialog friend-profile");
    const back = own ? button(t("‹ В кабинет"), () => $("info-dialog").close(), "text-button") : fromLeaderboard
      ? button(t("‹ К таблице лидеров"), showLeaderboard, "text-button")
      : button(t("‹ К списку друзей"), showFriends, "text-button");
    const status = node("p", "muted", t("Загрузка…"));
    status.setAttribute("role", "status");
    content.append(back, node("h2", "", name), status);
    showInfo(content);
    back.focus();
    $("info-dialog").scrollTop = 0;
    try {
      const path = fromLeaderboard ? "/api/leaderboard" : friendsPath;
      const url = own ? "/api/account/profile" : path + "/" + encodeURIComponent(name) + "/profile";
      const data = await api(url, undefined, AbortSignal.timeout(6000));
      if (!content.isConnected || !$("info-dialog").open) return;
      content.querySelector("h2").textContent = data.username;
      const stats = node("dl", "friend-stats");
      const rate = data.win_rate === null ? "—" : percentFormat().format(data.win_rate) + "%";
      for (const [label, value] of [["Рейтинг", data.rating], ["Матчи", data.games], ["Победы", rate]]) {
        const cell = node("div");
        cell.append(node("dt", "", t(label)), node("dd", "", value));
        stats.append(cell);
      }
      status.replaceWith(stats);
      if (fromLeaderboard) content.append(profileActions(data.username));
      content.append(node("h3", "", t("Полученные достижения")));
      content.append(data.achievements.length ? achievementList(data.achievements, true)
        : node("p", "muted", t("Пока нет полученных достижений.")));
    } catch (error) {
      status.textContent = error.status ? i18n.errorText(error.message) : t("Не удалось загрузить профиль. Проверьте соединение.");
    }
  }

  async function showAchievements() {
    const content = node("section", "profile-dialog achievements-dialog");
    const status = node("p", "muted", t("Загрузка…"));
    status.setAttribute("role", "status");
    content.append(node("h2", "", t("Достижения")), status);
    showInfo(content);
    try {
      const {achievements} = await api("/api/account/achievements", undefined, AbortSignal.timeout(6000));
      const earned = achievements.filter(item => item.progress >= item.goal).length;
      status.textContent = t("Получено: {0} из {1}", earned, achievements.length);
      content.append(node("p", "muted small", t("Сила и игры за фракции учитываются в завершённых сетевых матчах. Проценты указаны от всех зарегистрированных игроков.")));
      content.append(achievementList(achievements));
    } catch (error) {
      status.textContent = navigator.onLine ? i18n.errorText(error.message) : t("Для просмотра достижений нужен интернет.");
    }
  }

  function showLeaderboard() {
    friendsView = null;
    const content = node("section", "profile-dialog leaderboard");
    const title = node("h2", "", t("Таблица лидеров"));
    title.id = "leaderboard-title";
    const status = node("p", "muted");
    status.setAttribute("role", "status");
    const retry = button(t("Повторить"), loadPlayers);
    content.append(title, status, retry);
    showInfo(content);
    $("info-dialog").scrollTop = 0;
    loadPlayers();

    async function loadPlayers() {
      retry.hidden = true;
      status.textContent = t("Загрузка…");
      if (!navigator.onLine) {
        status.textContent = t("Для таблицы лидеров нужен интернет.");
        retry.hidden = false;
        return;
      }

      try {
        const {players} = await api("/api/leaderboard", undefined, AbortSignal.timeout(6000));
        if (!players.length) {
          status.textContent = t("Таблица заполнится после первых рейтинговых матчей.");
          return;
        }
        const table = node("table", "leaderboard-table");
        table.setAttribute("aria-labelledby", title.id);
        const headers = table.createTHead().insertRow();
        for (const label of ["Место", "Игрок", "Рейтинг"]) {
          const header = node("th", "", t(label));
          header.scope = "col";
          headers.append(header);
        }
        const rows = table.createTBody();
        for (const [index, player] of players.entries()) {
          const row = rows.insertRow();
          const open = () => showPlayerProfile(player.name, "leaderboard");
          const link = button(player.name, open, "leaderboard-player");
          row.addEventListener("click", event => { if (!link.contains(event.target)) open(); });
          link.setAttribute("aria-label", t("Профиль игрока {0}", player.name));
          const name = node("td");
          name.append(link);
          row.append(node("td", "", index + 1), name, node("td", "", player.rating));
        }
        status.hidden = true;
        content.append(table);
      } catch {
        status.textContent = t("Не удалось загрузить таблицу лидеров.");
        retry.hidden = false;
      }
    }
  }
  function showMatchHistory() {
    const content = node("section", "profile-dialog match-history");
    const accounts = window.FrontiersAccounts;
    content.append(node("h2", "", t("История матчей")), node("p", "muted", t(accounts.user
      ? "Последние 100 матчей аккаунта. История обновляется на всех устройствах после входа."
      : "Последние 100 матчей на этом устройстве. Войдите в аккаунт для синхронизации.")));
    const pending = node("p", "muted small"), list = node("div", "match-history-list");
    content.append(pending, list);
    function renderHistory() {
      const count = accounts.pendingHistory();
      pending.hidden = !count;
      pending.textContent = t("Ожидают синхронизации: {0}.", count);
      renderHistoryItems(list);
    }
    renderHistory();
    showInfo(content);
    const subscription = new AbortController();
    $("info-dialog").addEventListener("close", () => subscription.abort(), {once: true});
    window.addEventListener("frontiers:history-updated", () => {
      if (content.isConnected && $("info-dialog").open) renderHistory(); else subscription.abort();
    }, {signal: subscription.signal});
    accounts.refreshHistory().catch(() => {});
  }
  function renderHistoryItems(list) {
    list.replaceChildren();
    const items = profile.history();
    if (!items.length) list.append(node("p", "", t("Завершённых матчей пока нет.")));
    for (const match of items) {
      const item = node("article", `history-item ${match.outcome}`);
      item.append(node("h3", "", {victory: t("Победа"), defeat: t("Поражение"), draw: t("Ничья")}[match.outcome]),
        node("p", "muted small", new Date(match.finishedAt).toLocaleString(i18n.language)),
        node("p", "", match.players.map(player => `${player.name} · ${catalog.factions[player.faction].name}`).join(t(" против "))));
      const scores = node("div", "history-scores");
      for (const round of match.rounds) scores.append(node("span", "", t("Раунд {0}: {1} : {2}", round.round, round.scores[0], round.scores[1])));
      if (!match.rounds.length) scores.append(node("span", "", t("Матч завершился до окончания первого раунда.")));
      const rating = profile.ratingOf(match);
      const ratingLabel = node("p", `history-rating ${rating?.delta > 0 ? "rating-gain" : rating?.delta < 0 ? "rating-loss" : ""}`, ratingText(match));
      ratingLabel.dataset.matchId = match.id;
      item.append(scores, ratingLabel); list.append(item);
    }
  }
  function showSavedDecks() {
    const content = node("section", "profile-dialog saved-decks");
    const locked = !!state?.seats[state.me].ready || busy;
    content.append(node("h2", "", t("Мои колоды")), node("p", "muted", window.FrontiersAccounts.user ? (document.documentElement.lang === "en" ? "Decks are saved to your account. Up to 50 decks, including drafts." : "Колоды сохраняются в аккаунте. До 50 колод, включая незаконченные.") : t("Состав и лидер сохраняются в этом браузере. Можно хранить до 50 именованных колод, включая незаконченные. Для матча нужно минимум 22 отряда.")));
    const form = node("form", "save-deck-form"), label = node("label", "", t("Название новой колоды"));
    const name = node("input"); name.id = "saved-deck-name"; name.maxLength = 40; name.required = true;
    label.htmlFor = name.id;
    const save = node("button", "primary", t("Сохранить новую")); save.type = "submit"; save.disabled = locked;
    form.append(label, name, save);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (locked || save.disabled || !name.value.trim()) return;
      save.disabled = true;
      try {
        const saved = await profile.saveDeck(name.value, currentDeck()); activeSavedDeck = saved.id;
        renderLobby(); showSavedDecks(); toast(t("Колода сохранена."));
      } catch (error) { toast(error.message); } finally { save.disabled = false; }
    });
    content.append(form);
    if (window.FrontiersAccounts.user) content.append(node("p", "deck-sync-status muted small", window.FrontiersAccounts.syncLabel()));
    const items = profile.decks().filter(saved => saved.faction === factionKey());
    if (!items.length) content.append(node("p", "muted", t("Для выбранной фракции сохранённых колод пока нет.")));
    for (const saved of items) {
      const item = node("article", "saved-deck-item"); item.dataset.savedId = saved.id;
      item.append(node("h3", "", saved.name), node("p", "muted small", t("{0} · {1} карт · {2}", catalog.factions[saved.faction].name, saved.cards.length, catalog.leaders[saved.leader].name)));
      const actions = node("div", "profile-actions");
      const load = button(t("Загрузить"), () => { loadSavedDeck(saved); $("info-dialog").close(); });
      load.disabled = locked; load.dataset.action = "load";
      const update = button(t("Обновить состав"), async () => {
        if (!confirm(t("Заменить состав и лидера колоды «{0}» текущим выбором?", saved.name))) return;
        try { await profile.saveDeck(saved.name, currentDeck(), saved.id); activeSavedDeck = saved.id; renderLobby(); showSavedDecks(); toast(t("Колода обновлена.")); }
        catch (error) { toast(error.message); }
      });
      update.disabled = locked || saved.faction !== factionKey(); update.dataset.action = "update";
      const remove = button(t("Удалить"), async () => {
        if (!confirm(t("Удалить колоду «{0}»?", saved.name))) return;
        try {
          await profile.deleteDeck(saved.id); if (activeSavedDeck === saved.id) activeSavedDeck = null;
          renderLobby(); showSavedDecks();
        } catch (error) { toast(error.message); }
      }); remove.dataset.action = "delete";
      actions.append(load, update, remove);
      if (window.FrontiersAccounts.user) {
        const share = button(document.documentElement.lang === "en" ? "Share" : "Поделиться", async () => {
          try { await window.FrontiersAccounts.share(saved); } catch (error) { toast(error.message); }
        }); share.dataset.action = "share"; actions.append(share);
      }
      item.append(actions); content.append(item);
    }
    showInfo(content);
  }
  function toast(message) {
    $("toast").textContent = i18n.errorText(message);
    $("toast").hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $("toast").hidden = true; }, 6000);
  }
  function syncFullscreen() {
    window.FrontiersNavigation.syncFullscreen();
  }
  async function api(path, body, signal, checked = false) {
    const response = await fetch((window.FrontiersCoordinatorOrigin || "") + path, {
      method: body === undefined ? "GET" : "POST", credentials: window.FrontiersCoordinatorOrigin ? "include" : "same-origin",
      headers: {...(body === undefined ? {} : {"Content-Type": "application/json"}),
        ...(window.FrontiersTelegram ? {"X-Frontiers-Client": "telegram"} : {})},
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    const data = await response.json().catch(() => ({detail: t(response.status === 413
      ? "Запрос слишком большой." : response.status === 408 ? "Время чтения запроса истекло." : "Проверьте введённые данные.")}));
    if (!response.ok) {
      if (!checked && data.detail?.code === "challenge_required") {
        await window.FrontiersSecurity.verify(data.detail);
        return api(path, body, AbortSignal.timeout(10000), true);
      }
      const error = new Error(typeof data.detail === "string" ? data.detail : t("Проверьте введённые данные."));
      error.status = response.status;
      error.retryAfter = Number(response.headers.get("Retry-After")) || 0;
      if (error.status === 429) error.message = t("Слишком много запросов. Повторите через {0} сек.", error.retryAfter || 5);
      throw error;
    }
    return data;
  }
  function status(text, mode = "") {
    connectionText = text;
    connectionMode = mode;
    $("connection").textContent = t(text);
    $("connection").className = `connection ${mode}`;
  }

  function cancelOpponentPlayback() {
    opponentPresentation = null; opponentStates.length = 0; opponentPlayer.clear();
  }
  function drainOpponentStates() {
    if (opponentPresentation || !opponentStates.length) return;
    receive(opponentStates.shift());
    if (!opponentPresentation) drainOpponentStates();
  }
  async function presentOpponentPlay(next, leaderSide = null) {
    const played = next.game.played;
    const leaderKey = leaderSide === null ? null : next.game.players[leaderSide].leader;
    const presentation = {code: next.code, version: next.game.version};
    opponentPresentation = presentation;
    lastPresentedPlay = `${next.code}:${next.game.version}`;
    if ($("info-dialog").open) $("info-dialog").close();
    closeLeaderPreview();
    if (currentNotice?.type === "turn") {
      noticeAnimation?.cancel(); noticeAnimation = null; currentNotice = null;
      $("match-announcement").hidden = true;
    }
    render();
    let committed = false;
    const commit = () => {
      if (!committed) {
        committed = true;
        if (!leaderKey && played.card.key !== "scorch") presentation.arrivingCard = played.card.id;
        receive(next, true);
      }
    };
    let card;
    if (leaderKey) {
      card = node("div", "card opponent-leader-card");
      card.dataset.leader = leaderKey;
      const caption = node("div", "leader-preview-caption");
      caption.append(node("strong", "", factionInfo(leaderKey).leader), node("span", "", catalog.leaders[leaderKey].name));
      card.append(leaderPortrait(leaderKey), caption);
    } else {
      card = cardNode(played.card, {faction: factionKey(next.game.players[played.actor].leader), onClick: () => {}});
    }
    try {
      await opponentPlayer.play(card, {
        scorch: !leaderKey && played.card.key === "scorch", leader: !!leaderKey, commit,
        prepare: leaderKey ? null : () => renderCardArtwork(card.querySelector(".card-art"), true),
        redraw: leaderKey ? null : () => redrawAnimatedArtwork(card.querySelector(".card-art")),
        onBurn: duration => audio.burn(next.game.match_id, next.game.version, duration, "preview"),
        destination: () => leaderKey ? $("enemy-leader") : document.querySelector(`#arena .scorch-burn[data-burn-id="${CSS.escape(played.card.id)}"]`)
          || document.querySelector(`#arena [data-card-id="${CSS.escape(played.card.id)}"]`)
          || (played.row ? document.querySelector(`.combat-row[data-side="${played.side === next.me ? "own" : "enemy"}"][data-row="${played.row}"] ${played.card.key === "horn" ? ".row-special" : ".row-cards"}`) : null)
          || (played.card.kind === "weather" && next.game.weather.length ? $("weather-strip") : $("enemy-discard")),
      });
      if (opponentPresentation === presentation) commit();
    } catch {
      if (opponentPresentation === presentation) commit();
    } finally {
      if (opponentPresentation === presentation) {
        opponentPresentation = null;
        render(); playAnnouncement(); drainOpponentStates();
      }
    }
  }
  let duelTimer = null;
  let waitingWarningTimer = null, warnedWaitingRoom = null;
  function scheduleWaitingWarning(next) {
    clearTimeout(duelTimer);
    if (next.duel === "waiting") {
      duelTimer = setTimeout(() => {
        if (state?.code === next.code && state.duel === "waiting") {
          state.duel = "expired";
          renderLobby();
        }
      }, next.duel_seconds * 1000);
    }
    clearTimeout(waitingWarningTimer);
    if (typeof next.waiting_seconds !== "number" || warnedWaitingRoom === next.code) return;
    const code = next.code;
    waitingWarningTimer = setTimeout(() => {
      if (state?.code !== code || (state.game && state.game.phase !== "finished")) return;
      warnedWaitingRoom = code;
      toast(t("Через минуту время ожидания комнаты истечёт. Начните матч или создайте новую комнату. Колода сохранена."));
    }, Math.max(0, next.waiting_seconds - 60) * 1000);
  }
  function receive(next, skipPresentation = false) {
    const showingGame = !window.FrontiersNavigation.articleActive;
    if (!showingGame) skipPresentation = true;
    const freshRoom = !state || state.code !== next.code;
    if (!freshRoom && next.revision < state.revision) return;
    if (opponentPresentation && !skipPresentation) {
      if (freshRoom || next.game?.phase === "mulligan" || !next.game) cancelOpponentPlayback();
      else {
        const last = opponentStates.at(-1);
        if (last && next.revision <= last.revision) return;
        if (last && last.game?.version === next.game?.version) opponentStates[opponentStates.length - 1] = next;
        else opponentStates.push(next);
        return;
      }
    }
    const played = next.game?.played;
    const enemy = 1 - next.me;
    const leaderUsed = !freshRoom && state.game && next.game
      && (next.game.leader_played === enemy || (!state.game.players[enemy].leader_used && next.game.players[enemy].leader_used));
    if (!skipPresentation && !freshRoom && state.game?.phase === "playing" && next.game?.match_id === state.game.match_id
        && ((played?.actor !== next.me && played?.card) || leaderUsed)
        && next.game.version === state.game.version + 1 && lastPresentedPlay !== `${next.code}:${next.game.version}`
        && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      presentOpponentPlay(next, leaderUsed ? enemy : null); return;
    }
    const previous = state;
    const oldPhase = state?.game?.phase;
    if (freshRoom || (!dirtyDeck && !next.game)) {
      deck = [...next.my_deck];
      leader = next.my_leader;
    }
    if (freshRoom) {
      editingDeck = false;
      activeSavedDeck = null;
      if (!next.tutorial_deck && !next.seats[next.me].ready && (!next.game || next.game.phase === "finished")) {
        const draft = profile.draft();
        if (draft) { leader = draft.leader; deck = [...draft.cards]; dirtyDeck = true; }
      }
    }
    if (next.seats[next.me].ready) {
      deck = [...next.my_deck]; leader = next.my_leader; dirtyDeck = false;
    }
    if (next.game && next.game.phase !== "finished") dirtyDeck = false;
    if (freshRoom || (oldPhase === "finished" && next.game?.phase === "mulligan")) {
      lastPresentedPlay = "";
      selected = null; swaps.clear(); pendingVersion = null;
      mulliganIndex = 0; resultDismissed = false; resultSignature = "";
      resultMinimized = false; resultReadyAt = 0; clearResultTimer();
      clearScorchAnimations();
      clearAnnouncements();
      if ($("result-dialog").open) $("result-dialog").close();
    }
    if (pendingVersion !== null && next.game?.version > pendingVersion) pendingVersion = null;
    if (!freshRoom && showingGame) collectScorchedCards(previous, next);
    state = next;
    scheduleWaitingWarning(next);
    if (showingGame) {
      audio.observe(freshRoom ? null : previous, next);
      weatherEffects.observe(freshRoom ? null : previous, next);
    }
    if (!next.tutorial) locally(() => profile.record(next, !!localWorker));
    document.body.dataset.revision = String(next.revision);
    document.body.dataset.gameVersion = String(next.game?.version ?? -1);
    if (state.game && !state.game.players[state.me].hand.some((card) => card.id === selected)) selected = null;
    if (state.game?.players[state.me].mulligan_done) swaps.clear();
    if (!localWorker && !state.tutorial_deck) {
      writeStorage("frontiers.room", state.code);
      if (showingGame) history.replaceState(null, "", `${gameHomePath()}?room=${encodeURIComponent(state.code)}`);
    }
    if (showingGame) announceChanges(freshRoom ? null : previous, next);
    render();
    const mine = next.game?.players[next.me];
    if (showingGame && !freshRoom && mine?.leader === "shiron_spy" && mine.leader_used && !mine.leader_blocked &&
        previous?.game && !previous.game.players[next.me].leader_used) showIntel(mine.revealed || []);
  }

  function disconnect() {
    audio.stop();
    cancelOpponentPlayback();
    clearTimeout(retryTimer); clearInterval(heartbeat);
    const previous = socket; socket = null;
    if (previous) previous.close();
    if (localWorker) localWorker.terminate();
    localWorker = null;
    if (localReply) localReply.reject(new Error(t("Локальная игра закрыта.")));
    localReply = null;
    connected = false;
  }

  function localRequest(request) {
    if (!localWorker) return Promise.reject(new Error(t("Локальная игра закрыта.")));
    return new Promise((resolve, reject) => {
      const id = ++localRequestId;
      localReply = {id, resolve, reject};
      localWorker.postMessage({id, request});
    });
  }

  function openLocalWorker() {
    const worker = new Worker("/static/local-bot-worker.js");
    localWorker = worker;
    worker.onmessage = ({data}) => {
      if (localWorker !== worker) return;
      if (data.type === "loading") {
        tutorial?.loadingStage(data.stage);
        if (botLaunch && BOT_LOADING_STAGES[data.stage]) $("bot-loading-stage").textContent = t(BOT_LOADING_STAGES[data.stage]);
        return;
      }
      if (localReply && localReply.id === data.id) {
        const reply = localReply;
        localReply = null;
        if (data.error) reply.reject(new Error(data.error));
        else reply.resolve(data.state ?? data.lessons);
      } else if (data.state) receive(data.state);
      else if (data.error) toast(data.error);
    };
    worker.onerror = () => {
      if (localWorker !== worker) return;
      const error = new Error(t("Не удалось запустить локальный движок."));
      if (localReply) localReply.reject(error);
      localReply = null;
      connected = false;
      pendingVersion = null;
      status("Локальный движок недоступен", "offline");
      toast(error.message);
      render();
    };
  }
  function connect(code) {
    disconnect();
    status("Соединяемся с комнатой…");
    const target = new URL(window.FrontiersCoordinatorOrigin || location.origin);
    const current = new WebSocket(`${target.protocol === "https:" ? "wss" : "ws"}://${target.host}/ws/rooms/${code}`);
    socket = current;
    current.onopen = () => {
      if (socket !== current) return;
      connected = true; reconnectDelay = 700;
      status("● Соединение установлено", "online"); render();
      heartbeat = setInterval(() => {
        if (current.readyState === WebSocket.OPEN) current.send(JSON.stringify({type: "ping"}));
      }, 25000);
    };
    current.onmessage = (event) => {
      if (socket !== current) return;
      try {
        const message = JSON.parse(event.data);
        if (message.type === "state") receive(message.state);
        if (message.type === "error") {
          pendingVersion = null;
          if (message.state) receive(message.state); else render();
          toast(message.message);
        }
      } catch { toast(t("Не удалось прочитать обновление комнаты.")); }
    };
    current.onclose = (event) => {
      if (socket !== current) return;
      connected = false; pendingVersion = null; clearInterval(heartbeat);
      status("● Соединение потеряно", "offline"); render();
      if (event.code === 1008) {
        if (event.reason === "Waiting room expired") {
          toast(t("Время ожидания комнаты истекло. Создайте новую комнату."));
          return;
        }
        toast(t("Комната или сессия недоступна. Вернитесь на главную и войдите по приглашению."));
        return;
      }
      retryTimer = setTimeout(() => { if (state?.code === code) connect(code); }, reconnectDelay);
      reconnectDelay = Math.min(reconnectDelay * 1.7, 10000);
    };
    current.onerror = () => status("● Восстанавливаем соединение…", "offline");
  }

  function send(action) {
    if (!connected || (!localWorker && socket?.readyState !== WebSocket.OPEN)) return toast(t("Дождитесь восстановления соединения."));
    if (pendingVersion !== null || !state?.game || opponentPresentation) return;
    pendingVersion = state.game.version;
    if (localWorker) {
      const worker = localWorker;
      localRequest({type: "action", action, version: pendingVersion}).then(next => {
        if (localWorker === worker) receive(next);
      }).catch(error => {
        if (localWorker !== worker) return;
        pendingVersion = null;
        toast(error.message);
        render();
      });
    } else if (state.backend === "serverless" && window.FrontiersTelegram) {
      const room = state.code, command = {...action, version: pendingVersion};
      window.FrontiersTelegram.call("play", {code:room, action:command}).then(next => {
        if (state?.code === room) receive(next);
      }).catch(async error => {
        if (state?.code !== room) return;
        try {
          // A lost cloud reply may already have committed. Refresh before retrying.
          const next = await api("/api/rooms/" + encodeURIComponent(room));
          if (next.game?.version === command.version) {
            receive(await api("/api/rooms/" + encodeURIComponent(room) + "/actions",command));
          } else receive(next);
        } catch (fallback) {
          pendingVersion = null; toast(fallback.message || error.message); render();
        }
      });
    } else socket.send(JSON.stringify({...action, version: pendingVersion}));
    selected = null;
    render();
  }
  function usableMoves() {
    return connected && pendingVersion === null && !opponentPresentation ? state?.game?.moves || [] : [];
  }
  function selectedMoves() {
    return usableMoves().filter((move) => move.type === "play" && move.card_id === selected);
  }

  function abilityName(ability, faction) {
    if (ability === "medic" && faction === "udul") return t("Возрождение");
    if (ability === "horn" && ["skone", "ellifarn", "udul"].includes(faction)) return t("Командный рог");
    return catalog.ability_names[ability] || ability;
  }
  function description(card, faction = renderingFaction()) {
    const parts = [];
    if (card.hero) parts.push(t("Герой: иммунитет к погоде, усилению, Казни, Чучелу и возвращению Лекарем."));
    if (card.description) parts.push(t(card.description));
    for (const ability of card.abilities || []) {
      const effect = ability === "medic" && faction === "udul" ? "revival" : ability;
      if (EFFECT_TEXT[effect]) parts.push(t(EFFECT_TEXT[effect]));
    }
    if (card.rows?.length > 1) parts.push(t("Можно выбрать ближний или дальний бой при розыгрыше."));
    if (!parts.length) parts.push(t("Обычный отряд. Его сила добавляется к вашему счёту."));
    const text = parts.join(" ");
    return ["skone", "ellifarn", "udul"].includes(faction) ? text.replaceAll(t("штандартов"), t("Командных рогов")).replaceAll(t("Штандарт"), t("Командный рог")) : text;
  }
  function glyph(card, faction = renderingFaction()) {
    if (card.hero) return card.faction === "skone" ? "♛" : catalog.factions[card.faction]?.emblem || "♛";
    if (card.kind === "weather") return {frost: "❄", fog: "≋", rain: "☂", storm: "ϟ", clear: "☀"}[card.key] || "☁";
    if (card.kind === "special") return {horn: "⚑", decoy: "♟", scorch: "♨", mushroom: "♧", ting: "+2"}[card.key] || "◇";
    if (card.abilities?.includes("spy")) return "◈";
    if (card.abilities?.includes("medic")) return faction === "udul" ? "↑" : "✚";
    if (card.abilities?.includes("berserker")) return "♞";
    return ROW_GLYPHS[card.rows?.[0]] || "⚔";
  }
  function updateCardNode(result, card, options) {
    result.disabled = !!options.disabled;
    result.classList.toggle("small", !!options.small);
    result.classList.toggle("selected", !!options.selected);
    result.classList.toggle("targetable", !!options.targetable);
    result.classList.toggle("opponent-arrival", !!(options.small && card.id && opponentPresentation?.arrivingCard === card.id));
    const power = card.strength ?? card.base_strength;
    const badge = result.querySelector(".card-power");
    badge.classList.toggle("changed", power !== card.base_strength);
    const value = badge.querySelector(".power-value");
    if (value && value.textContent !== String(power)) {
      value.textContent = power;
      value.style.setProperty("--power-digits", String(String(power).length));
    }
    const spiritSeal = result.querySelector('[data-ability="ensoulment"]');
    let souls = spiritSeal?.querySelector(".ensoulment-counter");
    if (spiritSeal && card.ensoulment_souls !== undefined) {
      if (!souls) { souls = node("span", "ensoulment-counter"); spiritSeal.append(souls); }
      souls.textContent = "";
      souls.style.setProperty("--soul-empty", `${100 - Math.min(3, card.ensoulment_souls) * 100 / 3}%`);
      const label = t("Души: {0} / 3", Math.min(3, card.ensoulment_souls));
      souls.setAttribute("aria-label", label);
      spiritSeal.classList.add("has-soul-count");
      spiritSeal.dataset.tooltip = `${abilityName("ensoulment", options.faction || renderingFaction())} · ${label}`;
      spiritSeal.setAttribute("aria-label", spiritSeal.dataset.tooltip);
    } else {
      souls?.remove(); spiritSeal?.classList.remove("has-soul-count");
      if (spiritSeal) {
        spiritSeal.dataset.tooltip = abilityName("ensoulment", options.faction || renderingFaction());
        spiritSeal.setAttribute("aria-label", spiritSeal.dataset.tooltip);
      }
    }
    result.onclick = event => {
      event.stopPropagation();
      audio.play("select");
      if (options.onClick) options.onClick(); else showCard(card, options.faction);
    };
    requestAnimationFrame(() => renderCardArtwork(result.querySelector(".card-art")));
  }
  function cardNode(card, options = {}) {
    const retained = card.id && tableCardNodes?.get(card.id);
    const faction = options.faction || renderingFaction();
    const effectiveFaction = card.faction === "neutral" ? faction : card.faction || "burgundy";
    if (retained) {
      tableCardNodes.delete(card.id);
      if (retained.dataset.cardKey !== card.key || retained.dataset.faction !== effectiveFaction || retained.dataset.renderFaction !== faction ||
          retained.dataset.language !== document.documentElement.lang) {
        const fresh = createCardNode(card, options);
        for (const attribute of [...retained.attributes]) retained.removeAttribute(attribute.name);
        for (const attribute of fresh.attributes) retained.setAttribute(attribute.name, attribute.value);
        retained.replaceChildren(...fresh.childNodes);
      }
      updateCardNode(retained, card, options);
      return retained;
    }
    const result = createCardNode(card, options);
    updateCardNode(result, card, options);
    return result;
  }
  function createCardNode(card, options) {
    const result = node("button", `card ${card.kind} ${card.hero ? "hero" : ""}`);
    result.type = "button";
    result.dataset.language = document.documentElement.lang;
    if (card.id) result.dataset.cardId = card.id;
    result.disabled = !!options.disabled;
    result.dataset.cardKey = card.key;
    if (options.small && card.id && opponentPresentation?.arrivingCard === card.id) result.classList.add("opponent-arrival");
    const faction = options.faction || renderingFaction();
    result.dataset.faction = card.faction === "neutral" ? faction : card.faction || "burgundy";
    result.dataset.renderFaction = faction;
    result.dataset.tooltip = `${cardName(card, faction)}. ${description(card, faction)}`;
    result.setAttribute("aria-label", result.dataset.tooltip);
    const art = node("span", `card-art ${artClass(card, faction)}`);
    result.append(art, factionMark(result.dataset.faction, "card-ribbon"));
    const power = card.strength ?? card.base_strength;
    const top = node("div", "card-top");
    const badge = node("span", `card-power numeric-badge ${power !== card.base_strength ? "changed" : ""}`);
    if (card.kind === "unit") badge.append(powerValue(power));
    else badge.append(icon(card.key === "clear" ? "sun" : card.key === "horn" ? "banner" : card.key));
    top.append(badge,
               node("span", "", card.hero ? t("Герой") : card.kind === "unit" ? t("Отряд") : card.kind === "weather" ? t("Погода") : t("Особая")));
    const seals = node("span", "card-seals");
    for (const ability of card.abilities || []) {
      const seal = node("span", "ability-seal");
      seal.dataset.ability = ability;
      seal.dataset.tooltip = abilityName(ability, faction);
      seal.setAttribute("role", "img"); seal.setAttribute("aria-label", seal.dataset.tooltip);
      seal.append(icon(ability === "medic" && faction === "udul" ? "revival" : ABILITY_ICONS[ability] || "unknown")); seals.append(seal);
    }
    if (card.kind === "unit") {
      const rowIcon = icon(card.rows?.length > 1 ? "agile" : card.rows?.[0], "combat-seal");
      const label = (card.rows || []).map(row => t(ROW_NAMES[row])).join(" / ");
      rowIcon.setAttribute("aria-hidden", "false"); rowIcon.setAttribute("role", "img");
      rowIcon.setAttribute("aria-label", label);
      rowIcon.dataset.tooltip = card.rows.length > 1 ? t("Можно сыграть в ближнем или дальнем бою") : label;
      seals.append(rowIcon);
    }
    result.append(top, node("span", "card-name", cardName(card, faction)), seals,
      node("span", "card-abilities", (card.abilities || []).map((ability) => abilityName(ability, faction)).join(" · ")),
      node("span", "card-row", (card.rows || []).map((row) => t(ROW_NAMES[row])).join(" / ")));
    return result;
  }
  function showInfo(content, kind = "") {
    $("info-dialog").classList.toggle("intel-dialog", kind === "intel");
    $("info-content").replaceChildren(content);
    if (!$("info-dialog").open) $("info-dialog").showModal();
  }
  function sharpenCardArtwork(canvas, context) {
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
    const original = pixels.data.slice(), stride = canvas.width * 4;
    // Restore edge contrast lost during reduction, with a bounded correction.
    for (let row = 1; row < canvas.height - 1; row++) {
      for (let column = 1; column < canvas.width - 1; column++) {
        const offset = row * stride + column * 4;
        for (let channel = 0; channel < 3; channel++) {
          const index = offset + channel, center = original[index];
          const average = (original[index - 4] + original[index + 4] +
            original[index - stride] + original[index + stride]) / 4;
          const correction = Math.max(-14, Math.min(14, (center - average) * .72));
          pixels.data[index] = center + correction;
        }
      }
    }
    context.putImageData(pixels, 0, 0);
  }
  function paintCardArtwork(canvas, artwork, width, height) {
    canvas.width = Math.max(1, Math.round(width));
    canvas.height = Math.max(1, Math.round(height));
    const context = canvas.getContext("2d", {willReadFrequently: true});
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    const {image, size, position} = artwork;
    if (size === "cover") {
      const scale = Math.max(canvas.width / image.naturalWidth, canvas.height / image.naturalHeight);
      const imageWidth = image.naturalWidth * scale, imageHeight = image.naturalHeight * scale;
      const x = (canvas.width - imageWidth) * position[0];
      const y = (canvas.height - imageHeight) * position[1];
      context.drawImage(image, x, y, imageWidth, imageHeight);
    } else {
      const [columns, rows] = size.split(" ").map(value => parseFloat(value) / 100);
      const tileWidth = image.naturalWidth / columns, tileHeight = image.naturalHeight / rows;
      context.drawImage(image, (image.naturalWidth - tileWidth) * position[0],
        (image.naturalHeight - tileHeight) * position[1], tileWidth, tileHeight, 0, 0, canvas.width, canvas.height);
    }
    sharpenCardArtwork(canvas, context);
  }
  async function renderCardArtwork(art, forAnimation = false) {
    if (!art?.isConnected) return;
    const style = getComputedStyle(art), size = style.backgroundSize;
    if (size !== "cover" && size !== "400% 300%") return;
    const url = style.backgroundImage.match(/^url\(["']?(.*?)["']?\)$/)?.[1];
    if (!url) return;
    const ratio = devicePixelRatio || 1;
    const bounds = () => ({width: art.clientWidth, height: art.clientHeight});
    const initial = bounds(), current = art.querySelector("canvas.card-art-image");
    if (!forAnimation && current && current.width === Math.round(initial.width * ratio) &&
        current.height === Math.round(initial.height * ratio)) return;
    const cacheKey = dimensions => JSON.stringify([url, dimensions.width, dimensions.height, ratio, size, style.backgroundPosition]);
    const cached = artworkCache.get(cacheKey(initial));
    if (cached && !forAnimation) {
      const canvas = cached.cloneNode();
      canvas.getContext("2d").drawImage(cached, 0, 0);
      art.replaceChildren(canvas);
      return;
    }
    let image = decodedArtwork.get(url);
    try {
      if (!image) {
        image = new Image();
        image.src = url;
        await image.decode();
        decodedArtwork.set(url, image);
        if (decodedArtwork.size > 32) decodedArtwork.delete(decodedArtwork.keys().next().value);
      }
      if (!art.isConnected) return;
      const dimensions = bounds();
      if (!dimensions.width || !dimensions.height) return;
      const artwork = {image, size, position: [
        parseFloat(style.backgroundPositionX) / 100, parseFloat(style.backgroundPositionY) / 100]};
      const canvas = document.createElement("canvas");
      canvas.className = "card-art-image";
      canvas.setAttribute("aria-hidden", "true");
      paintCardArtwork(canvas, artwork, dimensions.width * ratio, dimensions.height * ratio);
      if (forAnimation) {
        animatedArtwork.set(art, artwork);
      } else {
        artworkCache.set(cacheKey(dimensions), canvas);
        if (artworkCache.size > 128) artworkCache.delete(artworkCache.keys().next().value);
      }
      art.replaceChildren(canvas);
    } catch {
      // Keep the CSS artwork if decoding the image fails.
    }
  }
  function redrawAnimatedArtwork(art) {
    const artwork = animatedArtwork.get(art), canvas = art?.querySelector("canvas.card-art-image");
    if (!artwork || !canvas) return;
    const bounds = art.getBoundingClientRect(), ratio = devicePixelRatio || 1;
    paintCardArtwork(canvas, artwork, bounds.width * ratio, bounds.height * ratio);
  }
  function cloneCardWithArtwork(source) {
    const clone = source.cloneNode(true), copies = clone.querySelectorAll("canvas");
    source.querySelectorAll("canvas").forEach((canvas, index) => {
      copies[index].getContext("2d").drawImage(canvas, 0, 0);
    });
    return clone;
  }
  function showCard(card, faction = renderingFaction(), original = null) {
    const content = node("div", "card-details"), copy = node("section", "card-detail-copy");
    const origin = catalog.factions[card.faction]?.name || t("Общие карты");
    copy.append(node("p", "eyebrow", `${card.hero ? t("Герой") : t("Коллекция")} · ${origin}`),
      node("h2", "", cardName(card, faction)), node("p", "", description(card, faction)));
    if (card.transform_to) copy.append(node("p", "muted", t("Вторая форма: {0}.", definitions.get(card.transform_to)?.name || card.transform_to)));
    if (card.summon_to) copy.append(node("p", "muted", t("Призывает: {0}.", definitions.get(card.summon_to)?.name || card.summon_to)));
    const alternative = definitions.get(card.transform_to || card.summon_to);
    if (alternative) {
      const inspect = button(t("Посмотреть вторую форму"), () => showCard(alternative, faction, original || card), "primary");
      inspect.id = "card-second-form"; copy.append(inspect);
    }
    if (original) {
      const back = button(t("Вернуться к исходной карте"), () => showCard(original, faction), "text-button");
      back.id = "card-original-form"; copy.append(back);
    }
    content.append(cardNode(card, {faction, onClick: () => {}}), copy);
    showInfo(content);
  }
  function showFactionInfo(key) {
    const faction = catalog.factions[key];
    if (!faction) return;
    const content = node("div", "card-details leader-details faction-details");
    const emblem = node("div", "faction-description-emblem");
    emblem.dataset.faction = key;
    emblem.append(factionMark(key, "pile-crest"), node("strong", "", faction.name));
    const copy = node("section", "card-detail-copy");
    copy.append(node("p", "eyebrow", t("Фракция")), node("h2", "", faction.name));
    if (faction.description) copy.append(node("p", "", faction.description));
    copy.append(node("p", "eyebrow", t("Способность фракции")), node("p", "faction-ability", faction.ability));
    content.append(emblem, copy); showInfo(content);
  }
  function showLeaderInfo(key) {
    if (!catalog?.leaders[key]) return;
    const ability = catalog.leaders[key], faction = factionInfo(key);
    const content = node("div", "card-details leader-details"), copy = node("section", "card-detail-copy");
    const portrait = node("div", "card leader-detail-card"), art = node("span", "card-art");
    portrait.dataset.leader = key;
    portrait.dataset.faction = factionKey(key);
    art.append(leaderPortrait(key));
    const caption = node("div", "leader-preview-caption");
    caption.append(node("strong", "", faction.leader), node("span", "", ability.name));
    portrait.append(art, caption);
    copy.append(node("p", "eyebrow", faction.name), node("h2", "", ability.name), node("p", "", ability.description));
    content.append(portrait, copy);
    showInfo(content);
  }
  function dismissOutside(dialog, panel, close) {
    let startedOutside = false;
    const outside = event => {
      const bounds = panel.getBoundingClientRect();
      return event.clientX < bounds.left || event.clientX > bounds.right
        || event.clientY < bounds.top || event.clientY > bounds.bottom;
    };
    dialog.addEventListener("pointerdown", event => {
      startedOutside = event.isPrimary && event.button === 0 && outside(event);
    });
    dialog.addEventListener("pointercancel", () => { startedOutside = false; });
    dialog.addEventListener("close", () => { startedOutside = false; });
    dialog.addEventListener("click", event => {
      const dismiss = startedOutside && event.detail > 0 && outside(event);
      startedOutside = false;
      if (!dismiss) return;
      event.preventDefault(); event.stopPropagation(); close();
    });
  }
  function showIntel(cards) {
    const content = node("div", "intel-details");
    content.append(node("p", "eyebrow", t("Шпионские игры")), node("h2", "", t("Разведданные")),
      node("p", "muted", cards.length ? t("Открытые карты, которые ещё остаются в руке соперника.") : t("В руке соперника нет открытых карт.")));
    const list = node("div", "intel-cards");
    list.append(...cards.map(card => cardNode(card, {faction: factionKey(state.game.players[1 - state.me].leader)})));
    content.append(list); showInfo(content, "intel");
  }

  let editingDeck = false;
  function openDeckEditor() {
    if (!profile || !window.FrontiersAccounts.user || state || busy || matchSearch) return;
    const draft = profile.draft() || Object.values(catalog.decks).find(item => item.faction === "burgundy");
    deck = [...draft.cards];
    leader = draft.leader || catalog.factions[draft.faction].default_leader;
    activeSavedDeck = null;
    editingDeck = true;
    render();
  }

  function render() {
    if (window.FrontiersNavigation.articleActive) return;
    if (!state?.tutorial_deck) tutorial?.endDeck();
    const active = !!(state?.game && (state.game.phase !== "finished" || !resultDismissed));
    const wasActive = document.body.classList.contains("in-match");
    document.body.classList.toggle("in-match", active);
    const roomVisible = !!state || editingDeck;
    document.body.classList.toggle("in-room", roomVisible);
    document.body.classList.toggle("in-lobby", roomVisible && !active);
    if (!active) weatherEffects.clear();
    (roomVisible ? $("room-status") : document.querySelector(".topbar")).append($("connection"));
    const controls = $("display-controls");
    const toolbar = document.querySelector(roomVisible ? ".toolbar-actions" : ".topbar");
    if (controls.parentElement !== toolbar) toolbar.append(controls);
    $("language-button").hidden = active;
    if (active && !wasActive) window.scrollTo(0, 0);
    renderDashboard();
    $("landing").hidden = roomVisible;
    $("room").hidden = !roomVisible;
    if (!roomVisible) {
      closePresentation();
      tutorial?.render(null);
      return;
    }
    $("room-heading-prefix").hidden = editingDeck;
    $("room-label").textContent = editingDeck ? t("Редактор колоды")
      : state.tutorial_deck ? t("Обучение") : localWorker ? t(state.code) : state.code;
    $("leave-view").textContent = editingDeck ? t("Назад") : "Frontiers";
    $("copy-invite").hidden = editingDeck || active || !!state.duel || !!localWorker || !!state.tutorial_deck;
    $("match-history").hidden = editingDeck || active || !!state.tutorial_deck;
    $("lobby").hidden = !!active;
    $("arena").hidden = !active;
    if (active) renderGame(); else { closeChoice(); closeMulligan(); closeLeaderPreview(); renderLobby(); }
    renderResult();
  }
  function renderLobby() {
    renderLobbyRating();
    const mine = state?.seats[state.me];
    const locked = !!mine?.ready || busy;
    const faction = factionKey(), info = factionInfo();
    document.body.dataset.faction = faction;
    $("faction-select").value = faction;
    $("faction-select").disabled = locked;
    $("faction-name").textContent = info.name;
    $("faction-description").textContent = info.ability;
    document.querySelector(".faction-crest").replaceChildren(factionMark(faction));
    const leaderSelect = $("leader-select");
    const allowedLeaders = Object.entries(catalog.leaders).filter(([, item]) => item.faction === faction);
    if (leaderSelect.dataset.faction !== faction) {
      leaderSelect.replaceChildren(...allowedLeaders.map(([key, item]) => {
        const option = node("option", "", item.name); option.value = key; return option;
      }));
      leaderSelect.dataset.faction = faction;
    }
    const presetSelect = $("deck-preset");
    {
      presetSelect.replaceChildren(...Object.entries(catalog.decks).filter(([, item]) => item.faction === faction).map(([key, item]) => {
        const option = node("option", "", item.name); option.value = key; return option;
      }));
      const custom = node("option", "", t("Своя колода")); custom.value = "custom"; presetSelect.append(custom);
      for (const saved of profile.decks().filter(item => item.faction === faction)) {
        const option = node("option", "", saved.name); option.value = `saved:${saved.id}`; presetSelect.append(option);
      }
      presetSelect.dataset.faction = faction;
    }
    document.querySelector(".leader-portrait > div").textContent = info.leader;
    const seats = [];
    for (let index = 0; state && index < 2; index++) {
      const seat = state.seats[index];
      const item = node("div", `seat ${seat ? "" : "waiting"}`);
      item.append(node("span", "seat-avatar", seat ? seat.name[0].toUpperCase() : "+"));
      const label = node("div");
      label.append(node("strong", "", seat ? `${seat.name}${index === state.me ? t(" · вы") : ""}` : t("Ждём соперника")),
        node("small", "", seat ? seat.ready ? t("Готов к матчу") : seat.online ? t("Выбирает колоду") : t("Не в сети") : t("Передайте другу приглашение")));
      item.append(label);
      if (seat?.ready) item.append(node("span", "ready-dot", "✓"));
      seats.push(item);
    }
    if (state?.duel) {
      seats[1].querySelector("strong").textContent = t("Дуэль с другом");
      seats[1].querySelector("small").textContent = t(state.duel === "declined" ? "Друг отклонил приглашение."
        : state.duel === "expired" ? "Срок приглашения истёк." : "Приглашение отправлено на 2 минуты.");
    }
    $("seats").hidden = editingDeck;
    $("seats").replaceChildren(...seats);
    $("leader-select").value = leader;
    document.querySelector(".leader-portrait .leader-art").replaceWith(leaderPortrait(leader));
    $("lobby-leader").dataset.tooltip = `${info.leader}. ${catalog.leaders[leader].name}`;
    $("lobby-leader").setAttribute("aria-label", $("lobby-leader").dataset.tooltip);
    $("leader-select").disabled = locked;
    $("leader-description").textContent = catalog.leaders[leader].description;
    $("deck-preset").disabled = locked;
    const sorted = [...deck].sort().join(",");
    $("deck-preset").value = Object.keys(catalog.decks).find((key) => [...catalog.decks[key].cards].sort().join(",") === sorted) || "custom";
    const saved = profile.decks().find(item => item.id === activeSavedDeck && item.leader === leader
      && [...item.cards].sort().join(",") === sorted);
    if (saved) $("deck-preset").value = `saved:${saved.id}`;
    const units = deck.filter((key) => definitions.get(key).kind === "unit").length;
    const specials = deck.length - units;
    const valid = units >= 22 && specials <= 10 && deck.length <= 60;
    $("deck-count").textContent = t("{0} отрядов · {1} особых", units, specials);
    $("deck-count").className = `count-badge sr-only ${valid ? "" : "invalid"}`;
    const counts = new Map(); for (const key of deck) counts.set(key, (counts.get(key) || 0) + 1);
    const filter = $("collection-filter").value;
    renderFilterTabs("collection-tabs", filter, (value) => { $("collection-filter").value = value; renderLobby(); });
    renderFilterTabs("deck-tabs", deckFilter, (value) => { deckFilter = value; renderLobby(); });
    for (const [id, category, inDeck] of [["collection", filter, false], ["deck-cards", deckFilter, true]]) {
      const list = $(id), position = list.scrollTop;
      const cards = catalog.cards.filter((card) => card.collectible && card.available !== false && [faction, "neutral"].includes(card.faction) && matchesFilter(card, category)
        && (inDeck || !info.forbidden_abilities?.some(ability => card.abilities.includes(ability)))
        && (inDeck ? counts.has(card.key) : (counts.get(card.key) || 0) < (info.card_limits?.[card.key] ?? card.copies)));
      cards.sort((a, b) => cardOrder(a) - cardOrder(b) || b.base_strength - a.base_strength);
      list.replaceChildren(...cards.map((card) => {
        const item = node("div", "collection-item");
        const count = counts.get(card.key) || 0;
        const controls = node("div", "card-adjust");
        const adjust = button(inDeck ? "−" : "+", () => {
          const kind = inDeck ? "remove" : "add";
          if (state?.tutorial_deck && !tutorial.allowDeckAction(kind, card.key)) return;
          const before = deck.length;
          if (inDeck) deck.splice(deck.indexOf(card.key), 1); else deck.push(card.key);
          deckChanged();
          if (state?.tutorial_deck) tutorial.deckAction(kind, {before, after: deck.length, key: card.key});
        });
        adjust.disabled = locked || (!inDeck && deck.length >= 60);
        adjust.setAttribute("aria-label", `${inDeck ? t("Убрать") : t("Добавить")}: ${cardName(card)}`);
        controls.append(node("span", "", `×${inDeck ? count : (info.card_limits?.[card.key] ?? card.copies) - count}`), adjust);
        item.append(cardNode(card), controls); return item;
      }));
      if (!cards.length) list.append(node("p", "empty-collection", inDeck ? t("В этой категории пока нет карт. Добавьте их из коллекции слева.") : t("Все карты этой категории уже в вашей колоде.")));
      list.scrollTop = position;
    }
    const stats = [[t("Карты в колоде"), deck.length, ""], [t("Карты отрядов"), `${units} / 22+`, units < 22 ? "invalid" : ""],
      [t("Особые карты"), `${specials} / 10`, specials > 10 ? "invalid" : ""],
      [t("Общая сила отрядов"), deck.reduce((sum, key) => sum + definitions.get(key).base_strength, 0), ""],
      [t("Герои"), deck.filter((key) => definitions.get(key).hero).length, ""]];
    $("deck-stats").replaceChildren(...stats.map(([label, value, mode]) => {
      const pair = node("div", mode); pair.append(node("dt", "", label), node("dd", "", String(value))); return pair;
    }));
    $("ready-button").hidden = editingDeck;
    $("ready-hint").hidden = editingDeck;
    if (editingDeck) return;
    $("ready-button").disabled = busy || !connected || (!mine.ready && !valid) || ["expired","declined"].includes(state.duel);
    $("ready-button").textContent = localWorker ? (state.game ? t("Реванш с ботом") : t("Начать матч с ботом"))
      : mine.ready ? t("Отменить готовность") : state.game ? t("Готов к реваншу") : t("Готов к матчу");
    $("ready-hint").textContent = localWorker ? `${t("Матч проходит в этом браузере.")} ${t("Сложность")} · ${t({easy: "Лёгкая", normal: "Обычная", hard: "Сложная"}[state.bot_difficulty] || "Обычная")}`
      : mine.ready ? t("Ждём готовности второго игрока.") : t("Матч начнётся, когда оба игрока будут готовы.");
    if (state.duel) $("ready-hint").textContent = seats[1].querySelector("small").textContent;
    if (state.tutorial_deck) {
      $("ready-button").disabled = busy || tutorial.deckTour?.step !== 5;
      $("ready-button").textContent = t("К сценариям на столе");
      $("ready-hint").textContent = t("Выполните действия из подсказок. Учебная колода не меняет ваши сохранённые колоды.");
      tutorial.renderDeck();
    }
  }

  function matchesFilter(card, filter) {
    return filter === "all" || filter === card.kind || (filter === "hero" && card.hero) || card.rows?.includes(filter);
  }
  function cardOrder(card) { return card.kind === "weather" ? 0 : card.kind === "special" ? 1 : card.hero ? 2 : 3; }
  function renderFilterTabs(id, value, change) {
    $(id).replaceChildren(...FILTERS.map(([key, symbol, label]) => {
      const tab = button("", () => change(key), value === key ? "active" : "");
      tab.dataset.tooltip = t(label); tab.setAttribute("aria-label", t(label)); tab.setAttribute("aria-pressed", String(key === value));
      tab.append(icon(symbol)); return tab;
    }));
  }

  function playerPanel(player, side) {
    const heading = node("div", "player-heading");
    const score = node("span", "score-number numeric-badge");
    score.append(powerValue(player.score));
    heading.append(node("strong", "", player.name), score);
    const gems = node("div", "gems");
    gems.setAttribute("aria-label", t("Жетонов раунда: {0}", player.lives));
    for (let index = 0; index < 2; index++) gems.append(node("span", index >= player.lives ? "lost" : "", "◆"));
    const faction = factionInfo(player.leader);
    const emblem = button("", () => showFactionInfo(factionKey(player.leader)), "player-emblem");
    emblem.dataset.tooltip = faction.ability;
    emblem.setAttribute("aria-label", faction.name);
    emblem.append(factionMark(factionKey(player.leader)));
    emblem.dataset.faction = factionKey(player.leader);
    const details = node("div", "player-details");
    const counts = node("div", "player-meta");
    counts.append(node("span", "player-card-count", t("В руке: {0}", player.hand_count)), gems);
    const discard = button(t("Сброс · {0}", presentedDiscard(side).length), () => openDiscard(side), "mobile-discard-button");
    discard.id = side === state.me ? "mobile-own-discard" : "mobile-enemy-discard";
    discard.setAttribute("aria-haspopup", "dialog");
    details.append(heading, node("span", "player-faction", faction.name), counts, discard);
    const parts = [emblem, details];
    if (player.passed) parts.push(node("div", "passed-tag", t("Пас")));
    if (!state.seats[side].online) parts.push(node("div", "passed-tag", t("Не в сети")));
    return parts;
  }
  function renderGame() {
    tableCardNodes = new Map([...$("arena").querySelectorAll(".card[data-card-id]")]
      .map(element => [element.dataset.cardId, element]));
    const scrollPositions = window.FrontiersCardScroll.remember();
    const game = state.game, me = state.me, mine = game.players[me];
    $("opponent-score").replaceChildren(...playerPanel(game.players[1 - me], 1 - me));
    $("my-score").replaceChildren(...playerPanel(mine, me));
    $("round-label").textContent = game.round;
    $("history").replaceChildren(...game.history.map((round) => node("span", "", `${round.round}: ${round.scores[me]} : ${round.scores[1 - me]}`)));
    let banner;
    if (game.phase === "finished") banner = t("Матч завершён");
    else if (game.phase === "mulligan") banner = mine.mulligan_done ? t("Ждём подтверждения руки соперника") : t("Выберите карты для замены");
    else if (game.pending) banner = game.pending.actor === me ? (game.pending.cards ? t(game.pending.source) : game.pending.kind === "levy" ? t("Выберите отряд из отбоя соперника") : t(factionKey(mine.leader) === "udul" ? "Возрождение: выберите отряд из сброса" : "Лекарь: выберите отряд из сброса")) : t("Соперник выбирает цель способности");
    else banner = game.turn === me ? (game.players[1 - me].passed ? t("Соперник спасовал. Вы можете продолжать ходить") : t("Ваш ход")) : t("Ход соперника");
    if (pendingVersion !== null) banner = t(localWorker ? "Проверяем ход локально…" : "Сервер проверяет ход…");
    $("turn-banner").textContent = banner;
    $("turn-banner").dataset.tooltip = banner;
    $("turn-banner").className = `turn-banner ${game.turn === me && game.phase === "playing" ? "your-turn" : ""}`;
    reconcileChildren($("enemy-rows"), [...ROWS].reverse().map(row => combatRow(1 - me, row)));
    reconcileChildren($("own-rows"), ROWS.map(row => combatRow(me, row)));
    const activeWeather = new Map(game.weather.map(effect => [effect.key, effect]));
    $("weather-strip").replaceChildren(...[...activeWeather.values()].map(effect => node("span", "weather-chip", t(effect.name))));
    for (const [id, player] of [["leader-button", mine], ["enemy-leader", game.players[1 - me]]]) {
      const text = node("span", "leader-caption");
      text.append(node("strong", "", factionInfo(player.leader).leader), node("small", "", catalog.leaders[player.leader].name));
      $(id).replaceChildren(leaderPortrait(player.leader), text, node("span", "leader-availability", player.leader_blocked ? t("Заблокирован") : catalog.leaders[player.leader].passive ? t("Пассивная способность") : player.leader_used ? t("Использован") : id === "leader-button" ? t("Использовать лидера") : t("Лидер соперника")));
      $(id).classList.toggle("used", player.leader_used || player.leader_blocked);
      if (player.leader === "udul_souls") $(id).append(node("span", "soul-counter", t("Души: {0} / 3", player.souls || 0)));
      $(id).dataset.tooltip = catalog.leaders[player.leader].description;
    }
    $("my-score").classList.toggle("active-player", game.turn === me && game.phase === "playing");
    $("opponent-score").classList.toggle("active-player", game.turn !== me && game.phase === "playing");
    for (const [prefix, player] of [["own", mine], ["enemy", game.players[1 - me]]]) {
      $(prefix + "-deck").dataset.faction = factionKey(player.leader);
      $(prefix + "-deck").replaceChildren(factionMark(factionKey(player.leader), "pile-crest"), node("strong", "", String(player.deck_count)), node("small", "", t("Колода")));
      renderDiscardPreview(prefix === "own" ? me : 1 - me);
    }
    $("leader-button").dataset.tooltip = catalog.leaders[mine.leader].description;
    $("leader-button").disabled = false;
    $("pass-button").disabled = !usableMoves().some((move) => move.type === "pass");
    $("concede-button").hidden = !!state.tutorial;
    $("concede-button").disabled = !usableMoves().some((move) => move.type === "concede");
    const canSwap = game.phase === "mulligan" && !mine.mulligan_done;
    $("mulligan-button").hidden = !canSwap;
    $("mulligan-button").disabled = !connected || pendingVersion !== null;
    $("mulligan-button").textContent = swaps.size ? t("Заменить карт: {0}", swaps.size) : t("Оставить руку");
    $("hand-count").textContent = t("В руке {0} · В колоде {1}", mine.hand.length, mine.deck_count);
    const handCards = mine.hand.map((card) => cardNode(card, {
      disabled: !!opponentPresentation,
      selected: canSwap ? swaps.has(card.id) : selected === card.id,
      onClick: () => {
        if (canSwap && pendingVersion === null) {
          toggleMulligan(mine.hand.indexOf(card));
          renderGame();
        } else if (usableMoves().some((move) => move.type === "play" && move.card_id === card.id)) {
          selected = selected === card.id ? null : card.id; renderGame();
        } else showCard(card);
      },
    }));
    reconcileChildren($("hand"), handCards);
    tableCardNodes = null;
    if (!mine.hand.length) $("hand").append(node("div", "empty-hand", game.phase === "finished" ? t("Матч завершён.") : t("Рука пуста. Можно использовать доступную способность лидера или спасовать.")));
    const chosen = mine.hand.find((card) => card.id === selected);
    const moves = selectedMoves();
    const info = [];
    if (mine.revealed?.length) info.push(button(t("Разведданные · {0}", mine.revealed.length), () => showIntel(mine.revealed), "text-button"));
    if (game.phase === "finished") {
      const reopen = button(t("Итоги матча"), openResult, "primary"); reopen.id = "result-reopen"; info.push(reopen);
    } else if (chosen) {
      const title = node("strong", "selected-card-name", cardName(chosen));
      title.dataset.tooltip = cardName(chosen);
      info.push(title);
      const hint = chosen.key === "horn" ? t("Выберите подсвеченное место для {0} слева", renderingFaction() === "skone" ? t("Командного рога") : t("штандарта")) : moves.some((move) => move.target_id) ? t("Выберите свой отряд на поле") : moves.length > 1 ? t("Выберите подсвеченный ряд") : "";
      if (hint) info.push(node("span", "selected-card-hint", hint));
      if (moves.length === 1 && !moves[0].target_id && chosen.key !== "horn") info.push(button(t("Сыграть"), () => send(moves[0]), "primary play-card-button"));
      info.push(button(t("О карте"), () => showCard(chosen), "card-info-button"));
    } else if (!canSwap) info.push(node("span", "", t("Нажмите на карту в руке, чтобы выбрать действие")));
    $("selection-info").replaceChildren(...info);
    syncTableCardProportions();
    window.FrontiersCardScroll.restore(scrollPositions);
    renderChoices();
    renderMulligan();
    renderLeaderPreview();
    startScorchAnimations();
    weatherEffects.update();
    tutorial?.render(state.tutorial, game, busy || pendingVersion !== null || !!opponentPresentation, selected);
  }
  function presentedDiscard(side) {
    const game = state.game;
    const hidden = new Set();
    for (const burn of burningCards.values()) {
      if (burn.deferDiscard && burn.match === game.match_id && burn.side === side) hidden.add(burn.cardId);
    }
    return game.players[side].discard.filter(card => !hidden.has(card.id));
  }
  function renderDiscardPreview(side) {
    const discard = presentedDiscard(side), card = discard.at(-1);
    const faction = factionKey(state.game.players[side].leader);
    const preview = node("span", `discard-preview ${card ? artClass(card, faction) : ""}`);
    preview.append(card?.key === "frost" ? icon("frost") : node("span", "", card ? glyph(card, faction) : "∅"));
    const own = side === state.me, label = `${t(own ? "Ваш сброс" : "Сброс соперника")}: ${discard.length}`;
    const pile = $(own ? "own-discard" : "enemy-discard");
    pile.replaceChildren(preview, node("small", "", t("Сброс · {0}", discard.length)));
    pile.setAttribute("aria-label", label);
    const mobile = $(own ? "mobile-own-discard" : "mobile-enemy-discard");
    if (mobile) { mobile.textContent = t("Сброс · {0}", discard.length); mobile.setAttribute("aria-label", label); }
  }
  function renderDiscardCards(list, side) {
    const cards = presentedDiscard(side);
    const faction = factionKey(state.game.players[side].leader);
    list.replaceChildren(...cards.map(card => cardNode(card, {faction})));
    if (!cards.length) list.append(node("p", "muted", t("В сбросе пока нет карт.")));
  }
  function collectScorchedCards(previous, next) {
    const before = previous?.game, game = next.game;
    if (!before || !game || game.version <= before.version) return;
    const ids = new Set(game.scorched || []);
    for (let side = 0; side < 2; side++) {
      const board = before.players[side].board;
      for (const card of board) {
        const key = `${game.version}:${card.id}`;
        if (!ids.has(card.id) || burningCards.has(key)) continue;
        const source = document.querySelector(`.row-cards [data-card-id="${CSS.escape(card.id)}"]`);
        if (!source) continue;
        const bounds = source.getBoundingClientRect();
        if (!bounds.width || !bounds.height) continue;
        const order = board.filter(item => item.row === card.row).map(item => item.id);
        queueScorchBurn(game, card.id, side, card.row, cloneCardWithArtwork(source), order.slice(order.indexOf(card.id) + 1));
      }
    }
    for (const {card, side, row} of game.executed_on_arrival || []) {
      const image = cardNode(card, {small: true, faction: card.faction});
      queueScorchBurn(game, card.id, side, row, image, [], true);
    }
    if (burningCards.size && currentNotice?.type === "turn") {
      noticeAnimation?.cancel(); noticeAnimation = null; currentNotice = null;
      $("match-announcement").hidden = true;
    }
  }
  function queueScorchBurn(game, id, side, row, image, following, deferDiscard = false) {
    const key = `${game.version}:${id}`;
    if (burningCards.has(key)) return;
    const element = node("div", "scorch-burn");
    image.removeAttribute("data-card-id"); image.removeAttribute("title");
    image.classList.remove("selected", "targetable", "opponent-arrival"); image.tabIndex = -1;
    element.dataset.burnId = id; element.setAttribute("aria-hidden", "true"); element.inert = true;
    element.append(image);
    const burn = {element, image, side, row, elapsed: 0, match: game.match_id, version: game.version,
      cardId: id, following, deferDiscard, animations: [], started: false};
    scorchFire.prepare(burn, key); burningCards.set(key, burn);
  }
  function clearScorchAnimations() {
    for (const burn of burningCards.values()) {
      for (const animation of burn.animations) animation.cancel();
      burn.element.remove();
    }
    burningCards.clear();
    cancelAnimationFrame(scorchFrame); scorchFrame = null; scorchTick = null;
    scorchFire.clear();
  }
  function startScorchAnimations() {
    if (opponentPresentation) return;
    for (const [id, burn] of burningCards) {
      if (burn.started || !burn.element.isConnected) continue;
      burn.started = true;
      const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
      burn.reduced = reduced;
      burn.element.classList.toggle("reduced-motion", reduced);
      const frames = reduced ? [{opacity: 1}, {opacity: 0}] : [
        {offset: 0, opacity: 1, filter: "brightness(1) sepia(0) saturate(1)", clipPath: scorchFire.clip(burn, 0)},
        {offset: .18, opacity: 1, filter: "brightness(1.1) sepia(.75) saturate(1.3)", clipPath: scorchFire.clip(burn, .18)},
        {offset: .6, opacity: 1, filter: "brightness(.4) sepia(.5) saturate(.2)", clipPath: scorchFire.clip(burn, .6)},
        {offset: 1, opacity: 0, filter: "brightness(.1) sepia(.5) saturate(0)", clipPath: scorchFire.clip(burn, 1)},
      ];
      burn.duration = reduced ? 220 : window.FrontiersFire.duration;
      const animation = burn.image.animate(frames, {duration: burn.duration, easing: "linear", fill: "both"});
      animation.pause(); animation.currentTime = 0;
      animation.finished.catch(() => {});
      burn.animations.push(animation);
    }
    scheduleScorchFrame();
  }
  function scheduleScorchFrame() {
    if (scorchFrame === null && burningCards.size && document.visibilityState === "visible") scorchFrame = requestAnimationFrame(advanceScorchFrame);
  }
  function advanceScorchFrame(time) {
    scorchFrame = null;
    if (document.visibilityState !== "visible") { scorchTick = null; return scorchFire.clear(); }
    // Считаем показанные кадры: фоновая вкладка не пропускает весь эффект за один скачок часов.
    const delta = scorchTick === null ? 16 : Math.max(0, Math.min(50, time - scorchTick));
    scorchTick = time;
    const discardsToRefresh = new Set();
    for (const [id, burn] of burningCards) {
      if (!burn.started) continue;
      if (!burn.sounded) {
        burn.sounded = true;
        audio.burn(burn.match, burn.version, burn.duration, "table");
      }
      burn.elapsed = Math.min(burn.duration, burn.elapsed + delta);
      burn.animations[0].currentTime = burn.elapsed;
      if (burn.elapsed >= burn.duration) {
        burningCards.delete(id); burn.element.remove();
        for (const animation of burn.animations) animation.cancel();
        if (burn.deferDiscard && burn.match === state?.game?.match_id) discardsToRefresh.add(burn.side);
      }
    }
    for (const side of discardsToRefresh) {
      renderDiscardPreview(side);
      const list = $("info-dialog").open && $("info-content").querySelector(`[data-discard-side="${side}"]`);
      if (list) renderDiscardCards(list, side);
    }
    scorchFire.draw(burningCards, delta);
    if (burningCards.size) scheduleScorchFrame();
    else { scorchTick = null; playAnnouncement(); }
  }
  function viewBoard() {
    const dialog = $("choice-dialog");
    if (!dialog.open) return;
    viewingBoardDuringChoice = true;
    dialog.close();
    document.querySelector("main").inert = true;
    $("board-return").hidden = false;
    $("board-return").focus();
  }
  function endBoardView() {
    if (!viewingBoardDuringChoice) return;
    viewingBoardDuringChoice = false;
    document.querySelector("main").inert = false;
    $("board-return").hidden = true;
  }
  function closeLeaderPreview() {
    leaderPreviewAnimation?.cancel(); leaderPreviewAnimation = null; leaderPreview = null;
    if ($("leader-dialog").open) $("leader-dialog").close();
  }
  function renderLeaderPreview() {
    if (!leaderPreview) return;
    const game = state?.game;
    if (state?.code !== leaderPreview.code || !game || game.match_id !== leaderPreview.match ||
        game.players[leaderPreview.side]?.leader !== leaderPreview.key) return closeLeaderPreview();
    const player = game.players[leaderPreview.side], own = leaderPreview.side === state.me;
    const passive = catalog.leaders[leaderPreview.key].passive;
    const available = own && game.phase === "playing" && !player.leader_used && !player.leader_blocked && !passive;
    const moves = available ? usableMoves().filter(move => move.type === "leader") : [];
    const targeted = available && leaderPreview.key === "skone_horn";
    $("leader-rows").hidden = !targeted;
    $("leader-rows").replaceChildren(...(targeted ? ROWS.map(row => {
      const choice = button(t(ROW_NAMES[row]), () => { leaderPreview.row = row; renderLeaderPreview(); });
      choice.prepend(icon(row)); choice.dataset.row = row;
      choice.setAttribute("aria-pressed", String(leaderPreview.row === row));
      choice.disabled = !moves.some(move => move.row === row);
      return choice;
    }) : []));
    $("leader-apply").disabled = !moves.some(move => !targeted || move.row === leaderPreview.row);
    $("leader-apply").hidden = !available;
    $("leader-cancel").textContent = t(available ? "Отмена" : "Закрыть");
    const status = player.leader_blocked ? "Заблокирован" : passive ? "Пассивная способность" : player.leader_used ? "Использован"
      : !own ? "Лидер соперника" : game.phase === "finished" ? "Матч завершён"
      : !connected ? "Соединение потеряно. Дождитесь восстановления связи или отмените выбор."
      : game.turn !== state.me ? "Ход соперника" : pendingVersion !== null || opponentPresentation ? "Сервер проверяет ход…"
      : player.leader === "udul_souls" && player.souls < 3 ? "Нужно собрать три души."
      : factionKey(player.leader) === "udul" ? "Один раз за раунд. Применение завершит ваш ход."
      : "Один раз за матч. Применение завершит ваш ход.";
    $("leader-confirmation-status").textContent = t(status) + (player.leader === "udul_souls" ? " · " + t("Души: {0} / 3", player.souls || 0) : "");
  }
  function openLeaderPreview(side = state?.me) {
    if (!state?.game || !state.game.players[side]) return;
    selected = null; renderGame();
    const game = state.game, key = game.players[side].leader;
    leaderPreview = {code: state.code, match: game.match_id, side, key};
    const preview = $("leader-preview"), caption = node("div", "leader-preview-caption");
    caption.append(node("strong", "", factionInfo(key).leader), node("span", "", catalog.leaders[key].name));
    preview.replaceChildren(leaderPortrait(key), caption);
    $("leader-title").textContent = catalog.leaders[key].name;
    $("leader-rule").textContent = catalog.leaders[key].description;
    document.querySelector(".leader-confirmation-copy .eyebrow").textContent = factionInfo(key).name;
    renderLeaderPreview();
    $("leader-dialog").showModal();
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const source = $(side === state.me ? "leader-button" : "enemy-leader").getBoundingClientRect(), target = preview.getBoundingClientRect();
      const x = source.left + source.width / 2 - target.left - target.width / 2;
      const y = source.top + source.height / 2 - target.top - target.height / 2;
      const scale = Math.min(source.width / target.width, source.height / target.height);
      leaderPreviewAnimation = preview.animate([
        {transform: `translate(${x}px, ${y}px) scale(${scale})`, opacity: .65},
        {transform: "none", opacity: 1},
      ], {duration: 480, easing: "cubic-bezier(.2,.7,.2,1)"});
    }
  }
  function closeMulligan() {
    if ($("mulligan-dialog").open) $("mulligan-dialog").close();
    if ($("starter-dialog").open) $("starter-dialog").close();
  }
  function focusMulligan(index, keyboard = false) {
    const hand = state?.game?.players[state.me].hand;
    if (!hand?.length) return;
    mulliganIndex = Math.max(0, Math.min(hand.length - 1, index));
    renderMulligan();
    if (keyboard) $("mulligan-cards").children[mulliganIndex]?.focus({preventScroll: true});
  }
  function toggleMulligan(index) {
    const game = state?.game;
    if (!game || game.phase !== "mulligan" || game.players[state.me].mulligan_done || !connected || pendingVersion !== null) return;
    const card = game.players[state.me].hand[index];
    if (!card) return;
    if (swaps.has(card.id)) swaps.delete(card.id);
    else if (swaps.size < (game.players[state.me].mulligan_limit ?? 2)) swaps.add(card.id);
    else return toast(t("Снимите отметку с одной из выбранных карт."));
    renderMulligan();
  }
  function renderMulligan() {
    const game = state?.game;
    if (!game || game.phase !== "mulligan") return closeMulligan();
    const mine = game.players[state.me], hand = mine.hand;
    const limit = mine.mulligan_limit ?? 2;
    mulliganIndex = Math.max(0, Math.min(hand.length - 1, mulliganIndex));
    const waiting = mine.mulligan_done;
    const blocked = waiting || !connected || pendingVersion !== null;
    const match = `${state.code}:${game.match_id}`;
    if (starterMatch !== match) { starterMatch = match; starterChoice = null; }
    if (mine.can_choose_starter && !waiting && starterChoice === null) {
      if ($("mulligan-dialog").open) $("mulligan-dialog").close();
      $("starter-me").disabled = $("starter-opponent").disabled = blocked;
      if (!$("starter-dialog").open) $("starter-dialog").showModal();
      return;
    }
    if ($("starter-dialog").open) $("starter-dialog").close();
    const signature = `${i18n.language}:${hand.map(card => card.id).join(",")}`;
    for (const [id, thumbnail] of [["mulligan-cards", false], ["mulligan-thumbnails", true]]) {
      const track = $(id);
      // Сохраняем элементы при навигации: CSS плавно перемещает соседние карты.
      if (track.dataset.hand !== signature) {
        track.replaceChildren(...hand.map((card, index) => cardNode(card, {onClick: () => {
          if (thumbnail || index !== mulliganIndex) focusMulligan(index);
          else toggleMulligan(index);
        }})));
        track.dataset.hand = signature;
      }
      [...track.children].forEach((element, index) => {
        const distance = index - mulliganIndex, chosen = swaps.has(hand[index].id);
        element.classList.toggle("focused", distance === 0);
        element.classList.toggle("selected", chosen);
        element.setAttribute("aria-pressed", String(chosen));
        element.tabIndex = thumbnail || distance === 0 ? 0 : -1;
        if (!thumbnail) {
          element.style.setProperty("--offset", String(distance));
          element.style.setProperty("--scale", String(Math.max(.6, 1 - Math.abs(distance) * .14)));
          element.style.setProperty("--opacity", Math.abs(distance) > 2 ? "0" : "1");
          element.style.setProperty("--layer", String(10 - Math.abs(distance)));
          element.hidden = Math.abs(distance) > 2;
          element.setAttribute("aria-label", `${element.dataset.tooltip}${chosen ? t(" Выбрана для замены.") : ""}`);
        }
      });
    }
    $("mulligan-dialog").classList.toggle("waiting", waiting);
    $("mulligan-title").firstChild.textContent = waiting ? t("Рука готова. Ждём соперника ") : t("Выберите карты для замены ");
    $("mulligan-count").textContent = waiting ? "✓" : `${swaps.size}/${limit}`;
    $("mulligan-prev").disabled = mulliganIndex === 0;
    $("mulligan-next").disabled = mulliganIndex === hand.length - 1;
    const focused = hand[mulliganIndex];
    $("mulligan-card-name").textContent = focused ? cardName(focused) : t("Начальная рука");
    $("mulligan-card-description").textContent = focused ? description(focused) : "";
    $("mulligan-select").disabled = blocked || (!swaps.has(focused?.id) && swaps.size >= limit);
    $("mulligan-select").textContent = swaps.has(focused?.id) ? t("Оставить эту карту") : t("Выбрать для замены");
    $("mulligan-select").hidden = waiting;
    $("mulligan-button").disabled = blocked;
    $("mulligan-button").hidden = waiting;
    $("mulligan-button").textContent = swaps.size ? t("Заменить карт: {0}", swaps.size) : t("Оставить руку");
    $("starter-change").hidden = !mine.can_choose_starter;
    $("starter-change").disabled = blocked || waiting;
    $("starter-change").textContent = t(starterChoice === state.me ? "Первым ходите вы · Изменить" : "Первым ходит соперник · Изменить");
    $("mulligan-concede").disabled = !usableMoves().some(move => move.type === "concede");
    $("mulligan-hint").textContent = !connected ? t("Соединение потеряно. Выбранные карты сохранятся до восстановления связи.")
      : pendingVersion !== null ? t("Сервер подтверждает выбор…")
      : waiting ? t("Ваш выбор подтверждён. Матч начнётся, когда соперник оставит свою руку.")
      : t("← → — просмотр · Enter — выбор карты · лимит замены: {0}", limit);
    if (!$("mulligan-dialog").open) $("mulligan-dialog").showModal();
    tutorial?.scheduleBoardPosition();
  }
  function ceremonyEmblem(kind) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 120 120"); svg.setAttribute("class", "ceremony-emblem");
    svg.setAttribute("aria-hidden", "true");
    let ink = "currentColor";
    function shape(d, fill = "none", width = "2", parent = svg, stroke = ink) {
      const path = document.createElementNS(svg.namespaceURI, "path");
      for (const [key, value] of Object.entries({d, fill, stroke, "stroke-width": width, "stroke-linejoin": "round"})) path.setAttribute(key, value);
      parent.append(path);
      return path;
    }
    if (kind === "pass") {
      const flag = icon("banner"); flag.setAttribute("x", "16"); flag.setAttribute("y", "8"); flag.setAttribute("width", "92"); flag.setAttribute("height", "104"); svg.append(flag);
      return svg;
    }
    if (kind === "enemy-turn") {
      const opponent = icon("opponent"); opponent.setAttribute("x", "16"); opponent.setAttribute("y", "6"); opponent.setAttribute("width", "88"); opponent.setAttribute("height", "108"); svg.append(opponent);
      return svg;
    }
    const broken = kind === "defeat" || kind === "round-loss";
    ink = broken ? "#bd9278" : "#c99e4c";
    const highlight = broken ? ink : "#d7b365";
    svg.setAttribute("viewBox", "0 0 180 180");
    for (const angle of [-45, 45]) {
      const sword = document.createElementNS(svg.namespaceURI, "g");
      sword.setAttribute("transform", `translate(90 98) rotate(${angle})`);
      svg.append(sword);
      shape("M0-101 8-84V53H-8V-84Z", ink, "1", sword).setAttribute("stroke-linejoin", "miter");
      shape("M0-88V50", "none", "1.4", sword, broken ? "#493126" : "#372a16").setAttribute("opacity", ".8");
      shape("M-19 50H19V57H-19Z", highlight, "0", sword);
      shape("M-4 56H4V79H-4Z", ink, "0", sword);
      const pommel = document.createElementNS(svg.namespaceURI, "circle");
      for (const [key, value] of Object.entries({cy: "83", r: "6.5", fill: highlight})) pommel.setAttribute(key, value);
      sword.append(pommel);
    }
    shape("M48 49 90 38l42 11v43c0 28-19 47-42 60-23-13-42-32-42-60Z", "#15140e", "4");
    shape("M56 55 90 46l34 9v37c0 23-15 39-34 51-19-12-34-28-34-51Z", "none", "1.5");
    shape("m58 29-7-23 23 14L90 4l16 16 23-14-7 23Z", ink, "0");
    if (kind === "draw" || kind === "round-draw") {
      shape("M90 69v46.5M64.5 79.5h51M64.5 79.5 51 105h27Zm51 0L102 105h27ZM73.5 123h33", "none", "3")
        .setAttribute("transform", "translate(90 96) scale(.68) translate(-90 -96)");
    } else if (broken) {
      shape("M94 54 82 84 101 92 77 131", "none", "4.5");
    }
    return svg;
  }
  function clearAnnouncements() {
    noticeQueue = []; currentNotice = null;
    noticeAnimation?.cancel(); noticeAnimation = null;
    $("match-announcement").hidden = true;
  }
  function closePresentation() {
    clearResultTimer();
    closeMulligan(); closeLeaderPreview(); clearScorchAnimations(); clearAnnouncements();
    if ($("result-dialog").open) $("result-dialog").close();
  }
  function playAnnouncement() {
    if (currentNotice || burningCards.size || opponentPresentation) return;
    const next = noticeQueue.shift();
    if (!next) return renderResult();
    if (!state?.game || resultDismissed) return clearAnnouncements();
    currentNotice = next;
    const layer = $("match-announcement");
    layer.dataset.kind = next.kind; layer.dataset.sequence = String(++noticeSerial);
    $("announcement-emblem").replaceChildren(ceremonyEmblem(next.kind));
    $("announcement-title").textContent = next.title;
    $("announcement-detail").textContent = next.detail || "";
    layer.hidden = false;
    audio.notice(next.kind);
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const animation = layer.animate([
      {opacity: 0, transform: reduced ? "none" : "translateY(8px)", offset: 0},
      {opacity: 1, transform: "none", offset: .16},
      {opacity: 1, transform: "none", offset: .78},
      {opacity: 0, transform: reduced ? "none" : "translateY(-4px)", offset: 1},
    ], {duration: next.type === "round" ? 2600 : 1900, easing: "ease-in-out", fill: "both"});
    noticeAnimation = animation;
    animation.finished.then(() => {
      if (noticeAnimation !== animation) return;
      layer.hidden = true; currentNotice = null; noticeAnimation = null;
      animation.cancel(); playAnnouncement();
    }, () => {});
  }
  function announceChanges(previous, next) {
    const before = previous?.game, game = next.game;
    // Снимок при входе и повторная доставка той же версии не повторяют старые события.
    if (!before || !game || game.version <= before.version || before.phase === "finished") return;
    if (game.phase === "finished") { clearAnnouncements(); renderResult(); return; }
    const notices = [], me = next.me;
    const rounds = game.history.slice(before.history.length);
    if (before.phase === "playing") {
      for (const side of [before.turn, 1 - before.turn]) {
        if (!before.players[side].passed && (game.players[side].passed || rounds.length)) {
          notices.push({type: "pass", kind: "pass", title: side === me ? t("Вы спасовали") : t("Противник спасовал"), detail: game.players[side].name});
        }
      }
    }
    for (const round of rounds) {
      const kind = round.winner === null ? "round-draw" : round.winner === me ? "round-win" : "round-loss";
      notices.push({type: "round", kind, title: round.winner === null ? t("Ничья в раунде") : round.winner === me ? t("Вы выиграли раунд!") : t("Вы проиграли раунд"),
        detail: t("Раунд {0} · {1} : {2}", round.round, round.scores[me], round.scores[1 - me])});
    }
    if (game.phase === "playing" && (before.phase === "mulligan" || game.turn !== before.turn || rounds.length)) {
      notices.push({type: "turn", kind: game.turn === me ? "your-turn" : "enemy-turn", title: game.turn === me ? t("Ваш ход!") : t("Ход противника"), detail: t("Раунд {0}", game.round)});
    }
    if (!notices.length && game.phase !== "finished") return;
    // Устаревшее объявление хода уступает новому действию; результаты и пас сохраняют порядок.
    noticeQueue = noticeQueue.filter(notice => notice.type !== "turn");
    if (currentNotice?.type === "turn") {
      noticeAnimation?.cancel(); noticeAnimation = null; currentNotice = null;
      $("match-announcement").hidden = true;
    }
    noticeQueue.push(...notices);
    playAnnouncement();
  }
  function dismissResult() {
    resultDismissed = true;
    clearResultTimer();
    clearAnnouncements();
    if ($("result-dialog").open) $("result-dialog").close();
    render();
  }
  function clearResultTimer() { clearTimeout(resultTimer); resultTimer = null; }
  function minimizeResult() {
    resultMinimized = true; clearResultTimer();
    if ($("result-dialog").open) $("result-dialog").close();
    render();
  }
  function openResult() {
    resultMinimized = false; resultReadyAt = 0; clearResultTimer(); renderResult();
  }
  function renderResult() {
    const game = state?.game;
    if (state?.tutorial || !game || game.phase !== "finished" || resultDismissed || resultMinimized || currentNotice || noticeQueue.length || burningCards.size || opponentPresentation) return;
    const dialog = $("result-dialog"), me = state.me;
    const signature = `${state.code}:${game.version}:${me}`;
    if (resultSignature !== signature) {
      const outcome = game.winner === null ? "draw" : game.winner === me ? "victory" : "defeat";
      dialog.dataset.outcome = outcome;
      $("result-emblem").replaceChildren(ceremonyEmblem(outcome));
      $("result-title").textContent = {victory: t("Победа!"), defeat: t("Поражение"), draw: t("Ничья")}[outcome];
      const conceded = game.players.every(player => player.lives > 0);
      $("result-subtitle").textContent = conceded ? game.winner === me ? t("Соперник сдался.") : t("Вы сдались.") : t("Итоги раундов");
      const table = node("table", "match-score-table"), head = node("thead"), body = node("tbody"), headers = node("tr");
      table.append(node("caption", "", t("Счёт игроков по раундам")));
      for (const title of [t("Игрок"), t("Раунд 1"), t("Раунд 2"), t("Раунд 3")]) {
        const cell = node("th", "", title); cell.scope = "col"; headers.append(cell);
      }
      head.append(headers);
      for (const side of [me, 1 - me]) {
        const row = node("tr"), name = node("th", "", `${game.players[side].name}${side === me ? t(" · вы") : ""}`);
        name.scope = "row"; row.append(name);
        for (let number = 1; number <= 3; number++) {
          const round = game.history.find(item => item.round === number);
          row.append(node("td", round?.winner === side ? "round-winner" : "", round ? String(round.scores[side]) : "—"));
        }
        body.append(row);
      }
      table.append(head, body); $("result-table").replaceChildren(table);
      resultSignature = signature;
      resultReadyAt = performance.now() + 900;
    }
    if (performance.now() < resultReadyAt) {
      if (resultTimer === null) resultTimer = setTimeout(() => { resultTimer = null; renderResult(); }, resultReadyAt - performance.now());
      return;
    }
    closeMulligan(); closeChoice(); closeLeaderPreview();
    if ($("info-dialog").open) $("info-dialog").close();
    if (!dialog.open) {
      dialog.showModal();
      audio.result(game.match_id, dialog.dataset.outcome);
    }
  }
  function syncTableCardProportions() {
    const reference = $("hand").querySelector(".card.unit:not(.hero), .card:not(.hero)") || $("hand").querySelector(".card");
    if (!reference) return;
    const cardStyle = getComputedStyle(reference);
    const width = reference.getBoundingClientRect().width - parseFloat(cardStyle.borderLeftWidth) - parseFloat(cardStyle.borderRightWidth);
    if (width <= 0) return;
    const power = reference.querySelector(".card-power");
    const powerStyle = getComputedStyle(power);
    const seal = $("hand").querySelector(".combat-seal, .ability-seal");
    const values = {
      "power-size": power.getBoundingClientRect().width,
      "power-font": parseFloat(powerStyle.fontSize),
      "badge-border": parseFloat(powerStyle.borderLeftWidth),
      "seal-gap": parseFloat(getComputedStyle(reference.querySelector(".card-seals")).gap),
    };
    if (seal) {
      const owner = seal.closest(".card"), ownerStyle = getComputedStyle(owner);
      const ownerWidth = owner.getBoundingClientRect().width - parseFloat(ownerStyle.borderLeftWidth) - parseFloat(ownerStyle.borderRightWidth);
      values["seal-size"] = seal.getBoundingClientRect().width / ownerWidth * width;
      const combat = $("hand").querySelector(".combat-seal");
      if (combat) values["seal-padding"] = parseFloat(getComputedStyle(combat).paddingLeft) / ownerWidth * width;
    }
    for (const [key, pixels] of Object.entries(values)) {
      document.body.style.setProperty(`--table-${key}`, `${(pixels / width * 100).toFixed(4)}cqw`);
    }
  }
  function reconcileChildren(parent, elements) {
    const wanted = new Set(elements);
    for (const element of [...parent.children]) {
      if (!wanted.has(element)) element.remove();
    }
    for (const [index, element] of elements.entries()) {
      if (parent.children[index] !== element) parent.insertBefore(element, parent.children[index] || null);
    }
  }
  function combatRow(side, row) {
    const game = state.game, player = game.players[side];
    const faction = factionKey(player.leader);
    const own = side === state.me;
    const chosen = game.players[state.me].hand.find((card) => card.id === selected);
    const targetSide = chosen?.abilities?.includes("spy") ? 1 - state.me : state.me;
    const rowMove = selectedMoves().find((move) => move.row === row && !move.target_id);
    const slotMove = own && chosen?.key === "horn" && rowMove;
    const droppable = side === targetSide && !!rowMove && chosen?.key !== "horn";
    const weather = [...new Set(game.weather.filter(effect => WEATHER[effect.key]?.includes(row)).map(effect => effect.key))];
    const weathered = weather.length > 0;
    const result = document.querySelector(`.combat-row[data-side="${own ? "own" : "enemy"}"][data-row="${row}"]`) || node("div");
    result.className = `combat-row ${own ? "own" : "enemy"} ${droppable ? "droppable" : ""} ${weathered ? "weathered" : ""}`;
    result.onclick = null; result.onkeydown = null;
    result.removeAttribute("tabindex"); result.removeAttribute("role"); result.removeAttribute("aria-label");
    result.dataset.side = own ? "own" : "enemy";
    result.dataset.row = row;
    result.dataset.weather = weather.join(" ");
    if (droppable) {
      result.tabIndex = 0; result.setAttribute("role", "button");
      result.setAttribute("aria-label", t("Разыграть карту: {0}", t(ROW_NAMES[row])));
      result.onclick = () => send(rowMove);
      result.onkeydown = event => {
        if (event.target === result && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault(); send(rowMove);
        }
      };
    }
    const label = node("div", "row-info");
    label.dataset.tooltip = t(ROW_NAMES[row]);
    const rowScore = node("strong", "numeric-badge");
    rowScore.append(powerValue(player.rows[row]));
    label.append(node("span", "row-symbol", ROW_GLYPHS[row]), rowScore, node("span", "", t(ROW_NAMES[row])));
    for (const card of player.specials.filter((item) => item.row === row)) {
      const marker = button(glyph(card), (event) => { event.stopPropagation(); showCard(card, faction); }, "mobile-row-effect");
      marker.dataset.tooltip = cardName(card, faction);
      marker.setAttribute("aria-label", marker.dataset.tooltip);
      label.append(marker);
    }
    if (player.leader_horn.includes(row)) label.append(node("span", "mobile-row-effect", "×2"));
    const cards = result.querySelector(".row-cards") || node("div", "row-cards");
    const liveCards = new Map(), rowContents = [];
    for (const card of player.board.filter((item) => item.row === row)) {
      const move = own ? selectedMoves().find((option) => option.target_id === card.id) : null;
      const element = cardNode(card, {small: true, faction, targetable: !!move,
        onClick: () => move ? send(move) : droppable ? send(rowMove) : showCard(card, faction)});
      liveCards.set(card.id, element); rowContents.push(element);
    }
    // Занимаем прежние места сгорающих карт, чтобы оставшиеся отряды не прыгали под огонь.
    for (const burn of burningCards.values()) {
      if (burn.side !== side || burn.row !== row) continue;
      const following = burn.following.find(id => liveCards.has(id));
      const index = following ? rowContents.indexOf(liveCards.get(following)) : rowContents.length;
      rowContents.splice(index, 0, burn.element);
    }
    const medallion = cards.querySelector(".row-medallion") || node("span", "row-medallion");
    if (!medallion.children.length) medallion.append(icon(row, "row-watermark"));
    rowContents.push(medallion);
    if (rowContents.length === 1) rowContents.push(node("span", "empty-row", droppable ? t("Выложить сюда") : t(ROW_NAMES[row])));
    reconcileChildren(cards, rowContents);
    const special = result.querySelector(".row-special") || node("div");
    special.className = `row-special ${slotMove ? "slot-droppable" : ""}`;
    special.onclick = null; special.onkeydown = null;
    special.removeAttribute("tabindex"); special.removeAttribute("role"); special.removeAttribute("aria-label");
    const specials = [];
    if (slotMove) {
      special.tabIndex = 0; special.setAttribute("role", "button");
      special.setAttribute("aria-label", t("Установить штандарт: {0}", t(ROW_NAMES[row])));
      special.onclick = event => { event.stopPropagation(); send(slotMove); };
      special.onkeydown = event => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); event.stopPropagation(); send(slotMove); }
      };
    }
    for (const card of player.specials.filter((item) => item.row === row)) specials.push(cardNode(card, {small: true, faction}));
    if (player.leader_horn.includes(row) && !specials.length) {
      const standard = cardNode(definitions.get("horn"), {small: true, faction: factionKey(player.leader), onClick: () => {
        const content = node("div");
        content.append(node("p", "eyebrow", factionInfo(player.leader).leader), node("h2", "", catalog.leaders[player.leader].name), node("p", "", catalog.leaders[player.leader].description));
        showInfo(content);
      }});
      standard.classList.add("leader-standard"); standard.dataset.source = "leader";
      standard.dataset.tooltip = `${catalog.leaders[player.leader].name}: ${catalog.leaders[player.leader].description}`;
      standard.setAttribute("aria-label", standard.dataset.tooltip);
      specials.push(standard);
    }
    if (!specials.length) specials.push(icon("banner", "empty-slot"));
    reconcileChildren(special, specials);
    reconcileChildren(result, [label, special, cards]);
    return result;
  }
  function closeChoice() {
    endBoardView();
    if ($("choice-dialog").open) $("choice-dialog").close();
  }
  function renderChoices() {
    const game = state.game;
    if (!game.pending || game.pending.actor !== state.me || game.phase !== "playing") return closeChoice();
    if (viewingBoardDuringChoice) return;
    const moves = usableMoves().filter((move) => move.type === "choose");
    const levy = game.pending.kind === "levy";
    const custom = Array.isArray(game.pending.cards);
    const ownDiscard = custom ? game.pending.cards : game.players[levy ? 1 - state.me : state.me].discard;
    document.querySelector("#choice-dialog .eyebrow").textContent = levy ? t("Посмертная повинность") : game.pending.source === "Одухотворение" ? t("Одухотворение") : t(factionKey(game.players[state.me].leader) === "udul" ? "Возрождение" : "Способность Лекаря");
    document.querySelector("#choice-dialog h2").textContent = levy ? t("Забрать отряд в руку") : t("Вернуть отряд на поле");
    document.querySelector("#choice-dialog .muted").textContent = levy ? t("Выберите обычный отряд из отбоя соперника.") : t("Выберите отряд из сброса. Для подвижного отряда также выберите линию.");
    if (custom) {
      document.querySelector("#choice-dialog .eyebrow").textContent = t(game.pending.source);
      document.querySelector("#choice-dialog h2").textContent = t({weather: "Выберите погодную карту", sacrifice: "Выберите карту для сброса", necromancy: "Вернуть отряд на поле", horn: "Выберите линию для командного рога", draw: "Возьмите карту из колоды"}[game.pending.kind]);
      document.querySelector("#choice-dialog .muted").textContent = t("Осталось выбрать: {0}", game.pending.remaining);
    }
    const ids = [...new Set(moves.map((move) => move.card_id))];
    $("choice-cards").replaceChildren(...ids.map((id) => {
      const card = ownDiscard.find((item) => item.id === id), item = node("div", "choice-item");
      const choices = moves.filter((move) => move.card_id === id);
      item.append(cardNode(card, {onClick: () => { if (choices.length === 1) send(choices[0]); }}));
      for (const move of choices) {
        const choose = button(custom ? (move.row ? t(ROW_NAMES[move.row]) : t("Выбрать")) : levy ? t("Забрать в руку") : t("Вернуть: {0}", t(ROW_NAMES[move.row])), () => send(move), "primary");
        choose.dataset.choiceId = id; choose.dataset.choiceRow = move.row; item.append(choose);
      }
      return item;
    }));
    if (!ids.length) $("choice-cards").append(node("p", "muted", pendingVersion !== null ? t("Сервер применяет выбор…") : t("Дождитесь соединения с сервером.")));
    if (!$("choice-dialog").open) $("choice-dialog").showModal();
  }

  const matchmakingPath = "/api/matchmaking";
  let matchSearch = null;

  function disableEntry(disabled) {
    $("landing-history").disabled = !profile;
    $("dashboard-decks").disabled = disabled || !!matchSearch;
    $("tutorial-offer-start").disabled = $("tutorial-button").disabled = $("create-room").disabled = $("join-room").disabled = $("play-bot").disabled = disabled || !!matchSearch;
    $("player-name").disabled = !!matchSearch;
    $("find-match").disabled = disabled || !!matchSearch?.cancelling;
    if (!navigator.onLine) {
      $("find-match").disabled = $("create-room").disabled = $("join-room").disabled = true;
      $("play-bot").disabled ||= !window.FrontiersOffline.ready;
      $("tutorial-button").disabled ||= !window.FrontiersOffline.ready;
    }
  }

  window.addEventListener("frontiers:offline-state", () => { if (!navigator.onLine && matchSearch) closeMatchSearch(); disableEntry(busy || !profile); });
  function renderMatchSearch() {
    $("find-match").textContent = t(matchSearch ? "Отменить поиск" : "Найти соперника");
    const message = $("matchmaking-status");
    message.hidden = !matchSearch;
    message.textContent = matchSearch ? t(matchSearch.message) : "";
  }

  function closeMatchSearch() {
    clearTimeout(matchSearch?.timer);
    matchSearch = null;
    disableEntry(false);
    renderMatchSearch();
  }

  function applyMatchSearch(task, result) {
    if (result.status === "matched") {
      closeMatchSearch();
      writeStorage("frontiers.name", task.name);
      dirtyDeck = false;
      receive(result.room);
      connect(result.room.code);
    } else if (result.status === "waiting") {
      task.message = result.scope === "all" ? "Ищем соперника на обеих платформах…"
        : result.platform === "telegram" ? "Ищем соперника в Telegram…" : "Ищем соперника на сайте…";
      renderMatchSearch();
      task.timer = setTimeout(() => pollMatchSearch(task), 2000);
    } else {
      closeMatchSearch();
      toast(t("Поиск завершён. Запустите его снова."));
    }
  }

  async function pollMatchSearch(task, body) {
    if (task !== matchSearch || task.cancelling) return;
    const pending = api(matchmakingPath, body, AbortSignal.timeout(6000));
    task.pending = pending;
    try {
      const result = await pending;
      if (!task.cancelling && task === matchSearch) applyMatchSearch(task, result);
    } catch (error) {
      if (task.cancelling || task !== matchSearch) return;
      if (body !== undefined || (error.status && error.status < 500)) {
        closeMatchSearch();
        toast(error.status ? error.message : t("Не удалось связаться с сервером поиска."));
      } else {
        task.message = "Связь прервалась. Повторяем запрос…";
        renderMatchSearch();
        task.timer = setTimeout(() => pollMatchSearch(task), 2000);
      }
    } finally {
      if (task.pending === pending) task.pending = null;
    }
  }

  async function cancelMatchSearch(task) {
    task.cancelling = true;
    clearTimeout(task.timer);
    disableEntry(false);
    try {
      await task.pending?.catch(() => {});
      const result = await api(`${matchmakingPath}/cancel`, {}, AbortSignal.timeout(6000));
      if (result.status === "matched") applyMatchSearch(task, result);
      else closeMatchSearch();
    } catch (error) {
      task.cancelling = false;
      disableEntry(false);
      toast(t("Не удалось отменить поиск. Проверьте соединение."));
      pollMatchSearch(task);
    }
  }

  function beginDeckTutorial() {
    if (busy || matchSearch || state) return;
    $("rules-dialog").close(); $("tutorial-offer-dialog").close();
    disconnect();
    const info = catalog.factions.burgundy;
    const preset = Object.values(catalog.decks).find(item => item.faction === "burgundy");
    const seats = [t("Вы"), t("Соперник")].map(name => ({name, leader: info.default_leader,
      faction: "burgundy", ready: false, online: true}));
    tutorial.startDeck();
    deckFilter = "all"; $("collection-filter").value = "all";
    connected = true;
    status("Локальное обучение", "online");
    receive({code: "Обучение", me: 0, revision: 0, my_leader: info.default_leader,
      my_deck: [...preset.cards], seats, game: null, tutorial_deck: true});
  }
  function prepareTutorial() {
    if (busy || matchSearch || (state && !state.tutorial && !state.tutorial_deck)) return null;
    busy = true; disableEntry(true);
    return (async () => {
      let timeout;
      try {
        if (!localWorker) { disconnect(); openLocalWorker(); }
        const worker = localWorker;
        timeout = setTimeout(() => {
          if (localWorker === worker) disconnect();
        }, 90000);
        return await localRequest({type: "tutorial-list"});
      } catch (error) {
        if (!state?.tutorial) disconnect();
        throw error;
      } finally {
        clearTimeout(timeout); busy = false; disableEntry(false);
      }
    })();
  }
  async function startTutorial(lesson) {
    if (busy || !localWorker) return;
    busy = true;
    const worker = localWorker;
    try {
      const next = await localRequest({type: "tutorial-start", lesson, name: t("Вы"), opponent: t("Соперник")});
      if (localWorker !== worker) return;
      connected = true; pendingVersion = null;
      closeChoice(); closeMulligan(); closeLeaderPreview();
      history.replaceState(null, "", gameHomePath());
      status("Локальное обучение", "online");
      receive(next);
    } finally {
      busy = false; disableEntry(false); render();
    }
  }

  async function enterRoom(join, local = false, duel = null) {
    if (!local && !navigator.onLine) return toast(t("Для сетевой игры нужен интернет."));
    if (busy || matchSearch || !$("entry-form").reportValidity()) return;
    const name = $("player-name").value.normalize("NFC").trim();
    if (name.length > 32 || /[<>\\\p{C}]/u.test(name)) { toast(t("Проверьте введённые данные.")); return; }
    const code = $("room-code").value.trim().toUpperCase();
    if (join && code.length !== 8) return toast(t("Введите восьмизначный код комнаты."));
    busy = true; disableEntry(true);
    const launch = local ? {cancelled: false} : null;
    let loadingTimeout;
    if (local) {
      botLaunch = launch;
      $("bot-setup-options").hidden = true;
      $("bot-setup-start").hidden = true;
      $("bot-loading").hidden = false;
      $("bot-loading-stage").textContent = t(BOT_LOADING_STAGES.runtime);
    }
    try {
      let next;
      if (local) {
        disconnect();
        status("Загружаем движок для игры с ботом…");
        openLocalWorker();
        const difficulty = document.querySelector('input[name="bot-difficulty"]:checked').value;
        writeStorage("frontiers.bot-difficulty", difficulty);
        loadingTimeout = setTimeout(() => {
          if (botLaunch !== launch) return;
          if (localReply) localReply.reject(new Error(t("Загрузка заняла слишком много времени. Повторите попытку.")));
          localReply = null;
          disconnect();
        }, 90000);
        next = await localRequest({type: "create", name, difficulty});
        $("bot-setup-dialog").close();
        history.replaceState(null, "", gameHomePath());
        connected = true;
        status("Локальная игра", "online");
      } else {
        next = duel ? await api("/api/account/duels", {username: duel})
          : await api(join ? `/api/rooms/${encodeURIComponent(code)}/join` : "/api/rooms", {name});
      }
      writeStorage("frontiers.name", name); dirtyDeck = false; receive(next);
      if (!local) connect(next.code);
    } catch (error) {
      if (local) { disconnect(); status("Карточная дуэль для двоих"); }
      if (!launch?.cancelled) toast(error.message);
    } finally {
      clearTimeout(loadingTimeout);
      if (local) { botLaunch = null; $("bot-setup-dialog").close(); }
      busy = false; disableEntry(false); render();
    }
  }

  function requestEntry(action) {
    if (!profile || busy || matchSearch || state) return;
    if (!profile.history().length) {
      if ($("tutorial-offer-dialog").open) return;
      pendingEntry = action;
      $("tutorial-offer-dialog").showModal();
    } else action();
  }
  $("entry-form").addEventListener("submit", event => { event.preventDefault(); requestEntry(() => enterRoom(false)); });
  $("join-room").addEventListener("click", () => enterRoom(true));
  $("play-bot").addEventListener("click", () => requestEntry(openBotSetup));
  function openBotSetup() {
    if (busy || matchSearch || !$("entry-form").reportValidity()) return;
    const saved = readStorage("frontiers.bot-difficulty");
    const difficulty = ["easy", "normal", "hard"].includes(saved) ? saved : "normal";
    document.querySelector(`input[name="bot-difficulty"][value="${difficulty}"]`).checked = true;
    $("bot-setup-options").hidden = false;
    $("bot-setup-start").hidden = false;
    $("bot-loading").hidden = true;
    $("bot-setup-dialog").showModal();
  }
  function cancelBotSetup() {
    if (botLaunch) { botLaunch.cancelled = true; disconnect(); }
    $("bot-setup-dialog").close();
  }
  $("bot-setup-cancel").addEventListener("click", cancelBotSetup);
  $("bot-setup-dialog").addEventListener("cancel", event => { event.preventDefault(); cancelBotSetup(); });
  $("bot-setup-start").addEventListener("click", () => enterRoom(false, true));
  $("find-match").addEventListener("click", () => {
    if (matchSearch) return cancelMatchSearch(matchSearch);
    requestEntry(startMatchSearch);
  });
  function startMatchSearch() {
    if (!navigator.onLine) return toast(t("Для сетевой игры нужен интернет."));
    if (busy || state || !$("entry-form").reportValidity()) return;
    const name = $("player-name").value.normalize("NFC").trim();
    if (name.length > 32 || /[<>\\\p{C}]/u.test(name)) { toast(t("Проверьте введённые данные.")); return; }
    matchSearch = {name, message: "Ищем соперника…"};
    disableEntry(false);
    renderMatchSearch();
    pollMatchSearch(matchSearch, {name});
  }
  window.addEventListener("frontiers:decks-updated", () => {
    if ((editingDeck || (state && !state.game)) && !busy) renderLobby();
  });
  window.addEventListener("frontiers:account-updated", () => {
    renderDashboard();
    renderLobbyRating();
  });
  function refreshLanguage() {
    window.FrontiersAccounts.localize();
    window.FrontiersRoomCounter.localize();
    refreshSocial(true);
    audio.syncControls();
    status(connectionText, connectionMode);
    syncFullscreen();
    renderMatchSearch();
    if (catalogSource) localizeCatalog();
    if (tutorial?.dialog.open) tutorial.renderLoading();
    resultSignature = "";
    clearAnnouncements();
    render();
  }
  $("language-button").addEventListener("click", () => {
    if (window.FrontiersNavigation.articleActive) return;
    i18n.toggle();
    refreshLanguage();
    window.FrontiersNavigation.syncLocation();
  });
  window.addEventListener("frontiers:resume-game", refreshLanguage);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") scheduleScorchFrame();
    else {
      cancelAnimationFrame(scorchFrame); scorchFrame = null; scorchTick = null;
      scorchFire.clear();
    }
  });
  $("room-code").addEventListener("input", () => { $("room-code").value = $("room-code").value.toUpperCase().replace(/[^A-Z2-9]/g, ""); });
  $("leader-select").addEventListener("change", () => {
    if (state?.tutorial_deck && !tutorial.allowDeckAction("leader")) return renderLobby();
    const before = leader;
    leader = $("leader-select").value; deckChanged();
    if (state?.tutorial_deck) tutorial.deckAction("leader", {before, after: leader});
  });
  $("faction-select").addEventListener("change", () => {
    if (state?.tutorial_deck && !tutorial.allowDeckAction("faction")) return renderLobby();
    const before = factionKey();
    const faction = $("faction-select").value;
    leader = catalog.factions[faction].default_leader;
    deck = [...Object.values(catalog.decks).find(item => item.faction === faction).cards];
    activeSavedDeck = null;
    const draft = state?.tutorial_deck ? null : profile.draft(faction);
    if (draft) { leader = draft.leader; deck = [...draft.cards]; }
    deckChanged();
    if (state?.tutorial_deck) tutorial.deckAction("faction", {before, after: factionKey()});
  });
  $("deck-preset").addEventListener("change", () => {
    const saved = profile.decks().find(item => `saved:${item.id}` === $("deck-preset").value);
    if (saved) return loadSavedDeck(saved);
    const preset = catalog.decks[$("deck-preset").value];
    if (preset) { deck = [...preset.cards]; activeSavedDeck = null; deckChanged(); }
  });
  $("landing-history").addEventListener("click", () => { if (profile) showMatchHistory(); });
  $("leaderboard-button").addEventListener("click", showLeaderboard);
  $("dashboard-decks").addEventListener("click", openDeckEditor);
  $("social-notice").addEventListener("click", showFriends);
  $("dashboard-friends").addEventListener("click", showFriends);
  $("dashboard-player-name").addEventListener("click", () => showPlayerProfile(window.FrontiersAccounts.user.username, "dashboard"));
  $("dashboard-achievements").addEventListener("click", showAchievements);
  $("match-history").addEventListener("click", showMatchHistory);
  $("saved-decks").addEventListener("click", showSavedDecks);
  $("collection-filter").addEventListener("change", renderLobby);
  $("ready-button").addEventListener("click", async () => {
    if (busy || !state) return;
    if (state.tutorial_deck) {
      if (tutorial.deckTour?.step === 5) tutorial.deckContinue();
      return;
    }
    busy = true; renderLobby();
    locally(() => profile.saveDraft(currentDeck()));
    const worker = localWorker;
    try {
      const next = worker ? await localRequest({type: "ready", leader, deck})
        : await api(`/api/rooms/${state.code}/ready`, {leader, deck, ready: !state.seats[state.me].ready});
      // WebSocket may have delivered the ready update before the HTTP response.
      // Presence changes still arrive over WebSocket at the same revision.
      busy = false;
      if (state && localWorker === worker && state.code === next.code &&
          (worker || next.revision > state.revision)) receive(next);
      else render();
    }
    catch (error) { busy = false; toast(error.message); render(); }
  });
  $("mulligan-button").addEventListener("click", () => {
    const mine = state?.game?.players[state.me];
    const move = {type: "mulligan", card_ids: [...swaps]};
    if (mine?.can_choose_starter) {
      if (starterChoice === null) return renderMulligan();
      move.starter = starterChoice;
    }
    send(move);
  });
  for (const [id, own] of [["starter-me", true], ["starter-opponent", false]]) {
    $(id).addEventListener("click", () => {
      if (!connected || pendingVersion !== null || !state?.game?.players[state.me].can_choose_starter) return;
      starterChoice = own ? state.me : 1 - state.me;
      renderMulligan();
    });
  }
  $("starter-change").addEventListener("click", () => { starterChoice = null; renderMulligan(); });
  $("starter-home").addEventListener("click", () => $("leave-view").click());
  $("starter-dialog").addEventListener("cancel", event => event.preventDefault());
  $("mulligan-select").addEventListener("click", () => toggleMulligan(mulliganIndex));
  $("mulligan-prev").addEventListener("click", () => focusMulligan(mulliganIndex - 1));
  $("mulligan-next").addEventListener("click", () => focusMulligan(mulliganIndex + 1));
  $("mulligan-concede").addEventListener("click", () => $("concede-button").click());
  $("mulligan-home").addEventListener("click", () => $("leave-view").click());
  $("mulligan-dialog").addEventListener("cancel", event => event.preventDefault());
  $("result-dialog").addEventListener("cancel", event => { event.preventDefault(); minimizeResult(); });
  $("result-minimize").addEventListener("click", minimizeResult);
  $("result-continue").addEventListener("click", dismissResult);
  $("result-home").addEventListener("click", () => $("leave-view").click());
  document.addEventListener("keydown", event => {
    if (!$("mulligan-dialog").open) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      focusMulligan(mulliganIndex + (event.key === "ArrowLeft" ? -1 : 1), true);
    }
  });
  $("leader-button").addEventListener("click", () => openLeaderPreview(state?.me));
  $("enemy-leader").addEventListener("click", () => openLeaderPreview(1 - state?.me));
  $("lobby-leader").addEventListener("click", () => showLeaderInfo(leader));
  $("choice-view-board").addEventListener("click", viewBoard);
  $("board-return").addEventListener("click", () => {
    if (!viewingBoardDuringChoice) return;
    endBoardView();
    renderChoices();
  });
  $("leader-cancel").addEventListener("click", closeLeaderPreview);
  $("leader-dialog").addEventListener("cancel", event => { event.preventDefault(); closeLeaderPreview(); });
  $("leader-apply").addEventListener("click", () => {
    if (!leaderPreview || leaderPreview.side !== state?.me) return;
    const move = usableMoves().find(move => move.type === "leader" && (leaderPreview.key !== "skone_horn" || move.row === leaderPreview.row));
    if (!move) return;
    closeLeaderPreview(); send(move);
  });
  $("pass-button").addEventListener("click", () => send({type: "pass"}));
  $("concede-button").addEventListener("click", () => { if (confirm(t("Сдаться в этом матче?"))) send({type: "concede"}); });
  $("copy-invite").addEventListener("click", async () => {
    const invite = `${window.FrontiersCoordinatorOrigin || location.origin}${i18n.homePath()}?room=${state.code}`;
    try { await navigator.clipboard.writeText(invite); toast(t("Приглашение скопировано.")); }
    catch { const content = node("div"); content.append(node("h2", "", t("Приглашение другу"))); const input = node("input"); input.value = invite; input.readOnly = true; content.append(input); showInfo(content); input.select(); }
  });
  $("leave-view").addEventListener("click", () => {
    disconnect(); state = null; editingDeck = false; selected = null; swaps.clear(); dirtyDeck = false;
    try { localStorage.removeItem("frontiers.room"); } catch {}
    history.replaceState(null, "", gameHomePath()); closeChoice(); status("Карточная дуэль для двоих"); render(); refreshSocial(true);
  });
  $("journal-button").addEventListener("click", () => {
    const content = node("div"); content.append(node("p", "eyebrow", t("Хроника дуэли")), node("h2", "", t("События матча")));
    const log = node("ol", "event-log"); log.id = "event-log";
    const events = state.game.event_messages?.map(event => t(event.template,
      ...event.args.map((argument, index) => event.translate.includes(index) ? t(argument) : argument))) ?? state.game.events;
    log.append(...[...events].reverse().map(event => node("li", "", event)));
    content.append(log); showInfo(content);
  });
  function openDiscard(side) {
    if (!state?.game) return;
    const content = node("div");
    content.append(node("h2", "", side === state.me ? t("Ваш сброс") : t("Сброс соперника")));
    const list = node("div", "choice-cards");
    list.dataset.discardSide = side;
    renderDiscardCards(list, side);
    content.append(list); showInfo(content);
  }
  for (const [id, own] of [["own-discard", true], ["enemy-discard", false]]) {
    $(id).addEventListener("click", () => openDiscard(own ? state.me : 1 - state.me));
  }
  $("close-info").addEventListener("click", () => $("info-dialog").close());
  dismissOutside($("info-dialog"), $("info-dialog"), () => $("info-dialog").close());
  dismissOutside($("leader-dialog"), document.querySelector(".leader-confirmation"), closeLeaderPreview);
  $("choice-dialog").addEventListener("cancel", (event) => event.preventDefault());
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && selected) { selected = null; if (state?.game) renderGame(); } });
  $("rules-close").addEventListener("click", () => $("rules-dialog").close());
  dismissOutside($("rules-dialog"), $("rules-dialog"), () => $("rules-dialog").close());
  $("tutorial-offer-later").addEventListener("click", () => {
    const action = pendingEntry; pendingEntry = null;
    $("tutorial-offer-dialog").close(); action?.();
  });
  $("tutorial-offer-dialog").addEventListener("cancel", () => { pendingEntry = null; });
  $("tutorial-offer-start").addEventListener("click", () => { pendingEntry = null; beginDeckTutorial(); });
  $("rules-button").addEventListener("click", () => {
    const list = $("rules-list"); list.replaceChildren();
    for (const text of [t("Выберите фракцию, способность лидера и соберите колоду. Нажмите «Готов к матчу»."),
      t("Начальная рука — 10 карт на весь матч. До первого хода можно заменить две карты. Способность фракции может изменить эти условия."),
      t("Игроки ходят по очереди: разыгрывают одну карту, используют лидера или пасуют."),
      t("Пас действует до конца раунда. Когда оба спасовали, побеждает игрок с большей суммарной силой. При равной силе — ничья."),
      t("Поражение в раунде отнимает один из двух жетонов. Ничья отнимает жетон у обоих. Если жетоны закончились у обоих — ничья в матче."),
      t("Герои невосприимчивы к особым картам и умениям. Погода действует на обе стороны."),
      t("После конца раунда поле очищается.")])
      list.append(node("li", "", text));
    $("rules-dialog").showModal();
  });
  $("support-button").addEventListener("click", () => {
    const content = node("div", "support-copy");
    content.append(node("h2", "", t("Поддержать проект")), node("p", "", t("Если вам понравилась игра, можно скинуть донат на оплату сервера и еду для разработчика. Спасибо за поддержку!")));
    const contact = node("p", "", t("Связаться с разработчиком: "));
    const telegram = node("a", "", "Tg @Nuber3000");
    telegram.href = "https://t.me/Nuber3000"; telegram.target = "_blank"; telegram.rel = "noopener noreferrer";
    contact.append(telegram); content.append(contact);
    const details = node("dl", "support-details");
    for (const [label, value] of [
      [t("Карта"), "2202202178558304"],
      ["Bitcoin", "bc1qjp8u5zvx862zsgqnas6tftphzn7s5caevry2hq"],
      ["BNB Smart Chain", "0x53f30C940DCe5D1cB28797a84310dbBf1bDFf85D"],
      ["Ethereum", "0x53f30C940DCe5D1cB28797a84310dbBf1bDFf85D"],
      ["TON", "UQDtdSRivWDlOhPkTa8GnyffHBA8ZhC4wrN2RzvTT9rFZ7G2"],
      ["TRON", "TSTZpP1Rwae2XYNefo6qCGXyuj9GPSHRYx"],
      ["Solana", "AxUMRZwtAHF4nvVr9wKYoLRk6w5wV37ir3wP3hxsVWjS"],
    ]) {
      const row = node("div", "support-detail"), address = node("dd");
      address.append(node("code", "", value));
      const copy = button(t("Копировать"), async () => {
        let copied = false;
        try { await navigator.clipboard.writeText(value); copied = true; } catch {}
        if (!copied) {
          const field = node("textarea"); field.value = value; field.readOnly = true;
          field.style.cssText = "position:fixed;top:0;left:0;opacity:0;font-size:16px";
          // Поле внутри dialog остаётся доступным и при открытом модальном окне.
          content.append(field); field.focus({preventScroll: true}); field.select();
          copied = document.execCommand("copy"); field.remove(); copy.focus({preventScroll: true});
        }
        if (copied) { copy.textContent = t("Скопировано"); toast(t("{0}: реквизиты скопированы.", label)); }
        else { const selection = getSelection(), range = document.createRange(); range.selectNodeContents(address); selection.removeAllRanges(); selection.addRange(range); toast(t("Реквизиты выделены. Скопируйте их вручную.")); }
      });
      copy.setAttribute("aria-label", t("Копировать: {0}", label));
      row.append(node("dt", "", label), address, copy); details.append(row);
    }
    content.append(details); showInfo(content);
  });

  function localizeCatalog() {
    catalog = i18n.catalog(catalogSource);
    definitions = new Map(catalog.cards.map(card => [card.key, card]));
    $("faction-select").replaceChildren(...Object.entries(catalog.factions).filter(([, info]) => info.playable).map(([key, info]) => {
      const option = node("option", "", info.name); option.value = key; return option;
    }));
    delete $("leader-select").dataset.faction;
    renderLandingBacks();
  }

  async function boot() {
    syncFullscreen();
    new ResizeObserver(syncTableCardProportions).observe($("hand"));
    document.querySelector(".leader-portrait .card-art").replaceWith(leaderPortrait());
    disableEntry(true);
    $("player-name").value = readStorage("frontiers.name") || "";
    const invite = new URLSearchParams(location.search).get("room");
    $("room-code").value = (invite || "").toUpperCase();
    try {
      if (window.FrontiersTelegram) {
        let identity;
        try { identity = await window.FrontiersTelegram.ready; }
        catch (error) { toast(t(error.message)); return; }
        if (!$("player-name").value) $("player-name").value = identity.name;
      }
      await window.FrontiersOffline.init(showInfo, toast);
      if (navigator.onLine) { try { await api("/api/session", undefined, AbortSignal.timeout(4000)); } catch (error) { if (error.status) throw error; } }
      catalogSource = await api("/api/catalog");
      profile = await window.FrontiersAccounts.attach(new window.FrontiersProfile(catalogSource), api, showInfo, toast, catalogSource);
      await window.FrontiersAccounts.importLink(profile);
      const user = window.FrontiersAccounts.user;
      if (user) refreshSocial();
      if (user && !$("player-name").value) $("player-name").value = user.username;
      localizeCatalog();
      tutorial = new window.FrontiersTutorial({begin: beginDeckTutorial, prepare: prepareTutorial, start: startTutorial,
        cancel: () => { if (!state?.tutorial) disconnect(); if (state?.tutorial_deck) tutorial.renderDeck(); }, exit: () => $("leave-view").click()});
      $("tutorial-button").disabled = false;
      disableEntry(false);
      render();
      const code = (invite || readStorage("frontiers.room") || "").toUpperCase();
      if (code && navigator.onLine) {
        try { const saved = await api(`/api/rooms/${encodeURIComponent(code)}`); receive(saved); connect(saved.code); }
        catch (error) { if (error.status !== 403) toast(error.message); }
      }
      if (!state && !busy && !matchSearch) window.FrontiersAccounts.offerOnEntry();
    } catch { toast(t("Не удалось загрузить карты. Проверьте соединение и обновите страницу.")); }
  }
  boot();
})();
