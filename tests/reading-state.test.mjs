import assert from "node:assert/strict";
import test from "node:test";
import { readingState } from "../web/portal/reading-state.mjs";
import { AUTHOR_PREFERENCES_KEY, PAPER_READING_PREFIX, READING_GROUPS_KEY, paperReadingState } from "../web/src/content/shared/paper-reading-state.mjs";

function memoryStorage(value = null) {
  const data = new Map([[AUTHOR_PREFERENCES_KEY, value]]);
  return { getItem: key => data.get(key) ?? null, setItem: (key, next) => data.set(key, next),
    removeItem: key => data.delete(key), get length() { return data.size; }, key: index => [...data.keys()][index] ?? null };
}

test("queue backup merges alias records and group memberships while preserving locally read papers", () => {
  const source = paperReadingState(memoryStorage());
  const old = "iclr/2027/old", paper = "iclr/2027/new", read = "iclr/2027/read";
  const topic = source.createGroup("视频");
  source.createGroup("空分组");
  source.addPending(old, "Old title", "ICLR", 120, [topic.id]);
  source.addPending(read, "Already read", "ICLR", 100);
  const local = paperReadingState(memoryStorage(), { [old]: paper });
  const first = local.createGroup("视频");
  const second = local.createGroup("复原");
  local.addPending(paper, "Current title", "ICLR", 50, [second.id]);
  local.mark(read, true);
  const data = JSON.parse(JSON.stringify(source.exportQueue()));
  assert.deepEqual(local.importQueue(data), { added: 0, merged: 1, skipped: 1, groups: 1 });
  assert.deepEqual(local.pendingPapers().map(row => [row.key, row.title, row.addedAt, row.groupIds]),
    [[paper, "Current title", 50, [second.id, first.id]]]);
  assert.deepEqual(local.groups().map(group => group.name), ["视频", "复原", "空分组"]);
  assert.ok(local.isRead(read));
  assert.deepEqual(local.importQueue(data), { added: 0, merged: 1, skipped: 1, groups: 0 });
  assert.throws(() => local.importQueue({ ...data, groups: [] }), /分组引用/);
  assert.equal(local.pendingPapers().length, 1);
});

test("a storage failure during import restores the previous queue", () => {
  const storage = memoryStorage();
  const source = paperReadingState(memoryStorage());
  const group = source.createGroup("New group");
  source.addPending("iclr/2026/another", "New paper", "ICLR", 10, [group.id]);
  const local = paperReadingState(storage);
  local.addPending("iclr/2026/current", "Current paper", "ICLR", 5);
  const before = local.exportQueue();
  const setItem = storage.setItem;
  storage.setItem = (key, value) => {
    if (key === READING_GROUPS_KEY) throw new Error("Quota");
    setItem(key, value);
  };
  assert.throws(() => local.importQueue(source.exportQueue()), /存储空间/);
  assert.deepEqual(local.exportQueue(), before);
});

test("reading groups share canonical papers and only remove the selected membership", () => {
  const storage = memoryStorage();
  const old = "iclr/2027/old", key = "iclr/2027/new";
  storage.setItem(PAPER_READING_PREFIX + old, JSON.stringify({ title: "Paper", label: "ICLR", addedAt: 10 }));
  const state = paperReadingState(storage, { [old]: key });
  const otherTab = paperReadingState(storage, { [old]: key });
  const first = state.createGroup("复原");
  const second = state.createGroup("编辑");
  assert.equal(state.createGroup(" 复原 "), null);
  state.addToGroup({ key: old, title: "Paper", label: "ICLR" }, first.id);
  state.addToGroup({ key, title: "Paper", label: "ICLR" }, second.id);
  assert.deepEqual(otherTab.pendingPapers().map(p => [p.key, p.addedAt, p.groupIds]), [[key, 10, [first.id, second.id]]]);
  state.removeFromGroup(old, first.id);
  assert.deepEqual(otherTab.paperGroups(key), [second.id]);
  assert.ok(otherTab.isPending(key));
  assert.equal(state.renameGroup(second.id, "复原"), false);
  assert.ok(state.renameGroup(second.id, "视频编辑"));
  assert.equal(otherTab.groups()[1].name, "视频编辑");
  state.deleteGroup(second.id);
  assert.deepEqual(otherTab.pendingPapers()[0].groupIds, []);
  assert.ok(otherTab.isPending(key));
});

