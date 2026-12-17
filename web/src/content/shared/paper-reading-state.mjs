export const AUTHOR_PREFERENCES_KEY = "paperreading.authors.v1";
export const PAPER_READING_PREFIX = "paperreading.read.v1:";
export const HIDE_READ_PAPERS_KEY = "paperreading.hide-read.v1";
export const TOPIC_MODE_KEY = "paperreading.topic-mode.v1";
export const READING_GROUPS_KEY = "paperreading.reading-groups.v1";
export const PAPER_ALIASES_KEY = "paperreading.paper-aliases.v1";
export const PERSONAL_PREFIX = "paperreading.personal.v1:";
const QUEUE_FORMAT = "paperreading.reading-list.v1";
const PAPER_KEY = /^([a-z0-9-]+)\/(\d{4})\/(.+)$/;
let aliasRequest;

function newGroupId() {
  return Array.from(crypto.getRandomValues(new Uint32Array(4)), value => value.toString(36)).join("-");
}

function validateQueue(data) {
  if (data?.format !== QUEUE_FORMAT || !Array.isArray(data.groups) || !Array.isArray(data.papers)) {
    throw new Error("请选择 PaperReading 导出的待阅读 JSON 文件。");
  }
  const ids = new Set();
  for (const group of data.groups) {
    if (typeof group?.id !== "string" || !group.id || ids.has(group.id)
      || typeof group.name !== "string" || !group.name.trim()) throw new Error("备份中的分组无效。");
    ids.add(group.id);
  }
  for (const paper of data.papers) {
    if (typeof paper?.key !== "string" || !PAPER_KEY.test(paper.key)
      || typeof paper.title !== "string" || typeof paper.label !== "string"
      || !Number.isFinite(paper.addedAt) || !Array.isArray(paper.groupIds)
      || !paper.groupIds.every(id => ids.has(id))) throw new Error("备份中的论文或分组引用无效。");
  }
}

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

