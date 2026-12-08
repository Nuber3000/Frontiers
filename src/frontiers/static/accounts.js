"use strict";
window.FrontiersAccounts = (() => {
  let user = null, call, open, notify, local, catalog, cloud = [];
  const results = new Set();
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
    const deck = await call("/api/account/decks" + (id ? "/" + encodeURIComponent(id) : ""), payload(name, item));
    cloud = [deck, ...cloud.filter(old => old.id !== deck.id)]; return deck;
  }
  async function refresh() {
    user = (await call("/api/account")).user;
    const button = document.getElementById("account-button");
    if (button) button.textContent = user ? `${user.username} · ${user.rating}` : tr("Войти", "Sign in");
  }
  async function show() {
    await refresh();
    const section = el("section", "", "profile-dialog account-dialog");
    section.append(el("h2", tr("Аккаунт", "Account")));
    if (user) {
      section.append(el("h3", user.username), el("p", tr(`Рейтинг: ${user.rating} · Матчей: ${user.games}`, `Rating: ${user.rating} · Matches: ${user.games}`)),
        el("p", tr("Рейтинг меняется в поиске соперника, когда оба игрока вошли в аккаунты. Комнаты с друзьями и боты не влияют на рейтинг.", "Rating changes in matchmaking when both players are signed in. Private rooms and bots do not affect rating.")),
        el("p", tr("Сохранённые колоды доступны на всех ваших устройствах. Черновик и история остаются в браузере.", "Saved decks are available on all your devices. Drafts and history stay in this browser.")));
      const migration = action(tr("Перенести колоды из браузера", "Copy browser decks to account"), async () => {
        const originals = local.decks(); let count = 0;
        for (const deck of originals) {
          if (cloud.some(other => JSON.stringify(payload(other.name, other)) === JSON.stringify(payload(deck.name, deck)))) continue;
          await save(deck.name, deck); count++;
        }
        notify(tr(`Перенесено колод: ${count}.`, `Decks copied: ${count}.`));
      });
      const change = action(tr("Изменить пароль", "Change password"), () => passwordForm());
      section.append(migration, change, action(tr("Выйти", "Sign out"), async () => { await call("/api/account/logout", {}); location.reload(); }));
    } else {
      section.append(el("p", tr("Войдите, чтобы хранить колоды на сервере, делиться ими и играть на рейтинг. Без входа можно играть как гость.", "Sign in to save decks online, share them and play for rating. You can also play as a guest.")));
      const form = el("form", "", "account-form");
      const username = el("input", ""), password = el("input", "");
      username.id = "account-username"; username.name = "username"; username.autocomplete = "username"; username.minLength = 3; username.maxLength = 24; username.pattern = "[A-Za-z0-9_]+"; username.required = true;
      password.id = "account-password"; password.name = "password"; password.type = "password"; password.autocomplete = "current-password"; password.minLength = 15; password.maxLength = 128; password.required = true;
      for (const [input, text] of [[username, tr("Логин: 3–24 латинских буквы, цифры или _", "Username: 3–24 letters, numbers or _")], [password, tr("Пароль: 15–128 символов", "Password: 15–128 characters")]]) {
        const title = el("label", text); title.htmlFor = input.id; form.append(title, input);
      }
      const login = el("button", tr("Войти", "Sign in"), "primary"), register = el("button", tr("Создать аккаунт", "Create account"));
      login.type = register.type = "submit"; login.value = "login"; register.value = "register";
      form.append(login, register);
      form.addEventListener("submit", async event => {
        event.preventDefault(); if (!form.reportValidity()) return;
        login.disabled = register.disabled = true;
        try {
          const mode = event.submitter?.value === "register" ? "register" : "login";
          await call("/api/account/" + mode, {username: username.value, password: password.value}); password.value = ""; location.reload();
        } catch (error) { notify(error.message); } finally { login.disabled = register.disabled = false; }
      });
      section.append(form, el("p", tr("Сохраните пароль в менеджере паролей. Восстановление по почте пока недоступно.", "Save your password in a password manager. Email recovery is not available yet."), "muted small"));
    }
    open(section);
  }
  function passwordForm() {
    const section = el("section", "", "profile-dialog account-dialog"), form = el("form", "", "account-form");
    section.append(el("h2", tr("Изменить пароль", "Change password")));
    const inputs = ["current-password", "new-password"].map((name, i) => {
      const title = el("label", i ? tr("Новый пароль (15–128 символов)", "New password (15–128 characters)") : tr("Текущий пароль", "Current password"));
      const input = el("input", ""); input.id = "account-" + name; title.htmlFor = input.id; input.type = "password"; input.autocomplete = name; input.minLength = 15; input.maxLength = 128; input.required = true; form.append(title, input); return input;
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
    const result = await call(`/api/account/decks/${encodeURIComponent(deck.id)}/share`, {});
    const url = new URL(en() ? "/en/" : "/ru/", location.origin); url.searchParams.set("deck", result.code);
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
    get user() { return user; }, show, share, importLink,
    localize() {
      const button = document.getElementById("account-button");
      if (button) button.textContent = user ? `${user.username} · ${user.rating}` : tr("Войти", "Sign in");
    },
    async attach(profile, api, showInfo, toast, source) {
      catalog = source;
      local = profile; call = api; open = showInfo; notify = toast;
      user = (await call("/api/account")).user;
      const button = action(user ? `${user.username} · ${user.rating}` : tr("Войти", "Sign in"), show); button.id = "account-button";
      document.getElementById("display-controls").prepend(button);
      if (!user) return profile;
      cloud = (await call("/api/account/decks")).decks;
      return {...profile, decks: () => structuredClone(cloud), saveDeck: save,
        record(state) {
          profile.record(state);
          if (state.game?.phase === "finished" && !results.has(state.game.match_id)) {
            results.add(state.game.match_id); refresh().catch(error => notify(error.message));
          }
        },
        async deleteDeck(id) { await call(`/api/account/decks/${encodeURIComponent(id)}/delete`, {}); cloud = cloud.filter(deck => deck.id !== id); }};
    },
  };
})();