test("initial author follows persist even after explicitly unfollowing everyone", () => {
  const storage = memoryStorage(), state = readingState(["dong"], storage);
  assert.ok(state.follows("dong"));
  state.follow("dong");
  assert.equal(readingState(["dong"], storage).follows("dong"), false);
  state.follow("dong");
  assert.equal(readingState(["dong"], storage).follows("dong"), true);
});

test("new defaults appear for returning readers without restoring an unfollowed author", () => {
  const dong = "chao-dong-siat", paper = "cvpr/2025/paper";
  const storage = memoryStorage(JSON.stringify({ followed: [], read: [`${dong}:${paper}`] }));
  const expanded = readingState([dong, "new"], storage);
  assert.equal(expanded.follows(dong), false);
  assert.equal(expanded.follows("new"), true);
  assert.equal(paperReadingState(storage).isRead(paper), true);
  expanded.follow("new");
  const reloaded = readingState([dong, "new", "another"], storage);
  assert.equal(reloaded.follows("new"), false);
  assert.equal(reloaded.follows("another"), true);
});

test("paper reading state is shared between views and scoped by venue, year and record", () => {
  const storage = memoryStorage();
  const library = paperReadingState(storage), author = paperReadingState(storage);
  library.mark("cvpr/2025/same", true);
  assert.ok(author.isRead("cvpr/2025/same"));
  assert.equal(author.isRead("cvpr/2026/same"), false);
  assert.equal(author.isRead("iclr/2025/same"), false);
  assert.equal(author.isRead("cvpr/2025/new"), false);
  author.mark("cvpr/2025/same", false);
  assert.equal(library.isRead("cvpr/2025/same"), false);
});

test("hide-read preference defaults to off and is the same for reopened and existing views", () => {
  const storage = memoryStorage(), first = paperReadingState(storage), second = paperReadingState(storage);
  assert.equal(first.hideRead, false);
  first.setHideRead(true);
  assert.equal(second.hideRead, true);
  assert.equal(paperReadingState(storage).hideRead, true);
  second.setHideRead(false);
  assert.equal(first.hideRead, false);
  assert.equal(paperReadingState(storage).hideRead, false);
});

test("topic mode defaults to all and shares the most recent preference", () => {
  const storage = memoryStorage(), first = paperReadingState(storage), second = paperReadingState(storage);
  assert.equal(first.topicMode, "all");
  first.setTopicMode("any");
  assert.equal(second.topicMode, "any");
  assert.equal(paperReadingState(storage).topicMode, "any");
  second.setTopicMode("all");
  assert.equal(first.topicMode, "all");
});

test("the read-key set includes legacy and current read papers and excludes pending and unread papers", () => {
  const legacy = "cvpr/2025/old", current = "iclr/2027/new", pending = "iclr/2027/pending";
  const storage = memoryStorage(JSON.stringify({ read: [`dong:${legacy}`] }));
  const state = paperReadingState(storage);
  state.mark(current, true);
  state.addPending(pending, "Pending paper", "ICLR");
  assert.deepEqual(state.readKeys(), new Set([legacy, current]));
  state.mark(legacy, false);
  assert.deepEqual(paperReadingState(storage).readKeys(), new Set([current]));
});

