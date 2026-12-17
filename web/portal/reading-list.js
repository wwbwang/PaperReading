import { favoriteButton, bindFilterHistory, element, portalPaperAliases } from "/reading-state.mjs";
import { AUTHOR_PREFERENCES_KEY, browserStorage, paperReadingState, PAPER_READING_PREFIX, PERSONAL_PREFIX, READING_GROUPS_KEY } from "/author-assets/paper-reading-state.mjs";
import { openReadingGroupMenu } from "/author-assets/reading-group-menu.mjs";

import { renderPaperTitle } from "/paper-title.mjs";
import { copyText } from "/author-assets/copy-text.mjs";

const reading = paperReadingState(browserStorage(), portalPaperAliases());
const list = document.querySelector("#reading-list");
const empty = document.querySelector("#reading-empty");
const count = document.querySelector("#reading-count");
const status = document.querySelector("#storage-status");
const feedback = document.querySelector("#reading-feedback");
const feedbackText = document.querySelector("#reading-feedback-text");
const undo = document.querySelector("#undo-reading");
const groupSelect = document.querySelector("#reading-group");
const query = document.querySelector("#reading-query");
const recover = document.querySelector("#recover-reading");
const renameGroup = document.querySelector("#rename-reading-group");
const deleteGroup = document.querySelector("#delete-reading-group");
const returnFocusKey = "paperreadingQueueReturnFocus";
let selectedGroup = "";
let lastAction = null;
let focusBeforeFeedback;
let all, groups;

function canUndo() {
  if (!lastAction) return false;
  const { paper, action, groupId } = lastAction;
  if (action === "ungroup") return reading.isPending(paper.key) && groups.some(group => group.id === groupId)
    && !reading.paperGroups(paper.key).includes(groupId);
  return !reading.isPending(paper.key) && reading.isRead(paper.key) === (action === "read");
}

function restorePaperFocus() {
  const { [returnFocusKey]: target, ...state } = history.state ?? {};
  if (!target) return;
  history.replaceState(state, "");
  const findLink = key => key && list.querySelector(`[data-paper-key="${CSS.escape(key)}"] h2 a`);
  const link = findLink(target.paper) || findLink(target.neighbor);
  (link || groupSelect).focus({ preventScroll: true });
}

function paperCard(paper, groups) {
  const card = element("li", undefined, "paper-item");
  card.dataset.paperKey = paper.key;
  const body = element("div");
  const title = element("h2");
  const link = element("a");
  renderPaperTitle(link, paper.title);
  link.href = paper.url;
  link.dataset.readingAction = "open";
  link.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const neighbor = card.nextElementSibling ?? card.previousElementSibling;
    history.replaceState({ ...history.state, [returnFocusKey]: { paper: paper.key, neighbor: neighbor?.dataset.paperKey } }, "");
  });
  const copy = element("button", "复制题目", "copy-title");
  copy.type = "button";
  copy.dataset.readingAction = "copy";
  copy.setAttribute("aria-label", `复制题目 · ${paper.title}`);
  copy.setAttribute("aria-live", "polite");
  copy.addEventListener("click", async () => {
    try { await copyText(paper.title); copy.textContent = "已复制"; }
    catch { copy.textContent = "复制失败，重试"; }
  });
  title.append(link, copy);
  body.append(element("p", `${paper.label} ${paper.key.split("/")[1]}`, "paper-meta"), title);
  const names = groups.filter(group => paper.groupIds.includes(group.id)).map(group => group.name);
  if (names.length) body.append(element("p", names.join(" · "), "paper-meta reading-group-names"));

  const actions = element("div", undefined, "reading-actions");
  const group = element("button", "分组");
  group.type = "button";
  group.dataset.readingAction = "group";
  const groupMenu = event => openReadingGroupMenu(event, reading, paper, () => refresh(group));
  card.addEventListener("contextmenu", groupMenu);
  group.addEventListener("click", groupMenu);
  actions.append(favoriteButton(reading, paper), group);
  if (selectedGroup && selectedGroup !== "ungrouped") {
    const remove = element("button", "移出本组");
    remove.type = "button";
    remove.dataset.readingAction = "ungroup";
    remove.addEventListener("click", () => {
      if (reading.paperGroups(paper.key).includes(selectedGroup)) {
        reading.removeFromGroup(paper.key, selectedGroup);
        lastAction = { action: "ungroup", paper, groupId: selectedGroup };
      }
      refresh(remove);
    });
    actions.append(remove);
  }
  for (const [action, label, update] of [
    ["read", "标为已读", () => reading.mark(paper.key, true, paper.title)],
    ["remove", "移出待阅读", () => reading.removePending(paper.key)],
  ]) {
    const button = element("button", label);
    button.type = "button";
    button.dataset.readingAction = action;
    button.setAttribute("aria-label", `${label} · ${paper.title}`);
    button.addEventListener("click", () => {
      if (reading.isPending(paper.key)) {
        update();
        lastAction = { action, paper };
      }
      refresh(button);
    });
    actions.append(button);
  }
  card.append(body, actions);
  return card;
}

