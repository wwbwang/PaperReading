import { element, portalPaperAliases } from "/reading-state.mjs";
import { AUTHOR_PREFERENCES_KEY, browserStorage, paperReadingState, PAPER_READING_PREFIX } from "/author-assets/paper-reading-state.mjs";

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
let lastAction = null;

function canUndo() {
  return lastAction && !reading.isPending(lastAction.paper.key)
    && reading.isRead(lastAction.paper.key) === (lastAction.action === "read");
}

function paperCard(paper) {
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

  const actions = element("div", undefined, "reading-actions");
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
  const papers = reading.pendingPapers();
  count.textContent = `${papers.length.toLocaleString("zh-CN")} 篇 · 按加入时间倒序`;
  status.textContent = reading.available ? "" : "浏览器存储不可用，待阅读状态可能无法保存或同步。";
  if (!canUndo()) lastAction = null;
  feedback.hidden = !lastAction;
  feedbackText.textContent = lastAction ? (lastAction.action === "read" ? "已标为已读" : "已移出待阅读") : "";
  if (lastAction) undo.setAttribute("aria-label", `撤销 · ${lastAction.paper.title}`);
  empty.hidden = papers.length > 0;
  list.replaceChildren(...papers.map(paperCard));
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
  reading.addPending(paper.key, paper.title, paper.label, paper.addedAt);
  render();
  list.querySelector(`[data-paper-key="${CSS.escape(paper.key)}"] [data-reading-action="${action}"]`)?.focus();
});

window.addEventListener("storage", event => {
  if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY || event.key.startsWith(PAPER_READING_PREFIX)) render();
});
window.addEventListener("pageshow", event => { if (event.persisted) render(); });
render();
