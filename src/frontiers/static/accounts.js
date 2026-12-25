"use strict";
window.FrontiersAccounts = (() => {
  let user = null, call, open, notify, local, catalog, syncStore = null;
  const results = new Set();
  let historyRequest = null, historyStore = null, legacyMigrated = false;
  let authEvents = null;
  let telegramRequired = false;
  function closeAuth() { document.getElementById("account-auth-dialog").close(); }
  function chooseGuest() {
    closeAuth();
    if (!document.getElementById("landing").hidden) document.getElementById("player-name").focus();
  }
  const authDialog = document.getElementById("account-auth-dialog");
  document.getElementById("account-auth-close").addEventListener("click", closeAuth);
  authDialog.addEventListener("cancel", event => { event.preventDefault(); closeAuth(); });
  authDialog.addEventListener("close", () => {
    authEvents?.abort();
    for (const input of authDialog.querySelectorAll('input[type="password"]')) input.value = "";
  });
  authDialog.addEventListener("click", event => {
    if (event.target !== authDialog) return;
    const bounds = authDialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) closeAuth();
  });
  function offerOnEntry() {
    if (user || !navigator.onLine || document.getElementById("landing").hidden
        || new URLSearchParams(location.search).has("room") || document.querySelector("dialog[open]")) return;
    authForm("login");
  }
  const en = () => document.documentElement.lang === "en";
  const tr = (ru, english) => en() ? english : ru;
  function el(tag, text, className = "") {
    const element = document.createElement(tag); element.textContent = text; element.className = className; return element;
  }
  function label(value) {
    value = value.normalize("NFC").trim();
    if (!value || value.length > 40 || /[<>\\\p{C}]/u.test(value)) throw new Error(tr("Введите название без HTML и управляющих символов (до 40 знаков).", "Enter a name without HTML or control characters (up to 40 characters)."));
    return value;
  }
  function action(text, handler, className = "") {
    const button = el("button", text, className); button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await handler(); } catch (error) { notify(error.message); }
      finally { button.disabled = false; }
    }); return button;
  }
  function payload(name, item) {
    if (!local.validateDeck(item)) throw new Error(tr("Эта колода содержит недоступные карты.", "This deck contains unavailable cards."));
    return {name: label(name), faction: item.faction, leader: item.leader, cards: [...item.cards]};
  }
  async function save(name, item, id = null) {
    const checked = payload(name, item);
    return syncStore.saveDeck(checked.name, checked, id);
  }
  async function refresh() {
    if (navigator.onLine) {
      try {
        const current = (await call("/api/account", undefined, AbortSignal.timeout(4000))).user;
        if (current?.id !== user?.id) { await window.FrontiersDeckSync.remember(current); location.reload(); return; }
        user = current; await window.FrontiersDeckSync.remember(user);
      } catch (error) { if (error.status && error.status < 500) throw error; }
    }
    renderAccountButton();
    window.dispatchEvent(new Event("frontiers:account-updated"));
  }
  function emitHistory() { window.dispatchEvent(new Event("frontiers:history-updated")); }
  function refreshHistory(fresh = false) {
    if (!user || !historyStore || !navigator.onLine) return Promise.resolve();
    if (historyRequest) return fresh ? historyRequest.catch(() => {}).then(() => refreshHistory()) : historyRequest;
    const owner = user.id;
    historyRequest = (async () => {
      // Allow the initial account read plus up to ten upload batches.
      for (let batch = 0; batch <= 10; batch++) {
        const entries = historyStore.batch();
        const reply = await call("/api/account/match-history",
          entries.length ? {owner, entries} : undefined, AbortSignal.timeout(4000));
        if (user?.id !== owner || reply.account_id !== owner) return;
        historyStore.merge(reply.results, entries);
        if (!legacyMigrated) {
          await historyStore.migrateLegacy();
          legacyMigrated = true;
        }
        if (!historyStore.pendingCount()) break;
      }
    })().finally(() => { historyRequest = null; emitHistory(); });
    return historyRequest;
  }
  function syncLabel() {
    if (!user || !syncStore) return "";
    const status = syncStore.status();
    if (status.error?.status === 401 || status.error?.status === 409) return tr("Колоды сохранены на устройстве. Войдите в тот же аккаунт, чтобы отправить изменения.", "Decks are saved on this device. Sign in to the same account to upload changes.");
    if (status.pending) return tr(`Сохранено на устройстве. Ожидают синхронизации: ${status.pending}.`, `Saved on this device. Pending changes: ${status.pending}.`);
    if (navigator.onLine && status.error) return tr("Локальная копия доступна. Не удалось проверить изменения на сервере; повторим подключение автоматически.", "Your local copy is available. Could not check server changes; we will retry automatically.");
    if (navigator.onLine && !status.lastSync) return tr("Проверяем колоды на сервере…", "Checking server decks…");
    return navigator.onLine ? tr("Колоды сохранены на устройстве и на сервере.", "Decks are saved on this device and on the server.") : tr("Локальная копия колод доступна без интернета.", "Your local deck copy is available offline.");
  }
  window.addEventListener("frontiers:decks-updated", () => {
    for (const element of document.querySelectorAll(".deck-sync-status")) element.textContent = syncLabel();
  });
  function renderAccountButton() {
    const control = document.getElementById("account-control");
    if (!control) return;
    const login = action(user ? `${user.username} · ${user.rating}` : tr("Войти", "Sign in"), show);
    login.id = "account-button"; login.disabled = !user && !navigator.onLine;
    login.setAttribute("aria-haspopup", "dialog");
    control.replaceChildren(login);
  }
  function authForm(mode) {
    authEvents?.abort(); authEvents = new AbortController();
    const {signal} = authEvents;
    const registering = mode === "register";
    const section = el("section", "", "profile-dialog account-dialog"), form = el("form", "", "account-form");
    section.dataset.authMode = mode; form.id = "account-" + mode + "-form";
    const heading = el("h2", registering ? tr("Создать аккаунт", "Create account") : tr("Вход в аккаунт", "Sign in"));
    heading.id = "account-auth-title"; section.append(heading);
    const username = el("input", ""), password = el("input", ""), confirmation = el("input", "");
    signal.addEventListener("abort", () => { password.value = confirmation.value = ""; });
    username.id = "account-username"; username.name = "username"; username.autocomplete = "username";
    username.minLength = 3; username.maxLength = 24; username.pattern = "[A-Za-z0-9_]+"; username.required = true;
    password.id = "account-password"; password.name = "password"; password.type = "password";
    password.autocomplete = registering ? "new-password" : "current-password";
    password.minLength = 8; password.maxLength = registering ? 20 : 128; password.required = true;
    const fields = [[username, tr("Логин: 3–24 латинских буквы, цифры или _", "Username: 3–24 letters, numbers or _")],
      [password, registering ? tr("Пароль: 8–20 символов", "Password: 8–20 characters") : tr("Пароль", "Password")]];
    if (registering) {
      if (telegramRequired) section.append(el("p", tr("Для регистрации потребуется код из Telegram.", "You’ll need a Telegram code to register."), "muted"));
      confirmation.id = "account-confirm-password"; confirmation.name = "password-confirmation"; confirmation.type = "password";
      confirmation.autocomplete = "new-password"; confirmation.minLength = 8; confirmation.maxLength = 20; confirmation.required = true;
      fields.push([confirmation, tr("Повторите пароль", "Confirm password")]);
      const match = () => confirmation.setCustomValidity(confirmation.value && confirmation.value !== password.value ? tr("Пароли не совпадают.", "Passwords do not match.") : "");
      password.addEventListener("input", match); confirmation.addEventListener("input", match);
    }
    for (const [input, text] of fields) { const title = el("label", text); title.htmlFor = input.id; form.append(title, input); }
    const error = el("p", "", "account-form-error"); error.setAttribute("role", "alert"); error.hidden = true;
    const submit = el("button", registering ? tr("Создать аккаунт", "Create account") : tr("Войти", "Sign in"), "primary");
    submit.type = "submit"; submit.disabled = !navigator.onLine;
    const availability = () => { if (!form.getAttribute("aria-busy")) submit.disabled = !navigator.onLine; };
    window.addEventListener("online", availability, {signal}); window.addEventListener("offline", availability, {signal});
    form.append(error, submit);
    let code;
    function showVerification(url) {
      heading.textContent = tr("Код Telegram", "Telegram code");
      section.querySelectorAll("p.muted").forEach(note => note.remove());
      const link = el("a", tr("Открыть бота в Telegram ↗", "Open Telegram bot ↗"), "telegram-link");
      link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
      if (window.Telegram?.WebApp?.openTelegramLink) link.addEventListener("click", event => {
        event.preventDefault();
        window.Telegram.WebApp.openTelegramLink(url);
      });
      code = el("input", "");
      code.id = "telegram-code"; code.inputMode = "numeric"; code.autocomplete = "one-time-code";
      code.required = true; code.pattern = "[0-9]{8}"; code.maxLength = 8;
      const title = el("label", tr("Код из 8 цифр", "8-digit code")); title.htmlFor = code.id;
      const retry = action(tr("Запросить новый код", "Request a new code"), () => {
        if (submit.disabled) return;
        code.required = false; code.value = "";
        form.requestSubmit();
        code.required = true;
      }, "text-button");
      submit.textContent = tr("Создать аккаунт", "Create account");
      form.replaceChildren(el("p", tr(
        `Нажмите «Старт» в чате с ботом и введите здесь код для ${username.value}. Срок действия запроса — 5 минут.`,
        `Tap Start in the bot chat and enter the code for ${username.value} here. Your request expires in 5 minutes.`
      )), link, title, code, error, submit, retry);
      link.focus({preventScroll: true});
      authDialog.scrollTop = 0;
    }
    form.addEventListener("submit", async event => {
      event.preventDefault(); if (!form.reportValidity() || submit.disabled) return;
      submit.disabled = true; form.setAttribute("aria-busy", "true"); error.hidden = true;
      try {
        const body = {username: username.value, password: password.value};
        if (code?.value) body.telegram_code = code.value;
        const reply = await call("/api/account/" + mode, body, signal);
        if (signal.aborted) return;
        if (registering && reply.telegram_url) {
          showVerification(reply.telegram_url);
          return;
        }
        password.value = confirmation.value = ""; location.reload();
      } catch (failure) { error.textContent = window.FrontiersI18n.errorText(failure.message); error.hidden = false; }
      finally { form.removeAttribute("aria-busy"); submit.disabled = !navigator.onLine; }
    });
    section.append(form, action(registering ? tr("Уже есть аккаунт? Войти", "Already have an account? Sign in") : tr("Нет аккаунта? Создать", "New here? Create an account"), () => authForm(registering ? "login" : "register"), "text-button"));
    if (registering) section.append(el("p", tr("Сохраните пароль в менеджере паролей. Восстановление по почте пока недоступно.", "Save your password in a password manager. Email recovery is not available yet."), "muted small"));
    section.append(action(tr("Играть без аккаунта", "Play as guest"), chooseGuest, "text-button account-auth-guest"));
    section.lastElementChild.id = "account-auth-guest";
    document.getElementById("account-auth-content").replaceChildren(section);
    document.getElementById("account-auth-close").setAttribute("aria-label", tr("Закрыть", "Close"));
    if (!authDialog.open) authDialog.showModal();
    username.focus();
  }
  async function show() {
    if (!user) { authForm("login"); return; }
    await refresh();
    if (!user) { authForm("login"); return; }
    const section = el("section", "", "profile-dialog account-dialog");
    section.append(el("h2", tr("Аккаунт", "Account")));
    section.append(el("h3", user.username), el("p", tr(`Рейтинг: ${user.rating} · Матчей: ${user.games}`, `Rating: ${user.rating} · Matches: ${user.games}`)),
      el("p", tr("Рейтинг меняется в поиске соперника, когда оба игрока вошли в аккаунты. Комнаты с друзьями и боты не влияют на рейтинг.", "Rating changes in matchmaking when both players are signed in. Private rooms and bots do not affect rating.")),
      el("p", tr("Колоды сохраняются на этом устройстве и синхронизируются с аккаунтом при подключении. Черновик и история остаются в браузере.", "Decks are saved on this device and sync to your account when connected. Drafts and history stay in this browser.")));
    section.append(el("p", syncLabel(), "deck-sync-status muted"));
    const migration = action(tr("Перенести колоды из браузера", "Copy browser decks to account"), async () => {
      const originals = local.decks(); let count = 0;
      for (const deck of originals) {
        if (syncStore.decks().some(other => JSON.stringify(payload(other.name, other)) === JSON.stringify(payload(deck.name, deck)))) continue;
        await save(deck.name, deck); count++;
      }
      notify(tr(`Перенесено колод: ${count}.`, `Decks copied: ${count}.`));
    });
    const change = action(tr("Изменить пароль", "Change password"), () => passwordForm());
    section.append(migration, change, action(tr("Выйти", "Sign out"), async () => { await call("/api/account/logout", {}); await window.FrontiersDeckSync.forget(); location.reload(); }));
    open(section);
  }
  function passwordForm() {
    const section = el("section", "", "profile-dialog account-dialog"), form = el("form", "", "account-form");
    section.append(el("h2", tr("Изменить пароль", "Change password")));
    const inputs = ["current-password", "new-password"].map((name, i) => {
      const title = el("label", i ? tr("Новый пароль (8–20 символов)", "New password (8–20 characters)") : tr("Текущий пароль", "Current password"));
      const input = el("input", ""); input.id = "account-" + name; title.htmlFor = input.id; input.type = "password"; input.autocomplete = name; input.minLength = 8; input.maxLength = i ? 20 : 128; input.required = true; form.append(title, input); return input;
    });
    const submit = el("button", tr("Сохранить", "Save"), "primary"); submit.type = "submit"; form.append(submit);
    form.addEventListener("submit", async event => {
      event.preventDefault(); if (!form.reportValidity()) return; submit.disabled = true;
      try { await call("/api/account/password", {current_password: inputs[0].value, new_password: inputs[1].value}); location.reload(); }
      catch (error) { notify(error.message); submit.disabled = false; }
    }); section.append(form); open(section);
  }
  async function share(deck) {
    if (!user) { show(); return; }
    if (!navigator.onLine) throw new Error(tr("Для обмена колодами нужен интернет.", "An internet connection is required to share decks."));
    await syncStore.sync();
    if (syncStore.status().pending || syncStore.status().error) throw new Error(tr("Дождитесь синхронизации колоды и повторите попытку.", "Wait for deck synchronization and try again."));
    const current = syncStore.decks().find(item => item.id === deck.id);
    if (!current || JSON.stringify(payload(current.name, current)) !== JSON.stringify(payload(deck.name, deck))) throw new Error(tr("Колода изменилась. Откройте её заново перед отправкой.", "The deck changed. Reopen it before sharing."));
    const result = await call(`/api/account/decks/${encodeURIComponent(deck.id)}/share`, {});
    const url = new URL(en() ? "/en/" : "/ru/", window.FrontiersCoordinatorOrigin || location.origin); url.searchParams.set("deck", result.code);
    const section = el("section", "", "profile-dialog account-dialog"), input = el("input", "");
    section.append(el("h2", tr("Поделиться колодой", "Share deck")), el("p", deck.name));
    input.value = url.href; input.readOnly = true; input.setAttribute("aria-label", tr("Ссылка на колоду", "Deck link"));
    section.append(input, action(tr("Копировать ссылку", "Copy link"), async () => {
      if (navigator.clipboard) { await navigator.clipboard.writeText(input.value); notify(tr("Ссылка скопирована.", "Link copied.")); }
      else { input.focus(); input.select(); }
    })); open(section);
  }
  async function importLink(profile) {
    const url = new URL(location.href), code = url.searchParams.get("deck"); if (!code) return;
    if (!/^[A-Za-z0-9_-]{24}$/.test(code)) { notify(tr("Некорректная ссылка на колоду.", "Invalid deck link.")); return; }
    try {
      const deck = await call("/api/shared-decks/" + encodeURIComponent(code));
      const section = el("section", "", "profile-dialog account-dialog");
      section.append(el("h2", tr("Добавить колоду", "Import deck")), el("h3", deck.name), el("p", tr(`Карт: ${deck.cards.length}. Колода будет добавлена в «Мои колоды».`, `Cards: ${deck.cards.length}. The deck will be added to My decks.`)));
      const translated = window.FrontiersI18n.catalog(catalog);
      section.append(el("p", translated.factions[deck.faction].name + " · " + translated.leaders[deck.leader].name));
      const details = el("details", ""), list = el("ul", "");
      details.append(el("summary", tr("Состав колоды", "Deck contents")));
      const counts = new Map(); for (const key of deck.cards) counts.set(key, (counts.get(key) || 0) + 1);
      for (const [key, count] of counts) list.append(el("li", `${translated.cards.find(card => card.key === key).name} ×${count}`));
      details.append(list); section.append(details);
      section.append(action(tr("Сохранить колоду", "Save deck"), async () => {
        await profile.saveDeck(deck.name, deck); document.getElementById("info-dialog").close(); notify(tr("Колода сохранена.", "Deck saved."));
      }, "primary")); open(section);
    } catch (error) { notify(error.message); }
    url.searchParams.delete("deck"); history.replaceState(null, "", url);
  }
  return {
    get user() { return user; }, show, share, importLink, offerOnEntry,
    localize: renderAccountButton,
    syncLabel, refreshHistory,
    pendingHistory: () => historyStore?.pendingCount() || 0,
    async attach(profile, api, showInfo, toast, source) {
      catalog = source;
      local = profile; call = api; open = showInfo; notify = toast;
      try {
        if (!navigator.onLine) throw new TypeError("offline");
        const account = await call("/api/account", undefined, AbortSignal.timeout(4000));
        user = account.user;
        telegramRequired = !!account.telegram_required;
        await window.FrontiersDeckSync.remember(user);
      } catch (error) {
        if (error.status && error.status < 500) throw error;
        user = await window.FrontiersDeckSync.cachedUser();
      }
      renderAccountButton();
      window.addEventListener("online", renderAccountButton); window.addEventListener("offline", renderAccountButton);
      if (!user) return profile;
      historyStore = profile.accountHistory(user.id);
      const initialHistory = refreshHistory().catch(() => {});
      const refreshAccount = () => { refresh().catch(() => {}); refreshHistory().catch(() => {}); };
      window.addEventListener("online", refreshAccount);
      window.addEventListener("focus", refreshAccount);
      syncStore = await window.FrontiersDeckSync.create(user, call, local.validateDeck, notify);
      if (navigator.onLine) {
        if (!syncStore.decks().length) await syncStore.sync(); else syncStore.sync().catch(() => {});
      }
      await initialHistory;
      return {...profile, decks: syncStore.decks, saveDeck: save, deleteDeck: syncStore.deleteDeck,
        history: historyStore.history,
        record(state, localGame) {
          if (state.game?.phase !== "finished" || results.has(state.game.match_id)) return;
          if (localGame) historyStore.record(state);
          results.add(state.game.match_id);
          refresh().catch(error => notify(error.message));
          refreshHistory(true).catch(() => {});
        }};
    },
  };
})();
