import { element, portalPaperAliases } from "/reading-state.mjs";
import { renderPaperTitle } from "/paper-title.mjs";
import { readTopics, topicParams, SAVED_TOPICS_KEY } from "/saved-topics.mjs";
import { copyText } from "/author-assets/copy-text.mjs";
import { openReadingGroupMenu } from "/author-assets/reading-group-menu.mjs";
import {
  AUTHOR_PREFERENCES_KEY, HIDE_READ_PAPERS_KEY, PAPER_READING_PREFIX, browserStorage, paperReadingState,
} from "/author-assets/paper-reading-state.mjs";

const reading = paperReadingState(browserStorage(), portalPaperAliases());
const date = document.querySelector("#daily-date");
const venue = document.querySelector("#daily-venue");
const topic = document.querySelector("#daily-topic");
const older = document.querySelector("#daily-older");
const newer = document.querySelector("#daily-newer");
const hideRead = document.querySelector("#daily-hide-read");
const list = document.querySelector("#daily-list");
const count = document.querySelector("#daily-count");
const more = document.querySelector("#daily-more");
const empty = document.querySelector("#daily-empty");
const retry = document.querySelector("#daily-retry");
const storageStatus = document.querySelector("#daily-storage-status");
const dateLabels = {
  "published-online": "在线出版", published: "出版", issued: "出版", created: "首次登记",
};
const pageSize = 30;
const viewKey = "paperreadingDaily";
let allDays = [], days = [];
let shown = pageSize;
let request;
let topicMatches = null;
let topicMessage = "";

function showStorageStatus() {
  storageStatus.textContent = reading.available ? "" : "浏览器存储不可用，阅读状态仅在当前页面有效。";
}

function saveView(position = {}) {
  const view = { date: date.value, venue: venue.value, topic: topic.value, shown, ...position };
  history.replaceState({ ...history.state, [viewKey]: view }, "");
}

function paperCard(paper) {
  const card = element("li", undefined, "paper-item");
  card.dataset.paperKey = paper.key;
  const body = element("div");
  const title = element("h2");
  const link = element("a");
  renderPaperTitle(link, paper.title);
  link.dataset.readingAction = "open";
  const id = paper.key.split("/").slice(2).join("/");
  link.href = `/${paper.venue}/${paper.year}/?paper=${encodeURIComponent(id)}`;
  link.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    saveView({ paper: paper.key, offset: card.getBoundingClientRect().top });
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
  body.append(element("p", `${paper.label} ${paper.year} · ${dateLabels[paper.date_type]}`, "paper-meta"), title);

  const actions = element("div", undefined, "reading-actions");
  const pending = element("button", undefined, "read-button");
  const read = element("button", undefined, "read-button");
  pending.dataset.readingAction = "pending";
  read.dataset.readingAction = "read";
  function updateButtons() {
    const isPending = reading.isPending(paper.key), isRead = reading.isRead(paper.key);
    pending.textContent = isPending ? "✓ 待阅读" : "待阅读";
    read.textContent = isRead ? "✓ 已阅读" : "标为已读";
    pending.setAttribute("aria-pressed", isPending);
    pending.setAttribute("aria-label", `${isPending ? "移出待阅读" : "加入待阅读"} · ${paper.title}`);
    read.setAttribute("aria-pressed", isRead);
    read.setAttribute("aria-label", `${isRead ? "撤销已读" : "标为已读"} · ${paper.title}`);
    showStorageStatus();
  }
  pending.type = read.type = "button";
  pending.addEventListener("click", () => {
    if (reading.isPending(paper.key)) reading.removePending(paper.key);
    else reading.addPending(paper.key, paper.title, paper.label);
    updateButtons();
  });
  read.addEventListener("click", () => {
    reading.mark(paper.key, !reading.isRead(paper.key));
    if (hideRead.checked) render(read);
    else updateButtons();
  });
  updateButtons();
  const group = element("button", "分组", "read-button");
  group.type = "button";
  group.dataset.readingAction = "group";
  const groupMenu = event => openReadingGroupMenu(event, reading, paper, () => {
    if (hideRead.checked) render(group);
    else updateButtons();
  });
  card.addEventListener("contextmenu", groupMenu);
  group.addEventListener("click", groupMenu);
  actions.append(pending, group, read);
  card.append(body, actions);
  return card;
}

function render(focused = document.activeElement) {
  const card = focused?.closest("li[data-paper-key]");
  const focusedIndex = card ? Array.from(list.children).indexOf(card) : -1;
  const index = date.selectedIndex;
  const selected = days[index];
  if (!selected) return;
  const papers = selected.papers.filter(paper => (!venue.value || paper.venue === venue.value)
    && (!topic.value || topicMatches?.has(paper.key))
    && (!hideRead.checked || !reading.isRead(paper.key)));
  older.disabled = index === days.length - 1;
  newer.disabled = index === 0;
  const visible = papers.slice(0, shown);
  list.replaceChildren(...visible.map(paperCard));
  count.textContent = topicMessage ? "" : `${papers.length.toLocaleString("zh-CN")} 篇`;
  more.hidden = visible.length >= papers.length;
  empty.hidden = papers.length > 0;
  empty.textContent = topicMessage || "这一天没有符合筛选条件的论文。";
  showStorageStatus();
  if (focusedIndex >= 0) {
    const current = Array.from(list.children).find(item => item.dataset.paperKey === card.dataset.paperKey);
    const sameControl = current?.querySelector(`[data-reading-action="${focused.dataset.readingAction}"]`);
    const neighbor = list.children[focusedIndex] ?? list.lastElementChild;
    (sameControl ?? neighbor?.querySelector("a") ?? hideRead).focus({ preventScroll: Boolean(sameControl) });
  }
}

