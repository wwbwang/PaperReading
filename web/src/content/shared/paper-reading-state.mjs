export const AUTHOR_PREFERENCES_KEY = "paperreading.authors.v1";
export const PAPER_READING_PREFIX = "paperreading.read.v1:";
export const HIDE_READ_PAPERS_KEY = "paperreading.hide-read.v1";
export const TOPIC_MODE_KEY = "paperreading.topic-mode.v1";
export const READING_GROUPS_KEY = "paperreading.reading-groups.v1";
export const PAPER_ALIASES_KEY = "paperreading.paper-aliases.v1";
let aliasRequest;

export function browserStorage() {
  try { return window.localStorage; }
  catch { return null; }
}

function pendingEntry(value) {
  if (!value?.startsWith("{")) return null;
  try {
    const entry = JSON.parse(value);
    return typeof entry?.title === "string" && typeof entry.label === "string"
      && Number.isFinite(entry.addedAt) ? entry : null;
  } catch { return null; }
}

export function cachedPaperAliases(storage) {
  try { return JSON.parse(storage?.getItem(PAPER_ALIASES_KEY) || "{}"); }
  catch { return {}; }
}

export async function loadPaperAliases(storage) {
  if (!aliasRequest) {
    aliasRequest = fetch("/paper-aliases.json").then(async response => {
      if (!response.ok) throw new Error("Paper aliases unavailable");
      const records = await response.json();
      if (!records || typeof records !== "object" || Array.isArray(records)) throw new Error("Invalid paper aliases");
      return records;
    }).catch(() => { aliasRequest = undefined; return null; });
  }
  const aliases = await aliasRequest;
  if (!aliases) return cachedPaperAliases(storage);
  try {
    const text = JSON.stringify(aliases);
    if (storage?.getItem(PAPER_ALIASES_KEY) !== text) storage?.setItem(PAPER_ALIASES_KEY, text);
  } catch { /* The downloaded aliases remain available in this page. */ }
  return aliases;
}