test("legacy read markers survive follow changes and can be reverted from the library", () => {
  const key = "cvpr/2025/paper";
  const storage = memoryStorage(JSON.stringify({ read: [`dong:${key}`] }));
  assert.ok(paperReadingState(storage).isRead(key));
  paperReadingState(storage).mark(key, false);
  readingState(["dong"], storage).follow("dong");
  assert.equal(paperReadingState(storage).isRead(key), false);
  paperReadingState(storage).mark(key, true);
  assert.ok(paperReadingState(storage).isRead(key));
});

test("already-open pages re-read legacy markers when another tab changes or clears preferences", () => {
  const old = "cvpr/2025/old", current = "cvpr/2025/current", other = "cvpr/2025/other";
  const storage = memoryStorage(JSON.stringify({ read: [`dong:${old}`] }));
  const page = paperReadingState(storage, { [old]: current });
  assert.deepEqual(page.readKeys(), new Set([current]));

  storage.setItem(AUTHOR_PREFERENCES_KEY, JSON.stringify({ read: [`dong:${other}`] }));
  assert.equal(page.isRead(current), false);
  assert.deepEqual(page.readKeys(), new Set([other]));

  page.mark(current, true);
  storage.removeItem(AUTHOR_PREFERENCES_KEY);
  assert.equal(page.isRead(other), false);
  assert.deepEqual(page.readKeys(), new Set([current]));
});

test("the pending list persists across editions and shares state with existing read controls", () => {
  const storage = memoryStorage(), library = paperReadingState(storage);
  const first = "cvpr/2026/paper", second = "iclr/2027/id/+";
  library.addPending(first, "Vision paper", "CVPR");
  library.addPending(second, "Learning paper", "ICLR");
  const queue = paperReadingState(storage);
  const entries = new Map(queue.pendingPapers().map(paper => [paper.key, paper]));
  assert.equal(entries.size, 2);
  assert.equal(entries.get(first).label, "CVPR");
  assert.equal(entries.get(second).url, "/iclr/2027/?paper=id%2F%2B");

  queue.mark(first, true);
  assert.equal(library.isPending(first), false);
  assert.ok(library.isRead(first));
  queue.removePending(first);
  assert.ok(library.isRead(first));
  queue.removePending(second);
  assert.deepEqual(library.pendingPapers(), []);
  assert.equal(library.isRead(second), false);
});

test("restoring a pending paper keeps its original queue position across views", () => {
  const storage = memoryStorage(), queue = paperReadingState(storage);
  const key = "iclr/2027/older", newer = "cvpr/2026/newer";
  queue.addPending(key, "Older paper", "ICLR", 10);
  queue.addPending(newer, "Newer paper", "CVPR", 20);
  const original = queue.pendingPapers()[1];
  queue.mark(key, true);
  queue.addPending(key, original.title, original.label, original.addedAt);
  const detail = paperReadingState(storage);
  assert.equal(detail.isRead(key), false);
  assert.deepEqual(detail.pendingPapers().map(p => p.key), [newer, key]);
  assert.deepEqual(detail.pendingPapers()[1], original);
});

test("marking an old read record pending replaces its state and skips damaged entries", () => {
  const key = "cvpr/2025/paper";
  const storage = memoryStorage(JSON.stringify({ read: [`dong:${key}`] }));
  storage.setItem(PAPER_READING_PREFIX + "cvpr/2025/damaged", "{");
  paperReadingState(storage).addPending(key, "Paper", "CVPR");
  const reading = paperReadingState(storage);
  assert.equal(reading.isRead(key), false);
  assert.equal(reading.isPending(key), true);
  assert.deepEqual(reading.pendingPapers().map(paper => paper.key), [key]);
  reading.removePending(key);
  assert.equal(paperReadingState(storage).isRead(key), false);
});

test("author ordering moves the last author first and keeps existing preferences", () => {
  const storage = memoryStorage(), ids = ["dong", "alice", "bob"];
  const state = readingState(ids, storage);
  state.follow("alice");
  paperReadingState(storage).mark("iclr/2026/paper", true);
  state.moveAuthor("bob", 0);
  const reopened = readingState([...ids, "new"], storage);
  assert.deepEqual(reopened.authorOrder, ["bob", "dong", "alice", "new"]);
  assert.equal(reopened.follows("alice"), false);
  assert.equal(paperReadingState(storage).isRead("iclr/2026/paper"), true);
});

