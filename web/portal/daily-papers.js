import { favoriteButton, element, portalPaperAliases, readingState } from "/reading-state.mjs";
import { renderPaperTitle } from "/paper-title.mjs";
import { readTopics, topicParams, SAVED_TOPICS_KEY } from "/saved-topics.mjs";
import { copyText } from "/author-assets/copy-text.mjs";
import { openReadingGroupMenu } from "/author-assets/reading-group-menu.mjs";
import {
  AUTHOR_PREFERENCES_KEY, HIDE_READ_PAPERS_KEY, PAPER_READING_PREFIX, PERSONAL_PREFIX, browserStorage, paperReadingState,
} from "/author-assets/paper-reading-state.mjs";

const reading = paperReadingState(browserStorage(), portalPaperAliases());
const range = document.querySelector("#daily-range");
const basis = document.querySelector("#daily-basis");
const from = document.querySelector("#daily-from");
const until = document.querySelector("#daily-until");
const followed = document.querySelector("#daily-followed");
let profiles = [], feed;
const offsetDay = (day, offset) => new Date(Date.parse(day) + offset * 86400000).toISOString().slice(0, 10);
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
  "published-online": "在线出版", published: "出版", issued: "卷期出版", added: "首次入库", created: "首次登记",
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
  body.append(element("p", `${paper.label} ${paper.year} · ${paper.day} · ${dateLabels[paper.date_type]}`, "paper-meta"), title);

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
    reading.mark(paper.key, !reading.isRead(paper.key), paper.title);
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
  actions.append(favoriteButton(reading, paper), pending, group, read);
  card.append(body, actions);
  return card;
}

function render(focused = document.activeElement) {
  const card = focused?.closest("li[data-paper-key]");
  const focusedIndex = card ? Array.from(list.children).indexOf(card) : -1;
  const index = date.selectedIndex;
  const [start, end] = bounds();
  const invalid = !start || !end || start > end || start < from.min || end > until.max;
  const entries = invalid ? [] : days.filter(entry => start <= entry.date && entry.date <= end);
  const state = readingState(profiles.map(profile => profile.id), browserStorage());
  const keys = followed.checked ? new Set(profiles.filter(p => state.follows(p.id)).flatMap(p =>
    p.papers.filter(paper => paper.identity === "verified").map(paper => paper.key))) : null;
  const papers = entries.flatMap(entry => entry.papers.map(paper => ({ ...paper, day: entry.date })))
    .filter(paper => (!keys || keys.has(paper.key)) && (!venue.value || paper.venue === venue.value)
    && (!topic.value || topicMatches?.has(paper.key))
    && (!hideRead.checked || !reading.isRead(paper.key)));
  older.disabled = index === days.length - 1;
  newer.disabled = index <= 0;
  const visible = papers.slice(0, shown);
  list.replaceChildren(...visible.map(paperCard));
  count.textContent = topicMessage ? "" : `${papers.length.toLocaleString("zh-CN")} 篇`;
  more.hidden = visible.length >= papers.length;
  empty.hidden = papers.length > 0;
  empty.textContent = invalid && range.value === "custom" ? "请选择最近 90 天内的有效起止日期。"
    : topicMessage || (basis.value && !allDays.length ? "从启用记录时开始统计，暂时没有新入库的论文。" : range.value ? "所选时间内没有符合筛选条件的论文。" : "这一天没有符合筛选条件的论文。");
  showStorageStatus();
  if (focusedIndex >= 0) {
    const current = Array.from(list.children).find(item => item.dataset.paperKey === card.dataset.paperKey);
    const sameControl = current?.querySelector(`[data-reading-action="${focused.dataset.readingAction}"]`);
    const neighbor = list.children[focusedIndex] ?? list.lastElementChild;
    (sameControl ?? neighbor?.querySelector("a") ?? hideRead).focus({ preventScroll: Boolean(sameControl) });
  }
}

function bounds() {
  if (range.value === "custom") return [from.value, until.value];
  if (!range.value) return [date.value, date.value];
  return [offsetDay(feed.through, 1 - Number(range.value)), feed.through];
}