function readValue(value) {
  return value === "1" || pendingEntry(value)?.read === true;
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
  const sessionChanges = new Map(), personalChanges = new Map();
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
    const entries = Object.entries(records ?? {}).filter(([oldKey, newKey]) => {
      if (typeof newKey !== "string" || newKey === oldKey) return false;
      const source = PAPER_KEY.exec(oldKey), target = PAPER_KEY.exec(newKey);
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
      if (readValue(value)) return value;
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

  function personal(key) {
    key = canonical(key);
    for (const id of [key, ...(sources.get(key) ?? [])]) {
      if (personalChanges.has(id)) return personalChanges.get(id);
      try {
        const value = storage.getItem(PERSONAL_PREFIX + id);
        if (value) return JSON.parse(value) ?? {};
      } catch { available = false; }
    }
    return {};
  }

  function record(key, change) {
    key = canonical(key);
    const value = { ...personal(key), ...change };
    try {
      storage.setItem(PERSONAL_PREFIX + key, JSON.stringify(value));
      personalChanges.delete(key);
    } catch { personalChanges.set(key, value); available = false; }
  }

  function savedKeys(keys, prefix = PAPER_READING_PREFIX) {
    for (const key of (prefix === PAPER_READING_PREFIX ? sessionChanges : personalChanges).keys()) keys.add(key);
    try {
      for (let index = 0; index < storage.length; index++) {
        const key = storage.key(index);
        if (key?.startsWith(prefix)) keys.add(key.slice(prefix.length));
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

  function pendingPapers() {
    const papers = [];
    const activeGroups = new Set(groups().map(group => group.id));
    for (const key of savedKeys(new Set())) {
      const match = PAPER_KEY.exec(key);
      const entry = pendingEntry(get(key));
      if (!match || !entry || entry.read) continue;
      const [, venue, year, id] = match;
      papers.push({ ...entry, groupIds: groupIds(entry).filter(id => activeGroups.has(id)), key, url: `/${venue}/${year}/?${new URLSearchParams({ paper: id })}` });
    }
    return papers.sort((a, b) => b.addedAt - a.addedAt || a.key.localeCompare(b.key));
  }

  function importQueue(data) {
    validateQueue(data);
    const localGroups = groups();
    const mergedGroups = [...localGroups];
    const membershipIds = new Map();
    const usedIds = new Set(localGroups.map(group => group.id));
    for (const { id, name: rawName } of data.groups) {
      const name = rawName.trim();
      let group = mergedGroups.find(group => group.name === name);
      if (!group) {
        // A deleted group's ID may still be stored on local papers.
        const newId = newGroupId();
        group = { id: newId, name };
        mergedGroups.push(group);
        usedIds.add(newId);
      }
      membershipIds.set(id, group.id);
    }
    const pending = new Map();
    const skipped = new Set();
    const added = new Set();
    for (const paper of data.papers) {
      const key = canonical(paper.key);
      const current = get(key);
      if (readValue(current)) { skipped.add(key); continue; }
      const existing = pendingEntry(current);
      if (!existing) added.add(key);
      const queued = pending.get(key) ?? existing;
      const { title, label, addedAt } = queued ?? paper;
      const memberships = new Set(groupIds(queued).filter(id => usedIds.has(id)));
      for (const id of paper.groupIds) memberships.add(membershipIds.get(id));
      pending.set(key, { title, label, addedAt, groupIds: [...memberships] });
    }
    const writes = new Map([...pending].map(([key, entry]) => [PAPER_READING_PREFIX + key, JSON.stringify(entry)]));
    if (mergedGroups.length !== localGroups.length || sessionGroups) {
      writes.set(READING_GROUPS_KEY, JSON.stringify(mergedGroups));
    }
    const applied = [];
    try {
      for (const [key, value] of writes) {
        const previous = storage.getItem(key);
        if (previous === value) continue;
        storage.setItem(key, value);
        applied.push([key, previous]);
      }
    } catch {
      for (const [key, previous] of applied.reverse()) {
        if (previous === null) storage.removeItem(key);
        else storage.setItem(key, previous);
      }
      throw new Error("导入失败，请检查浏览器存储空间。");
    }
    for (const key of pending.keys()) sessionChanges.delete(key);
    sessionGroups = undefined;
    return { added: added.size, merged: pending.size - added.size, skipped: skipped.size,
      groups: mergedGroups.length - localGroups.length };
  }

  return {
    setAliases,
    importQueue,
    exportQueue() {
      return { format: QUEUE_FORMAT, groups: groups().map(({ id, name }) => ({ id, name })),
        papers: pendingPapers().map(({ key, title, label, addedAt, groupIds }) => ({ key, title, label, addedAt, groupIds })) };
    },
    isFavorite: key => Boolean(personal(key).favoriteAt),
    toggleFavorite(key, title) {
      record(key, { title, favoriteAt: personal(key).favoriteAt ? 0 : Date.now() });
    },
    history(favorites = false) {
      const keys = favorites ? savedKeys(new Set(), PERSONAL_PREFIX) : this.readKeys();
      return [...keys].filter(key => PAPER_KEY.test(key)).map(key => {
        const info = personal(key);
        return { key, title: info.title || pendingEntry(get(key))?.title,
          time: (favorites ? info.favoriteAt : info.readAt) || 0 };
      }).filter(entry => !favorites || entry.time).sort((a, b) => b.time - a.time || a.key.localeCompare(b.key));
    },
    isRead: key => readValue(get(key)),
    readKeys({ includeAliases = false } = {}) {
      const keys = new Set([...savedKeys(new Set(legacyRead()))].filter(key => readValue(get(key))));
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
    isPending(key) {
      const entry = pendingEntry(get(key));
      return Boolean(entry && !entry.read);
    },
    mark(key, read, title) {
      record(key, { readAt: read ? Date.now() : 0, ...(title ? { title } : {}) });
      const entry = pendingEntry(get(key));
      if (!entry || (!read && !entry.read)) {
        save(key, read ? "1" : "0");
        return;
      }
      // Hide completed papers from the queue but retain memberships and ordering for undo.
      if (read) entry.read = true;
      else delete entry.read;
      save(key, JSON.stringify(entry));
    },
    addPending(key, title, label, addedAt = Date.now(), memberships = groupIds(pendingEntry(get(key)))) {
      save(key, JSON.stringify({ title, label, addedAt, groupIds: memberships }));
    },
    removePending(key) {
      const entry = pendingEntry(get(key));
      if (entry && !entry.read) save(key, "0");
    },
    groups,
    createGroup(name) {
      name = name.trim();
      if (!name || groups().some(group => group.name === name)) return null;
      const group = { id: newGroupId(), name };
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
      const current = get(key);
      const entry = pendingEntry(current) ?? { title, label, addedAt: Date.now() };
      if (readValue(current)) entry.read = true;
      const memberships = new Set(groupIds(entry).filter(group => active.has(group)));
      memberships.add(id);
      save(key, JSON.stringify({ ...entry, groupIds: [...memberships] }));
    },
    removeFromGroup(key, id) {
      const entry = pendingEntry(get(key));
      if (entry) save(key, JSON.stringify({ ...entry, groupIds: groupIds(entry).filter(group => group !== id) }));
    },
    pendingPapers,
    get available() { return available; },
  };
}
