"use strict";
window.FrontiersDeckSync = (() => {
  let database = null;
  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("frontiers-decks-v1") : null;
  const id = () => crypto.randomUUID().replaceAll("-", "");
  const tr = (ru, en) => document.documentElement.lang === "en" ? en : ru;
  function openDB() {
    database ??= new Promise((resolve, reject) => {
      const request = indexedDB.open("frontiers-decks-v1", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("records");
      request.onerror = () => reject(new Error(tr("Не удалось открыть локальное хранилище колод.", "Could not open local deck storage.")));
      request.onsuccess = () => { request.result.onversionchange = () => request.result.close(); resolve(request.result); };
    }); return database;
  }
  async function read(key) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const request = db.transaction("records").objectStore("records").get(key);
      request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
    });
  }
  async function edit(key, change) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction("records", "readwrite"), store = transaction.objectStore("records");
      let result, failure;
      const request = store.get(key);
      request.onsuccess = () => {
        const state = request.result ?? {docs: {}, remote: {}, queue: [], lease: null};
        try { result = change(state); store.put(state, key); }
        catch (error) { failure = error; transaction.abort(); }
      };
      transaction.oncomplete = () => resolve(result);
      transaction.onabort = transaction.onerror = () => reject(failure || transaction.error || new Error(tr("Браузер не смог сохранить колоду.", "The browser could not save the deck.")));
    });
  }
  const userIsValid = user => user && /^[0-9a-f]{32}$/.test(user.id) && /^[a-z0-9_]{3,24}$/.test(user.username) && Number.isSafeInteger(user.rating) && Number.isSafeInteger(user.games);
  async function cachedUser() { const value = await read("active-user"); return userIsValid(value?.user) ? value.user : null; }
  async function remember(user) { await edit("active-user", state => { state.user = userIsValid(user) ? structuredClone(user) : null; }); }
  const publicDeck = deck => ({name: deck.name, faction: deck.faction, leader: deck.leader, cards: [...deck.cards]});
  function queueChange(state, operation) {
    if (state.queue.length >= 1000) throw new Error(tr("Слишком много изменений ожидают отправки. Подключитесь к интернету.", "Too many pending changes. Connect to the internet."));
    const existing = state.queue.filter(old => old.id === operation.id), tail = existing.at(-1);
    if (tail && !tail.sent) {
      if (operation.type === "delete" && existing.length === 1 && tail.type === "put" && tail.base === null) {
        state.queue = state.queue.filter(old => old.nonce !== tail.nonce); return;
      }
      state.queue = state.queue.filter(old => old.nonce !== tail.nonce);
      operation.base = tail.base;
    } else operation.base = existing.length ? "after" : state.remote[operation.id]?.revision ?? null;
    state.queue.push(operation);
  }
  async function create(user, api, validate, notify) {
    if (!userIsValid(user)) throw new Error("Invalid account identity");
    const key = "profile:" + user.id, tab = id();
    let state = await read(key) || {docs: {}, remote: {}, queue: [], lease: null};
    let running = null, timer = null, error = null;
    const validServerDeck = deck => deck && /^[0-9a-f]{32}$/.test(deck.id) && /^[0-9a-f]{64}$/.test(deck.revision) && typeof deck.name === "string" && deck.name.length <= 40 && validate(deck);
    function emit() { window.dispatchEvent(new CustomEvent("frontiers:decks-updated", {detail: {account: user.id}})); }
    async function reload() { state = await read(key) || state; emit(); }
    async function change(fn) {
      await edit(key, data => { fn(data); }); await reload(); channel?.postMessage({account: user.id});
    }
    function schedule() { clearTimeout(timer); timer = setTimeout(() => { sync().catch(() => {}); }, 500); }
    async function synchronize() {
      if (!navigator.onLine) return false;
      let acquired = false;
      try {
        for (let round = 0; round < 100; round++) {
          let operations = null;
          await edit(key, data => {
            if (data.lease?.owner !== tab && data.lease?.expires > Date.now()) return;
            acquired = true; data.lease = {owner: tab, expires: Date.now() + 30000};
            const seen = new Set(), heads = data.queue.filter(operation => {
              if (seen.has(operation.id)) return false; seen.add(operation.id); return true;
            });
            heads.sort((a, b) => Number(a.type !== "delete") - Number(b.type !== "delete"));
            operations = heads.slice(0, 10).map(operation => {
              if (operation.base === "after") throw new Error("Invalid pending operation order");
              operation.sent = true;
              return {nonce: operation.nonce, id: operation.id, type: operation.type, base: operation.base, ...(operation.type === "put" ? {deck: operation.deck} : {})};
            });
          });
          if (!operations) { if (state.queue.length) setTimeout(schedule, 1000); return false; }
          const reply = await api("/api/account/deck-sync", {owner: user.id, operations}, AbortSignal.timeout(10000));
          if (reply.account_id !== user.id || !Array.isArray(reply.decks) || !reply.decks.every(validServerDeck) || reply.results?.length !== operations.length) throw new Error("Invalid sync response");
          let conflict = false;
          await edit(key, data => {
            if (data.lease?.owner !== tab) throw new Error("Synchronization lease changed");
            for (const result of reply.results) {
              const sent = operations.find(operation => operation.nonce === result.nonce && operation.id === result.id);
              if (!sent || !["saved", "deleted", "conflict"].includes(result.status)) throw new Error("Invalid operation result");
              if (!data.queue.some(operation => operation.nonce === result.nonce)) continue;
              if (result.status === "conflict") {
                const local = data.docs[result.id];
                data.queue = data.queue.filter(operation => operation.id !== result.id);
                if (local && (!result.server || JSON.stringify(publicDeck(local)) !== JSON.stringify(publicDeck(result.server)))) {
                  let stem = "";
                  for (const character of local.name) { if (stem.length + character.length > 23) break; stem += character; }
                  const copy = {...publicDeck(local), id: id(), name: stem + tr(" (локальная копия)", " (local copy)")};
                  data.docs[copy.id] = copy;
                  queueChange(data, {nonce: id(), id: copy.id, type: "put", deck: publicDeck(copy), sent: false});
                }
                conflict = true;
              } else {
                if (result.status === "saved" && !validServerDeck(result.deck)) throw new Error("Invalid saved deck");
                data.queue = data.queue.filter(operation => operation.nonce !== result.nonce);
                const next = data.queue.find(operation => operation.id === result.id);
                if (next) next.base = result.status === "saved" ? result.deck.revision : null;
              }
            }
            const pending = new Set(data.queue.map(operation => operation.id)), local = data.docs;
            data.remote = Object.fromEntries(reply.decks.map(deck => [deck.id, deck]));
            data.docs = Object.fromEntries(reply.decks.filter(deck => !pending.has(deck.id)).map(deck => [deck.id, deck]));
            for (const deckID of pending) if (local[deckID]) data.docs[deckID] = local[deckID];
            data.lastSync = Date.now();
            if (!data.queue.length && data.lease?.owner === tab) data.lease = null;
          });
          error = null; await reload(); channel?.postMessage({account: user.id});
          if (conflict) notify(tr("Колода изменилась на другом устройстве. Локальные изменения сохранены отдельной копией; изменённые колоды не удалены.", "A deck changed on another device. Local edits were kept as a separate copy; changed decks were not deleted."));
          if (!state.queue.length) return true;
          if (!navigator.onLine) return false;
        }
        return false;
      } catch (failure) { error = failure; emit(); return false; }
      finally {
        if (acquired) await edit(key, data => { if (data.lease?.owner === tab) data.lease = null; });
      }
    }
    function sync() {
      running ??= synchronize().finally(() => { running = null; }); return running;
    }
    channel?.addEventListener("message", event => { if (event.data?.account === user.id) reload().catch(() => {}); });
    window.addEventListener("online", schedule);
    window.addEventListener("focus", () => { reload().then(schedule).catch(() => {}); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) schedule(); });
    setInterval(() => { if (!document.hidden) schedule(); }, 30000);
    return {
      decks: () => structuredClone(Object.values(state.docs).filter(deck => validate(deck) && typeof deck.name === "string")), sync,
      status: () => ({pending: state.queue.length, error, lastSync: state.lastSync}),
      async saveDeck(name, item, deckID = null) {
        if (!validate(item)) throw new Error(tr("Эта колода содержит недоступные карты.", "This deck contains unavailable cards."));
        const saved = {id: deckID || id(), ...publicDeck({...item, name})};
        await change(data => {
          if (deckID && !data.docs[deckID]) throw new Error(tr("Сохранённая колода уже удалена.", "The saved deck has been deleted."));
          if (!deckID && Object.keys(data.docs).length >= 50) throw new Error(tr("Можно сохранить до 50 колод.", "You can save up to 50 decks."));
          data.docs = {[saved.id]: saved, ...Object.fromEntries(Object.entries(data.docs).filter(([old]) => old !== saved.id))};
          queueChange(data, {nonce: id(), id: saved.id, type: "put", deck: publicDeck(saved), sent: false});
        }); schedule(); return saved;
      },
      async deleteDeck(deckID) {
        await change(data => { delete data.docs[deckID]; queueChange(data, {nonce: id(), id: deckID, type: "delete", sent: false}); }); schedule();
      },
    };
  }
  return {create, cachedUser, remember, forget: () => remember(null)};
})();