async function selectDay(value, push = false) {
  request?.abort();
  date.value = days.some(day => day.date === value) ? value : days[0].date;
  shown = pageSize;
  if (push) {
    const url = new URL(location.href);
    url.searchParams.set("date", date.value);
    if (venue.value) url.searchParams.set("venue", venue.value);
    else url.searchParams.delete("venue");
    if (topic.value) url.searchParams.set("topic", topic.value);
    else url.searchParams.delete("topic");
    if (url.href !== location.href) history.pushState(null, "", url);
  }
  const saved = push ? null : history.state?.[viewKey];
  const view = saved?.date === date.value && saved.venue === venue.value && (saved.topic ?? "") === topic.value ? saved : null;
  if (Number.isSafeInteger(view?.shown) && view.shown > pageSize) shown = view.shown;
  const selectedTopic = readTopics().find(entry => entry.id === topic.value);
  topicMatches = null;
  topicMessage = "";
  retry.hidden = true;
  if (selectedTopic) {
    const active = new AbortController();
    request = active;
    const params = topicParams(selectedTopic);
    params.set("daily", date.value);
    topicMessage = "正在筛选当日论文…";
    render();
    try {
      const response = await fetch(`/api/library-search?${params}`,
        { signal: AbortSignal.any([active.signal, AbortSignal.timeout(15_000)]) });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const { keys } = await response.json();
      if (active.signal.aborted) return;
      topicMatches = new Set(keys);
      topicMessage = "";
    } catch {
      if (active.signal.aborted) return;
      topicMessage = "主题筛选暂时不可用，请重试。";
      retry.hidden = false;
    }
  }
  render();
  if (view?.paper && Number.isFinite(view.offset)) {
    const card = list.querySelector(`[data-paper-key="${CSS.escape(view.paper)}"]`);
    if (!card) return;
    window.scrollTo({ top: window.scrollY + card.getBoundingClientRect().top - view.offset, behavior: "instant" });
    card.querySelector("h2 a").focus({ preventScroll: true });
  }
}

function selectVenue(day, push) {
  days = venue.value ? allDays.filter(entry => entry.papers.some(paper => paper.venue === venue.value)) : allDays;
  date.replaceChildren(...days.map(entry => new Option(entry.date, entry.date)));
  selectDay(day, push);
}

function restoreLocation() {
  const params = new URL(location.href).searchParams;
  venue.value = params.get("venue") ?? "";
  if (venue.selectedIndex === -1) venue.selectedIndex = 0;
  const topics = readTopics();
  topic.replaceChildren(new Option("全部主题", ""), ...topics.map(entry => new Option(entry.name, entry.id)));
  topic.value = topics.some(entry => entry.id === params.get("topic")) ? params.get("topic") : "";
  selectVenue(params.get("date"), false);
}

function refreshReading() {
  hideRead.checked = reading.hideRead;
  render();
}

date.addEventListener("change", () => selectDay(date.value, true));
older.addEventListener("click", () => selectDay(days[date.selectedIndex + 1].date, true));
newer.addEventListener("click", () => selectDay(days[date.selectedIndex - 1].date, true));
venue.addEventListener("change", () => selectVenue(date.value, true));
topic.addEventListener("change", () => selectDay(date.value, true));
retry.addEventListener("click", () => selectDay(date.value));
hideRead.addEventListener("change", () => {
  reading.setHideRead(hideRead.checked);
  shown = pageSize;
  saveView();
  render();
});
more.addEventListener("click", () => {
  const firstNew = list.children.length;
  shown += pageSize;
  saveView();
  render();
  list.children[firstNew]?.querySelector("a")?.focus();
});
window.addEventListener("popstate", () => { if (allDays.length) restoreLocation(); });
window.addEventListener("pageshow", event => {
  if (!event.persisted || !allDays.length) return;
  hideRead.checked = reading.hideRead;
  restoreLocation();
});
window.addEventListener("storage", event => {
  if (allDays.length && (event.key === null || event.key === SAVED_TOPICS_KEY)) restoreLocation();
  if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY || event.key === HIDE_READ_PAPERS_KEY
      || event.key.startsWith(PAPER_READING_PREFIX)) refreshReading();
});

fetch("/daily-papers/feed.json").then(response => {
  if (!response.ok) throw new Error("Daily Papers unavailable");
  return response.json();
}).then(feed => {
  allDays = feed.days;
  document.querySelector("#daily-through").textContent = `更新至 ${feed.through}（UTC）`;
  if (!allDays.length) { empty.textContent = "最近 90 天暂无有明确日期的本地论文。"; return; }
  const venues = new Map();
  for (const day of allDays) {
    for (const paper of day.papers) venues.set(paper.venue, paper.label);
  }
  for (const [key, label] of [...venues].sort((a, b) => a[1].localeCompare(b[1]))) venue.add(new Option(label, key));
  hideRead.checked = reading.hideRead;
  document.querySelector("#daily-controls").hidden = false;
  restoreLocation();
}).catch(() => { empty.textContent = "论文列表加载失败，请刷新页面重试。"; });