test("blocked or damaged storage keeps interactions usable and reports the limitation", () => {
  for (const storage of [memoryStorage("broken"), { getItem() { throw new Error("Denied"); }, setItem() { throw new Error("Full"); } }]) {
    const state = readingState(["dong"], storage);
    assert.equal(state.available, false);
    const reading = paperReadingState(storage);
    assert.equal(reading.available, false);
    reading.mark("iclr/2026/paper", true);
    assert.ok(reading.isRead("iclr/2026/paper"));
    state.follow("dong");assert.equal(state.follows("dong"), false);
  }
});

test("a queued duplicate opens its canonical paper and disappears across views when removed", () => {
  const old = "iccv/2025/old", current = "iccv/2025/new", aliases = { [old]: current };
  const storage = memoryStorage(), beforeCorrection = paperReadingState(storage);
  beforeCorrection.addPending(old, "Paper title", "ICCV");
  const queue = paperReadingState(storage, aliases), reader = paperReadingState(storage, aliases);
  assert.deepEqual(queue.pendingPapers().map(p => [p.key, p.url]), [[current, "/iccv/2025/?paper=new"]]);
  assert.equal(reader.isPending(current), true);
  reader.removePending(current);
  assert.equal(queue.isPending(old), false);
  assert.deepEqual(paperReadingState(storage, aliases).pendingPapers(), []);
  queue.mark(old, true);
  assert.deepEqual(reader.readKeys(), new Set([current]));
  reader.mark(current, false);
  assert.deepEqual(queue.readKeys(), new Set());
});

test("canonical read, pending and explicit unread each win over older duplicate states", () => {
  const old = "iccv/2025/old", middle = "iccv/2025/middle", current = "iccv/2025/new";
  const aliases = { [old]: middle, [middle]: current };
  const storage = memoryStorage(JSON.stringify({ read: ["author:" + old] }));
  const before = paperReadingState(storage), now = paperReadingState(storage, aliases);
  before.addPending(middle, "Other title", "ICCV");
  assert.deepEqual(now.readKeys(), new Set([current]));
  before.addPending(current, "Current title", "ICCV");
  assert.equal(now.isPending(old), true);
  assert.equal(now.pendingPapers()[0].title, "Current title");
  now.mark(old, false);
  assert.deepEqual(now.readKeys(), new Set());
  assert.deepEqual(now.pendingPapers(), []);
  before.mark(current, true);
  assert.equal(now.isRead(old), true);
  assert.deepEqual(now.readKeys({ includeAliases: true }), new Set([current, old, middle]));
  now.mark(old, false);
  assert.deepEqual(now.readKeys({ includeAliases: true }), new Set());
});

test("duplicate pending entries collapse to the newest and remain scoped to their edition", () => {
  const old = "iccv/2025/a", other = "iccv/2025/b", current = "iccv/2025/current";
  const storage = memoryStorage();
  storage.setItem(PAPER_READING_PREFIX + old, JSON.stringify({ title: "First", label: "ICCV", addedAt: 1 }));
  storage.setItem(PAPER_READING_PREFIX + other, JSON.stringify({ title: "Second", label: "ICCV", addedAt: 2 }));
  const reading = paperReadingState(storage, { [old]: current, [other]: current, "iccv/2026/else": current });
  assert.deepEqual(reading.pendingPapers().map(p => [p.title, p.key]), [["Second", current]]);
  assert.equal(reading.isPending("iccv/2026/else"), false);
  reading.setAliases({ [old]: other, [other]: old });
  assert.equal(reading.pendingPapers().length, 2);
});