function loadCollection() {
  all = reading.pendingPapers();
  groups = reading.groups();
  const groupCounts = new Map();
  for (const paper of all) for (const id of paper.groupIds) groupCounts.set(id, (groupCounts.get(id) ?? 0) + 1);
  groupSelect.replaceChildren(
    new Option(`全部待阅读（${all.length}）`, ""),
    new Option(`未分组（${all.filter(paper => !paper.groupIds.length).length}）`, "ungrouped"),
    ...groups.map(group => new Option(`${group.name}（${groupCounts.get(group.id) ?? 0}）`, group.id)),
  );
}

function refresh(focused) {
  loadCollection();
  render(focused);
}

function render(focused = document.activeElement) {
  const previousCard = focused?.closest("li[data-paper-key]");
  const index = previousCard ? Array.from(list.children).indexOf(previousCard) : -1;
  const currentGroup = groups.find(group => group.id === selectedGroup);
  if (!currentGroup && selectedGroup !== "ungrouped") selectedGroup = "";
  groupSelect.value = selectedGroup;
  renameGroup.hidden = deleteGroup.hidden = !currentGroup;
  const grouped = currentGroup ? all.filter(paper => paper.groupIds.includes(currentGroup.id))
    : selectedGroup === "ungrouped" ? all.filter(paper => !paper.groupIds.length) : all;
  const terms = query.value.normalize("NFKC").toLowerCase().trim().split(/\s+/u).filter(Boolean);
  const papers = !terms.length ? grouped : grouped.filter(paper => {
    const text = `${paper.title} ${paper.label} ${paper.key.split("/")[1]}`.normalize("NFKC").toLowerCase();
    return terms.every(term => text.includes(term));
  });
  count.textContent = terms.length ? `匹配 ${papers.length} 篇 · 当前分组共 ${grouped.length} 篇`
    : `${papers.length.toLocaleString("zh-CN")} 篇 · 按加入时间倒序`;
  document.querySelector("#queue-search").hidden = !all.length && !query.value;
  status.textContent = reading.available ? "" : "浏览器存储不可用，待阅读状态可能无法保存或同步。";
  if (!canUndo()) lastAction = null;
  feedback.hidden = !lastAction;
  if (lastAction) {
    const label = { read: "已标为已读", remove: "已移出待阅读", ungroup: "已移出本组" }[lastAction.action];
    const message = `${label} · ${lastAction.paper.title}`;
    if (feedbackText.textContent !== message) feedbackText.textContent = message;
    feedbackText.title = message;
    undo.setAttribute("aria-label", `撤销 · ${lastAction.paper.title}`);
  }
  empty.hidden = papers.length > 0;
  if (!papers.length) {
    const noMatches = grouped.length > 0;
    empty.querySelector("strong").textContent = noMatches ? "没有匹配的论文" : all.length ? "这个分组还没有论文" : "还没有待阅读的论文";
    empty.querySelector("p").textContent = noMatches ? "试试题目中的其他词，或按会议、期刊名称查找。"
      : all.length ? "可以在待阅读论文旁点击「分组」整理清单。" : "在论文上点击「待阅读」，就能在这里继续阅读。";
    empty.querySelector("a").hidden = Boolean(all.length);
    recover.hidden = !all.length;
    recover.dataset.action = noMatches ? "clear" : "all";
    recover.textContent = noMatches ? "清除搜索" : "查看全部待阅读";
  }
  list.replaceChildren(...papers.map(paper => paperCard(paper, groups)));
  if (index < 0) return;
  const current = Array.from(list.children).find(card => card.dataset.paperKey === previousCard.dataset.paperKey);
  const action = focused.dataset.readingAction;
  const next = list.children[index] ?? list.lastElementChild;
  const target = (current ?? next)?.querySelector(`[data-reading-action="${action}"]`)
    ?? next?.querySelector("a") ?? (lastAction ? undo : empty.querySelector("button:not([hidden]), a:not([hidden])"));
  target?.focus({ preventScroll: Boolean(current) });
}