async function selectDay(value, push = false) {
  request?.abort();
  date.value = days.some(day => day.date === value) ? value : days[0]?.date ?? "";
  document.querySelector(".daily-date").hidden = !!range.value || !days.length;
  document.querySelector("#daily-custom").hidden = range.value !== "custom";
  const [start, end] = bounds();
  shown = pageSize;
  if (push) {
    const url = new URL(location.href);
    for (const [key, val] of Object.entries({ date: range.value ? "" : date.value, basis: basis.value,
      range: range.value, from: range.value === "custom" ? start : "", until: range.value === "custom" ? end : "",
      followed: followed.checked ? "1" : "" })) {
      if (val) url.searchParams.set(key, val);
      else url.searchParams.delete(key);
    }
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
  if (selectedTopic && days.length && start && end && start <= end && start >= from.min && end <= until.max) {
    const active = new AbortController();
    request = active;
    const params = topicParams(selectedTopic);
    params.set("daily", end);
    if (start !== end) params.set("since", start);
    if (basis.value) params.set("basis", basis.value);
    topicMessage = "正在筛选论文…";
    render();
    try {
      const response = await fetch(`/api/library-search?${params}`,
        { signal: AbortSignal.any([active.signal, AbortSignal.timeout(120_000)]) });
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
  allDays = basis.value ? feed.added ?? [] : feed.days;
  const latest = allDays[0]?.date ?? "暂无记录";
  document.querySelector("#daily-through").textContent = "更新至 " + feed.through + "（UTC） · 最近记录 " + latest;
  days = venue.value ? allDays.filter(entry => entry.papers.some(paper => paper.venue === venue.value)) : allDays;
  date.replaceChildren(...days.map(entry => new Option(entry.date, entry.date)));
  selectDay(day, push);
}

function restoreLocation() {
  const params = new URL(location.href).searchParams;
  range.value = ["7", "30", "custom"].includes(params.get("range")) ? params.get("range") : "";
  basis.value = params.get("basis") === "added" ? "added" : "";
  followed.checked = !followed.disabled && params.get("followed") === "1";
  from.value = params.get("from") || offsetDay(feed.through, -6);
  until.value = params.get("until") || feed.through;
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

for (const filter of [range, basis, from, until, followed]) {
  filter.addEventListener("change", () => selectVenue(date.value, true));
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
window.addEventListener("popstate", () => { if (feed) restoreLocation(); });
window.addEventListener("pageshow", event => {
  if (!event.persisted || !feed) return;
  hideRead.checked = reading.hideRead;
  restoreLocation();
});
window.addEventListener("storage", event => {
  if (feed && (event.key === null || event.key === SAVED_TOPICS_KEY)) restoreLocation();
  if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY || event.key === HIDE_READ_PAPERS_KEY
      || event.key.startsWith(PAPER_READING_PREFIX) || event.key?.startsWith(PERSONAL_PREFIX)) refreshReading();
});

fetch("/daily-papers/feed.json").then(response => {
  if (!response.ok) throw new Error("Daily Papers unavailable");
  return response.json();
}).then(data => {
  feed = data;
  from.min = until.min = offsetDay(feed.through, -89);
  from.max = until.max = feed.through;
  const venues = new Map();
  for (const day of [...feed.days, ...(feed.added ?? [])]) {
    for (const paper of day.papers) venues.set(paper.venue, paper.label);
  }
  for (const [key, label] of [...venues].sort((a, b) => a[1].localeCompare(b[1]))) venue.add(new Option(label, key));
  hideRead.checked = reading.hideRead;
  document.querySelector("#daily-controls").hidden = false;
  restoreLocation();
  fetch("/authors.json").then(response => response.json()).then(data => {
    profiles = data.authors;
    followed.disabled = false;
    if (new URLSearchParams(location.search).has("followed")) restoreLocation();
  }).catch(() => { followed.parentElement.title = "作者索引暂不可用"; });
}).catch(() => { empty.textContent = "论文列表加载失败，请刷新页面重试。"; });