test("journal papers assigned to a new year retain their reading and queue state", () => {
  const old = "pr/2026/paper", current = "pr/2027/paper", storage = memoryStorage();
  const before = paperReadingState(storage), after = paperReadingState(storage, { [old]: current });
  before.addPending(old, "Paper", "Pattern Recognition");
  assert.deepEqual(after.pendingPapers().map(p => p.url), ["/pr/2027/?paper=paper"]);
  before.mark(old, true);
  assert.deepEqual(after.readKeys(), new Set([current]));
  assert.deepEqual(after.readKeys({ includeAliases: true }), new Set([current, old]));
  after.mark(current, false);
  assert.equal(after.isRead(old), false);
});

test("marking read retains groups across reload, edits and undo", () => {
  const storage = memoryStorage(), reading = paperReadingState(storage);
  const a = reading.createGroup("视频"), b = reading.createGroup("复原");
  const paper = { key: "iclr/2027/example", title: "Video Restoration", label: "ICLR" };
  reading.addPending(paper.key, paper.title, paper.label, 123, [a.id]);
  reading.mark(paper.key, true);
  const reopened = paperReadingState(storage);
  assert.deepEqual(reopened.exportQueue().papers, []);
  assert.ok(reopened.readKeys().has(paper.key));
  reopened.addToGroup(paper, b.id);
  assert.ok(reading.isRead(paper.key));
  assert.equal(reading.isPending(paper.key), false);
  assert.deepEqual(reading.paperGroups(paper.key), [a.id, b.id]);
  reopened.mark(paper.key, false);
  assert.deepEqual(reading.exportQueue().papers, [{ ...paper, addedAt: 123, groupIds: [a.id, b.id] }]);
  reading.removePending(paper.key);
  reading.mark(paper.key, true);
  reading.addToGroup(paper, a.id);
  assert.ok(reading.isRead(paper.key));
});

test("personal backup restores independent favorites, history, topics and order without copying unrelated keys", async () => {
  const { personalBackup, restorePersonalBackup } = await import("../web/src/content/shared/personal-backup.mjs");
  const source = memoryStorage(), target = memoryStorage();
  const reading = paperReadingState(source), key = "cvpr/2026/test";
  const authors = readingState(["a", "b"], source);
  authors.moveAuthor("b", 0);
  authors.follow("b");
  source.setItem("other", "private");
  source.setItem("paperreading.saved-topics.v1", JSON.stringify([{ name: "Video", q: "video", venue: "", year: "", expand: true, id: "v" }]));
  reading.setHideRead(true);
  reading.setTopicMode("any");
  reading.toggleFavorite(key, "Title");
  reading.addPending(key, "Title", "CVPR", 10, [reading.createGroup("Group").id]);
  reading.mark(key, true);
  assert.ok(reading.history()[0].time > 0);
  assert.equal(reading.history(true)[0].title, "Title");
  const backup = personalBackup(source);
  assert.equal(backup.values.other, undefined);
  target.setItem("other", "keep");
  assert.equal(restorePersonalBackup(target, backup, () => false), false);
  assert.equal(restorePersonalBackup(target, backup, () => true), true);
  assert.equal(target.getItem("other"), "keep");
  assert.deepEqual(personalBackup(target), backup);
  const reopened = paperReadingState(target);
  reopened.mark(key, false);
  assert.deepEqual(reopened.history(), []);
  assert.ok(reopened.isPending(key) && reopened.isFavorite(key));
  const before = personalBackup(target);
  assert.throws(() => restorePersonalBackup(target, { ...backup, values: { ...backup.values, unrelated: "1" } }, () => true));
  assert.deepEqual(personalBackup(target), before);
  const failing = { ...target, setItem(k, v) {
    if (k === "paperreading.topic-mode.v1" && v === "all") throw Error("quota");
    target.setItem(k, v);
  } };
  backup.values["paperreading.topic-mode.v1"] = "all";
  assert.throws(() => restorePersonalBackup(failing, backup, () => true), /回滚/);
  assert.deepEqual(personalBackup(target), before);
});