undo.addEventListener("click", () => {
  if (!canUndo()) { refresh(); return; }
  const { paper, action, groupId } = lastAction;
  lastAction = null;
  if (action === "ungroup") reading.addToGroup(paper, groupId);
  else reading.addPending(paper.key, paper.title, paper.label, paper.addedAt, paper.groupIds);
  refresh();
  const card = list.querySelector(`[data-paper-key="${CSS.escape(paper.key)}"]`);
  const control = card?.querySelector(`[data-reading-action="${action}"]`) ?? card?.querySelector("a");
  (control ?? groupSelect).focus();
});
feedback.addEventListener("focusin", event => {
  if (!feedback.contains(event.relatedTarget)) focusBeforeFeedback = event.relatedTarget;
});
document.querySelector("#dismiss-reading-feedback").addEventListener("click", () => {
  lastAction = null;
  feedback.hidden = true;
  (focusBeforeFeedback?.isConnected ? focusBeforeFeedback : groupSelect).focus({ preventScroll: true });
});

loadCollection();
const updateFilters = bindFilterHistory("paperreadingQueue", query, {
  read: () => ({ group: selectedGroup, query: query.value }),
  apply(filters) {
    selectedGroup = filters.group ?? "";
    query.value = typeof filters.query === "string" ? filters.query : "";
    render();
  },
});
restorePaperFocus();
groupSelect.addEventListener("change", () => {
  selectedGroup = groupSelect.value;
  updateFilters();
});
recover.addEventListener("click", () => {
  const clear = recover.dataset.action === "clear";
  if (!clear) selectedGroup = "";
  query.value = "";
  updateFilters();
  (clear ? query : groupSelect).focus();
});
document.querySelector("#create-reading-group").addEventListener("click", () => {
  const name = window.prompt("分组名称");
  if (name === null) return;
  const group = reading.createGroup(name);
  if (!group) { window.alert("请输入非空且未使用的分组名称。"); return; }
  selectedGroup = group.id;
  loadCollection();
  updateFilters();
  groupSelect.focus();
});
renameGroup.addEventListener("click", () => {
  const group = reading.groups().find(group => group.id === selectedGroup);
  if (!group) return;
  const name = window.prompt("新的分组名称", group.name);
  if (name === null) return;
  if (!reading.renameGroup(group.id, name)) { window.alert("请输入非空且未使用的分组名称。"); return; }
  refresh();
});
deleteGroup.addEventListener("click", () => {
  const group = reading.groups().find(group => group.id === selectedGroup);
  if (!group || !window.confirm(`删除分组「${group.name}」？组内论文会保留在待阅读中。`)) return;
  reading.deleteGroup(group.id);
  selectedGroup = "";
  loadCollection();
  updateFilters();
  groupSelect.focus();
});

const backupFile = document.querySelector("#reading-backup-file");
const transferStatus = document.querySelector("#reading-transfer-status");
document.querySelector("#export-reading").addEventListener("click", () => {
  const backup = reading.exportQueue();
  const url = URL.createObjectURL(new Blob([JSON.stringify(backup, null, 2)], { type: "application/json" }));
  const link = element("a");
  link.href = url;
  link.download = "paperreading-reading-list.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  transferStatus.textContent = `已导出全部待阅读清单，共 ${backup.papers.length} 篇论文和 ${backup.groups.length} 个分组。`;
});
document.querySelector("#import-reading").addEventListener("click", () => backupFile.click());
backupFile.addEventListener("change", async () => {
  const file = backupFile.files[0];
  backupFile.value = "";
  if (!file) return;
  try {
    const data = JSON.parse(await file.text());
    const { added, merged, skipped, groups } = reading.importQueue(data);
    refresh();
    transferStatus.textContent = `新增 ${added} 篇待阅读及 ${groups} 个分组，合并 ${merged} 篇已有论文${skipped ? `，保留 ${skipped} 篇的已读状态` : ""}。`;
  } catch (error) {
    transferStatus.textContent = error instanceof SyntaxError ? "文件不是有效的 JSON。" : error.message;
  }
});

window.addEventListener("storage", event => {
  if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY || event.key === READING_GROUPS_KEY
    || event.key.startsWith(PAPER_READING_PREFIX) || event.key?.startsWith(PERSONAL_PREFIX)) refresh();
});
window.addEventListener("pageshow", event => {
  if (!event.persisted) return;
  refresh();
  restorePaperFocus();
});