export function paperReadingState(storage, aliases = cachedPaperAliases(storage)) {
  const previousRead = new Set();
  const sessionChanges = new Map();
  const destinations = new Map(), sources = new Map();
  let sessionHideRead;
  let sessionTopicMode;
  let sessionGroups;
  let legacySnapshot;
  let available = true;
  function legacyRead() {
    try {
      const snapshot = storage.getItem(AUTHOR_PREFERENCES_KEY);
      if (snapshot !== legacySnapshot) {
        legacySnapshot = snapshot;
        previousRead.clear();
        const saved = JSON.parse(snapshot || "{}");
        if (Array.isArray(saved?.read)) {
          for (const entry of saved.read) {
            if (typeof entry === "string" && entry.includes(":")) previousRead.add(entry.slice(entry.indexOf(":") + 1));
          }
        }
      }
    } catch { available = false; }
    return previousRead;
  }
  legacyRead();

  function setAliases(records) {
    destinations.clear(); sources.clear();
    const keyPattern = /^([a-z0-9-]+)\/(\d{4})\/(.+)$/;
    const entries = Object.entries(records ?? {}).filter(([oldKey, newKey]) => {
      if (typeof newKey !== "string" || newKey === oldKey) return false;
      const source = keyPattern.exec(oldKey), target = keyPattern.exec(newKey);
      return source && target && source[1] === target[1]
        && (source[2] === target[2] || source[3] === target[3]);
    });
    const links = new Map(entries);
    for (const [oldKey, next] of links) {
      let destination = next;
      const visited = new Set([oldKey]);
      while (links.has(destination) && !visited.has(destination)) {
        visited.add(destination);
        destination = links.get(destination);
      }
      if (visited.has(destination)) continue;
      destinations.set(oldKey, destination);
      if (!sources.has(destination)) sources.set(destination, []);
      sources.get(destination).push(oldKey);
    }
  }
  setAliases(aliases);
  const canonical = key => destinations.get(key) ?? key;

  function stored(key) {
    if (sessionChanges.has(key)) return sessionChanges.get(key);
    try {
      const saved = storage.getItem(PAPER_READING_PREFIX + key);
      if (saved === "0" || saved === "1" || pendingEntry(saved)) return saved;
    } catch { available = false; }
    return legacyRead().has(key) ? "1" : null;
  }

  function get(key) {
    key = canonical(key);
    const current = stored(key);
    if (current !== null) return current;
    let newest = null, newestTime = -Infinity;
    for (const oldKey of sources.get(key) ?? []) {
      const value = stored(oldKey);
      if (value === "1") return "1";
      const queued = pendingEntry(value);
      if (queued && queued.addedAt > newestTime) { newest = value; newestTime = queued.addedAt; }
    }
    return newest ?? "0";
  }

  function save(key, value) {
    key = canonical(key);
    try {
      // Keep an explicit undo so an older alias cannot resurrect a cancelled state.
      storage.setItem(PAPER_READING_PREFIX + key, value);
      sessionChanges.delete(key);
    } catch {
      sessionChanges.set(key, value);
      available = false;
    }
  }

  function savedKeys(keys) {
    for (const key of sessionChanges.keys()) keys.add(key);
    try {
      for (let index = 0; index < storage.length; index++) {
        const key = storage.key(index);
        if (key?.startsWith(PAPER_READING_PREFIX)) keys.add(key.slice(PAPER_READING_PREFIX.length));
      }
    } catch { available = false; }
    return new Set([...keys].map(canonical));
  }

  function groups() {
    if (sessionGroups) return sessionGroups;
    try {
      const saved = JSON.parse(storage.getItem(READING_GROUPS_KEY) || "[]");
      return Array.isArray(saved) ? saved.filter(group =>
        typeof group?.id === "string" && typeof group.name === "string") : [];
    } catch { available = false; return []; }
  }

  function saveGroups(value) {
    try {
      storage.setItem(READING_GROUPS_KEY, JSON.stringify(value));
      sessionGroups = undefined;
    } catch { sessionGroups = value; available = false; }
  }

  function groupIds(entry) {
    return Array.isArray(entry?.groupIds) ? entry.groupIds : [];
  }

  return {
    setAliases,
    isRead: key => get(key) === "1",
    readKeys({ includeAliases = false } = {}) {
      const keys = new Set([...savedKeys(new Set(legacyRead()))].filter(key => get(key) === "1"));
      if (includeAliases) {
        // An edition can still be open with obsolete IDs after the index is rebuilt.
        for (const [alias, key] of destinations) {
          if (keys.has(key)) keys.add(alias);
        }
      }
      return keys;
    },
    get hideRead() {
      if (sessionHideRead !== undefined) return sessionHideRead;
      try { return storage.getItem(HIDE_READ_PAPERS_KEY) === "1"; }
      catch { available = false; return false; }
    },
    setHideRead(value) {
      try {
        storage.setItem(HIDE_READ_PAPERS_KEY, value ? "1" : "0");
        sessionHideRead = undefined;
      } catch { sessionHideRead = value; available = false; }
    },
    get topicMode() {
      if (sessionTopicMode !== undefined) return sessionTopicMode;
      try { return storage.getItem(TOPIC_MODE_KEY) === "any" ? "any" : "all"; }
      catch { available = false; return "all"; }
    },
    setTopicMode(value) {
      try {
        storage.setItem(TOPIC_MODE_KEY, value);
        sessionTopicMode = undefined;
      } catch { sessionTopicMode = value; available = false; }
    },
    isPending: key => pendingEntry(get(key)) !== null,
    mark(key, read) {
      save(key, read ? "1" : "0");
    },
    addPending(key, title, label, addedAt = Date.now(), memberships = groupIds(pendingEntry(get(key)))) {
      save(key, JSON.stringify({ title, label, addedAt, groupIds: memberships }));
    },
    removePending(key) {
      if (pendingEntry(get(key))) save(key, "0");
    },
    groups,
    createGroup(name) {
      name = name.trim();
      if (!name || groups().some(group => group.name === name)) return null;
      const group = { id: Array.from(crypto.getRandomValues(new Uint32Array(4)), value => value.toString(36)).join("-"), name };
      saveGroups([...groups(), group]);
      return group;
    },
    renameGroup(id, name) {
      name = name.trim();
      const current = groups();
      if (!name || current.some(group => group.id !== id && group.name === name)) return false;
      if (!current.some(group => group.id === id)) return false;
      saveGroups(current.map(group => group.id === id ? { id, name } : group));
      return true;
    },
    deleteGroup(id) {
      saveGroups(groups().filter(group => group.id !== id));
    },
    paperGroups(key) {
      return groupIds(pendingEntry(get(key)));
    },
    addToGroup({ key, title, label }, id) {
      const active = new Set(groups().map(group => group.id));
      if (!active.has(id)) return;
      const entry = pendingEntry(get(key)) ?? { title, label, addedAt: Date.now() };
      const memberships = new Set(groupIds(entry).filter(group => active.has(group)));
      memberships.add(id);
      save(key, JSON.stringify({ ...entry, groupIds: [...memberships] }));
    },
    removeFromGroup(key, id) {
      const entry = pendingEntry(get(key));
      if (entry) save(key, JSON.stringify({ ...entry, groupIds: groupIds(entry).filter(group => group !== id) }));
    },
    pendingPapers() {
      const papers = [];
      const activeGroups = new Set(groups().map(group => group.id));
      for (const key of savedKeys(new Set())) {
        const match = /^([a-z0-9-]+)\/(\d{4})\/(.+)$/.exec(key);
        const entry = pendingEntry(get(key));
        if (!match || !entry) continue;
        const [, venue, year, id] = match;
        papers.push({ ...entry, groupIds: groupIds(entry).filter(id => activeGroups.has(id)), key, url: `/${venue}/${year}/?${new URLSearchParams({ paper: id })}` });
      }
      return papers.sort((a, b) => b.addedAt - a.addedAt || a.key.localeCompare(b.key));
    },
    get available() { return available; },
  };
}
