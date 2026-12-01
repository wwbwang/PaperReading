import { element, portalPaperAliases } from "/reading-state.mjs";
import { AUTHOR_PREFERENCES_KEY, browserStorage, paperReadingState, PAPER_READING_PREFIX, READING_GROUPS_KEY } from "/author-assets/paper-reading-state.mjs";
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
const renameGroup = document.querySelector("#rename-reading-group");
const deleteGroup = document.querySelector("#delete-reading-group");
let selectedGroup = "";
let lastAction = null;

function canUndo() {
  return lastAction && !reading.isPending(lastAction.paper.key)
    && reading.isRead(lastAction.paper.key) === (lastAction.action === "read");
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
  const groupMenu = event => openReadingGroupMenu(event, reading, paper, () => render(group));
  card.addEventListener("contextmenu", groupMenu);
  group.addEventListener("click", groupMenu);
  actions.append(group);
  if (selectedGroup && selectedGroup !== "ungrouped") {
    const remove = element("button", "移出本组");
    remove.type = "button";
    remove.dataset.readingAction = "ungroup";
    remove.addEventListener("click", () => {
      reading.removeFromGroup(paper.key, selectedGroup);
      render(remove);
    });
    actions.append(remove);
  }
  for (const [action, label, update] of [
    ["read", "标为已读", () => reading.mark(paper.key, true)],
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
      render(button);
    });
    actions.append(button);
  }
  card.append(body, actions);
  return card;
}

function render(focused = document.activeElement) {
  const previousCard = focused?.closest("li[data-paper-key]");
  const index = previousCard ? Array.from(list.children).indexOf(previousCard) : -1;
  const all = reading.pendingPapers();
  const groups = reading.groups();
  const ungrouped = all.filter(paper => !paper.groupIds.length);
  const groupCounts = new Map();
  for (const paper of all) for (const id of paper.groupIds) groupCounts.set(id, (groupCounts.get(id) ?? 0) + 1);
  const currentGroup = groups.find(group => group.id === selectedGroup);
  if (!currentGroup && selectedGroup !== "ungrouped") selectedGroup = "";
  groupSelect.replaceChildren(
    new Option(`全部待阅读（${all.length}）`, ""),
    new Option(`未分组（${ungrouped.length}）`, "ungrouped"),
    ...groups.map(group => new Option(`${group.name}（${groupCounts.get(group.id) ?? 0}）`, group.id)),
  );
  groupSelect.value = selectedGroup;
  renameGroup.hidden = deleteGroup.hidden = !currentGroup;
  const papers = currentGroup ? all.filter(paper => paper.groupIds.includes(currentGroup.id))
    : selectedGroup === "ungrouped" ? ungrouped : all;
  count.textContent = `${papers.length.toLocaleString("zh-CN")} 篇 · 按加入时间倒序`;
  status.textContent = reading.available ? "" : "浏览器存储不可用，待阅读状态可能无法保存或同步。";
  if (!canUndo()) lastAction = null;
  feedback.hidden = !lastAction;
  feedbackText.textContent = lastAction ? (lastAction.action === "read" ? "已标为已读" : "已移出待阅读") : "";
  if (lastAction) undo.setAttribute("aria-label", `撤销 · ${lastAction.paper.title}`);
  empty.hidden = papers.length > 0;
  empty.querySelector("strong").textContent = selectedGroup ? "此分组没有论文" : "还没有待阅读的论文";
  list.replaceChildren(...papers.map(paper => paperCard(paper, groups)));
  if (index < 0) return;
  const current = Array.from(list.children).find(card => card.dataset.paperKey === previousCard.dataset.paperKey);
  const action = focused.dataset.readingAction;
  const next = list.children[index] ?? list.lastElementChild;
  const target = (current ?? next)?.querySelector(`[data-reading-action="${action}"]`)
    ?? next?.querySelector("a") ?? (lastAction ? undo : empty.querySelector("a"));
  target?.focus({ preventScroll: Boolean(current) });
}

undo.addEventListener("click", () => {
  if (!canUndo()) { render(); return; }
  const { paper, action } = lastAction;
  lastAction = null;
  reading.addPending(paper.key, paper.title, paper.label, paper.addedAt, paper.groupIds);
  render();
  list.querySelector(`[data-paper-key="${CSS.escape(paper.key)}"] [data-reading-action="${action}"]`)?.focus();
});

groupSelect.addEventListener("change", () => {
  selectedGroup = groupSelect.value;
  render();
});
document.querySelector("#create-reading-group").addEventListener("click", () => {
  const name = window.prompt("分组名称");
  if (name === null) return;
  const group = reading.createGroup(name);
  if (!group) { window.alert("请输入非空且未使用的分组名称。"); return; }
  selectedGroup = group.id;
  render();
  groupSelect.focus();
});
renameGroup.addEventListener("click", () => {
  const group = reading.groups().find(group => group.id === selectedGroup);
  if (!group) return;
  const name = window.prompt("新的分组名称", group.name);
  if (name === null) return;
  if (!reading.renameGroup(group.id, name)) { window.alert("请输入非空且未使用的分组名称。"); return; }
  render();
});
deleteGroup.addEventListener("click", () => {
  const group = reading.groups().find(group => group.id === selectedGroup);
  if (!group || !window.confirm(`删除分组「${group.name}」？组内论文会保留在待阅读中。`)) return;
  reading.deleteGroup(group.id);
  selectedGroup = "";
  render();
  groupSelect.focus();
});

window.addEventListener("storage", event => {
  if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY || event.key === READING_GROUPS_KEY
    || event.key.startsWith(PAPER_READING_PREFIX)) render();
});
window.addEventListener("pageshow", event => { if (event.persisted) render(); });
render();
