"use strict";

// Only small, public summaries and card keys are persisted; never artwork or hands.
window.FrontiersProfile = function (catalog) {
  const prefix = "frontiers.profile.v1.";
  const cards = new Map(catalog.cards.map(card => [card.key, card]));
  function read(key, fallback) {
    try { return JSON.parse(localStorage.getItem(prefix + key)) ?? fallback; }
    catch { return fallback; }
  }
  function write(key, value) {
    try { localStorage.setItem(prefix + key, JSON.stringify(value)); }
    catch { throw new Error("Браузер не смог сохранить данные. Проверьте доступ к локальному хранилищу и свободное место."); }
  }
  function validDeck(item) {
    if (!item || !catalog.factions[item.faction]?.playable || catalog.leaders[item.leader]?.faction !== item.faction
        || !Array.isArray(item.cards) || item.cards.length > 60) return false;
    const counts = new Map();
    return item.cards.every(key => {
      const card = cards.get(key);
      counts.set(key, (counts.get(key) || 0) + 1);
      return card?.collectible && card.available !== false && [item.faction, "neutral"].includes(card.faction)
        && !catalog.factions[item.faction].forbidden_abilities?.some(ability => card.abilities.includes(ability))
        && counts.get(key) <= (catalog.factions[item.faction].card_limits?.[key] ?? card.copies);
    });
  }
  function decks() {
    const value = read("decks", []);
    return Array.isArray(value) ? value.filter(item => validDeck(item) && typeof item.id === "string"
      && typeof item.name === "string" && item.name.trim().length > 0 && item.name.length <= 40).slice(0, 50) : [];
  }
  function validRating(value) {
    return value && [value.before, value.after, value.delta].every(Number.isSafeInteger)
      && Math.abs(value.delta) <= 24 && value.after === value.before + value.delta;
  }
  function validHistory(value) {
    return Array.isArray(value) ? value.filter(item => item && typeof item.id === "string"
      && Number.isFinite(item.finishedAt) && ["victory", "defeat", "draw"].includes(item.outcome)
      && Array.isArray(item.players) && item.players.length === 2
      && item.players.every(player => typeof player?.name === "string" && player.name.length <= 32 && catalog.factions[player.faction])
      && Array.isArray(item.rounds) && item.rounds.length <= 3
      && item.rounds.every(round => Number.isInteger(round?.round) && Array.isArray(round.scores) && round.scores.length === 2
        && round.scores.every(score => Number.isSafeInteger(score) && score >= 0))).slice(0, 100) : [];
  }
  function history() { return validHistory(read("history", [])); }
  function summary(state) {
    const game = state.game;
    if (game?.phase !== "finished" || !game.match_id) return null;
    const order = [state.me, 1 - state.me];
    return {id: game.match_id + ":" + state.me, finishedAt: Date.now(), ranked: state.ranked === true,
      outcome: game.winner === null ? "draw" : game.winner === state.me ? "victory" : "defeat",
      players: order.map(side => ({name: game.players[side].name, faction: game.players[side].faction})),
      rounds: game.history.map(round => ({round: round.round, scores: order.map(side => round.scores[side])}))};
  }
  function sorted(items) {
    return [...new Map(items.map(item => [item.id, item])).values()]
      .sort((a, b) => b.finishedAt - a.finishedAt || b.id.localeCompare(a.id)).slice(0, 100);
  }
  function uploadable(item) {
    return /^[0-9a-f]{32}:[01]$/.test(item.id) && Number.isSafeInteger(item.finishedAt)
      && item.finishedAt >= 0 && item.finishedAt <= 8.64e15
      && item.players.every(player => catalog.factions[player.faction]?.playable
        && player.name.trim().length > 0 && !/[<>\\\p{C}]/u.test(player.name))
      && item.rounds.every(round => round.round >= 1 && round.round <= 3);
  }
  function accountHistory(owner) {
    const key = "history.account." + owner;
    function cached() {
      const value = read(key, {});
      return {items: validHistory(value.items), pending: validHistory(value.pending).filter(uploadable),
        imported: Array.isArray(value.imported) ? value.imported.slice(0, 100) : []};
    }
    function entries() {
      const value = cached();
      return sorted([...value.pending, ...value.items]);
    }
    function queue(items, importing = false) {
      const value = cached(), known = new Set(value.items.map(item => item.id));
      const next = items.filter(item => uploadable(item) && !known.has(item.id));
      value.pending = sorted([...value.pending, ...next]);
      if (importing) value.imported = [...new Set([...items.map(item => item.id), ...value.imported])].slice(0, 100);
      write(key, value);
    }
    function migrateLegacy() {
      const legacy = history();
      if (!legacy.some(uploadable)) return;

      // The manual importer recorded ownership in the destination account's cache.
      const priorOwners = new Map();
      for (let index = 0; index < localStorage.length; index++) {
        const storageKey = localStorage.key(index);
        if (!storageKey?.startsWith(prefix + "history.account.")) continue;
        const account = storageKey.slice((prefix + "history.account.").length);
        if (!/^[0-9a-f]{32}$/.test(account)) continue;
        const imported = read("history.account." + account, {}).imported;
        if (Array.isArray(imported)) {
          for (const id of imported) priorOwners.set(id, account);
        }
      }

      // Assign the source records before queuing them so retries keep the same owner.
      const assigned = legacy.map(item => item.legacyOwner || !uploadable(item)
        ? item : {...item, legacyOwner: priorOwners.get(item.id) ?? owner});
      if (assigned.some((item, index) => item !== legacy[index])) write("history", assigned);

      const value = cached();
      const known = new Set([...value.imported, ...value.items.map(item => item.id), ...value.pending.map(item => item.id)]);
      const missing = assigned.filter(item => item.legacyOwner === owner && uploadable(item) && !known.has(item.id));
      if (missing.length) queue(missing, true);
    }
    return {
      history: entries,
      migrateLegacy() {
        if (navigator.locks) return navigator.locks.request("frontiers:legacy-history", migrateLegacy);
        migrateLegacy();
      },
      record(state) {
        const item = summary(state);
        if (item && !entries().some(match => match.id === item.id)) queue([item]);
      },
      pendingCount() { return cached().pending.length; },
      batch() {
        return cached().pending.slice(0, 10).map(({id, finishedAt, outcome, players, rounds, ranked}) => ({
          id, finishedAt, outcome,
          players: players.map(({name, faction}) => ({name, faction})),
          rounds: rounds.map(({round, scores}) => ({round, scores})),
          ranked: ranked === false ? false : null,
        }));
      },
      merge(results, sent) {
        if (!Array.isArray(results) || results.length > 100 || validHistory(results).length !== results.length)
          throw new Error("Invalid match history");
        const value = cached(), saved = new Set(sent.map(item => item.id));
        write(key, {...value, items: sorted(results), pending: value.pending.filter(item => !saved.has(item.id))});
      },
    };
  }
  return {
    decks, history, accountHistory, validateDeck: validDeck,
    ratingOf(item) { return validRating(item.rating) ? item.rating : null; },
    draft(faction) {
      faction = faction || read("lastFaction", "burgundy");
      const item = read("draft." + faction, null);
      return validDeck(item) && item.faction === faction ? item : null;
    },
    saveDraft(item) {
      if (!validDeck(item)) throw new Error("Эта колода содержит недоступные карты.");
      write("draft." + item.faction, {faction: item.faction, leader: item.leader, cards: [...item.cards]});
      write("lastFaction", item.faction);
    },
    saveDeck(name, item, id = null) {
      name = name.normalize("NFC").trim();
      if (/[<>\\\p{C}]/u.test(name)) throw new Error("Введите название без HTML и управляющих символов.");
      if (!name || name.length > 40) throw new Error("Название колоды должно содержать от 1 до 40 символов.");
      if (!validDeck(item)) throw new Error("Эта колода содержит недоступные карты.");
      const items = decks();
      if (id && !items.some(deck => deck.id === id)) throw new Error("Сохранённая колода уже удалена.");
      if (!id && items.length >= 50) throw new Error("Можно сохранить до 50 колод. Удалите ненужную колоду.");
      const saved = {id: id || (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`),
        name, faction: item.faction, leader: item.leader, cards: [...item.cards]};
      write("decks", [saved, ...items.filter(deck => deck.id !== saved.id)]);
      return saved;
    },
    deleteDeck(id) { write("decks", decks().filter(deck => deck.id !== id)); },
    record(state) {
      const item = summary(state), items = history();
      if (!item || items.some(match => match.id === item.id)) return;
      write("history", [item, ...items].slice(0, 100));
    },
  };
};
