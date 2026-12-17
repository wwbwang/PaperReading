import {
  AUTHOR_PREFERENCES_KEY, HIDE_READ_PAPERS_KEY, TOPIC_MODE_KEY, READING_GROUPS_KEY,
  PAPER_READING_PREFIX, PERSONAL_PREFIX,
} from "./paper-reading-state.mjs";

const TOPICS = "paperreading.saved-topics.v1";
const format = "paperreading.personal-backup.v1";
const singletons = new Set([AUTHOR_PREFERENCES_KEY, HIDE_READ_PAPERS_KEY, TOPIC_MODE_KEY, READING_GROUPS_KEY, TOPICS]);
const recordKey = key => [PAPER_READING_PREFIX, PERSONAL_PREFIX].some(prefix =>
  key.startsWith(prefix) && /^[a-z0-9-]+\/20\d\d\/[a-zA-Z0-9_-]{1,100}$/.test(key.slice(prefix.length)));
const strings = items => Array.isArray(items) && items.every(item => typeof item === "string");

function valid(key, raw) {
  if (typeof raw !== "string") return false;
  if (key === HIDE_READ_PAPERS_KEY) return ["0", "1"].includes(raw);
  if (key === TOPIC_MODE_KEY) return ["all", "any"].includes(raw);
  const data = JSON.parse(raw);
  if (key === READING_GROUPS_KEY || key === TOPICS) {
    return Array.isArray(data) && data.every(item => typeof item?.id === "string" && typeof item.name === "string"
      && (key !== TOPICS || (strings([item.q, item.venue, item.year]) && typeof item.expand === "boolean")));
  }
  if (key === AUTHOR_PREFERENCES_KEY) return data && !Array.isArray(data) && typeof data === "object"
    && ["knownAuthors", "followed", "read", "authorOrder"].every(k => data[k] === undefined || strings(data[k]));
  if (!recordKey(key)) return false;
  if (key.startsWith(PERSONAL_PREFIX)) return data && typeof data === "object" && !Array.isArray(data)
    && (data.title === undefined || typeof data.title === "string")
    && [data.readAt, data.favoriteAt].every(time => time === undefined || Number.isSafeInteger(time) && time >= 0);
  return raw === "0" || raw === "1" || (typeof data?.title === "string" && typeof data.label === "string"
    && Number.isFinite(data.addedAt) && strings(data.groupIds ?? []) && [true, false, undefined].includes(data.read));
}

export function personalBackup(storage) {
  const values = {};
  for (let i = 0; i < storage.length; i++) {
    const key = storage.key(i);
    if (singletons.has(key) || recordKey(key)) {
      const value = storage.getItem(key);
      if (value !== null) values[key] = value;
    }
  }
  return { format, values };
}

export function restorePersonalBackup(storage, backup, confirm) {
  const data = backup?.values;
  if (backup?.format !== format || !data || typeof data !== "object" || Array.isArray(data)
    || !Object.keys(data).length || !Object.entries(data).every(([key, raw]) => valid(key, raw))) {
    throw new Error("备份为空或格式不正确，未恢复。");
  }
  const old = personalBackup(storage).values;
  if (!confirm("用备份中的 " + Object.keys(data).length + " 项数据替换当前浏览器的 " + Object.keys(old).length + " 项个人数据？建议先导出当前数据。")) return false;
  function replace(before, after) {
    for (const key of Object.keys(before)) if (!Object.hasOwn(after, key)) storage.removeItem(key);
    for (const [key, value] of Object.entries(after)) if (storage.getItem(key) !== value) storage.setItem(key, value);
  }
  try { replace(old, data); }
  catch {
    replace(data, old);
    throw new Error("写入失败，已回滚。请检查浏览器存储空间。");
  }
  return true;
}
