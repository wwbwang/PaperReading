import { browserStorage, paperReadingState, AUTHOR_PREFERENCES_KEY, HIDE_READ_PAPERS_KEY, PAPER_READING_PREFIX, PERSONAL_PREFIX } from "/author-assets/paper-reading-state.mjs";
import { openReadingGroupMenu } from "/author-assets/reading-group-menu.mjs";
import { copyText } from "/author-assets/copy-text.mjs";
import { element, portalPaperAliases, readingState } from "./reading-state.mjs";
import { reflowAbstractText, unwrapLatexAbstract } from "/author-assets/abstract-math.mjs";
import { renderPaperTitle } from "./paper-title.mjs";
import { readTopics, writeTopics, topicParams, SAVED_TOPICS_KEY } from "./saved-topics.mjs";

const form = document.querySelector("#paper-search-form");
const facets = ["area", "method", "presentation", "award", "decision"];
const filters = [...facets, "evidence", "sort"];
const query = form.elements.q;
const venue = form.elements.venue;
const year = form.elements.year;
const expand = form.elements.expand;
const author = form.elements.author;
const description = document.querySelector("#paper-search-description");
const allFields = description.textContent;

function updateScope() {
  expand.disabled = author.value === "1";
  description.textContent = expand.disabled ? "姓名中的多个词须属于同一位作者，支持部分匹配和姓在前。" : allFields;
}
author.addEventListener("change", updateScope);
const status = document.querySelector("#paper-search-status");
const results = document.querySelector("#paper-search-results");
const pagination = document.querySelector("#paper-search-pagination");
const previous = document.querySelector("#paper-search-previous");
const next = document.querySelector("#paper-search-next");
const labels = new Map();
let pending;
let page = 1;
const topicSelect = document.querySelector("#saved-topic");
const topicName = document.querySelector("#saved-topic-name");
const topicStatus = document.querySelector("#saved-topic-status");
const applyTopic = document.querySelector("#apply-topic");
const deleteTopic = document.querySelector("#delete-topic");

function refreshTopics(selected = topicSelect.value) {
  const topics = readTopics();
  topicSelect.replaceChildren(new Option(topics.length ? "选择主题" : "暂无关注主题", ""),
    ...topics.map(topic => new Option(topic.name, topic.id)));
  topicSelect.value = topics.some(topic => topic.id === selected) ? selected : "";
  applyTopic.disabled = deleteTopic.disabled = !topicSelect.value;
}

function changeTopics(topics, selected, message) {
  try {
    writeTopics(topics);
    refreshTopics(selected);
    topicStatus.textContent = message;
  } catch { topicStatus.textContent = "无法保存关注主题，请检查浏览器存储。"; }
}

topicSelect.addEventListener("change", () => {
  applyTopic.disabled = deleteTopic.disabled = !topicSelect.value;
});
document.querySelector("#save-topic").addEventListener("click", () => {
  const q = query.value.trim();
  if ((!q && !facets.some(key => form.elements[key].value)) || q.split(/\s+/).length > 16) {
    topicStatus.textContent = "请输入搜索词或选择方向、技术、展示、录取状态或奖项，搜索词最多 16 个。";
    query.focus();
    return;
  }
  const name = topicName.value.trim() || [q, ...facets.filter(key => form.elements[key].value)
    .map(key => form.elements[key].selectedOptions[0].textContent)].filter(Boolean).join(" · ").slice(0, 80);
  const topics = readTopics();
  const existing = topics.find(topic => topic.name === name);
  const id = existing?.id ?? Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(36)).join("-");
  const saved = { id, name, q, venue: venue.value, year: year.value, author: author.value === "1", expand: !expand.disabled && expand.checked };
  for (const key of filters) saved[key] = form.elements[key].value;
  const updated = existing ? topics.map(topic => topic.id === id ? saved : topic) : [...topics, saved];
  changeTopics(updated, id, `已${existing ? "更新" : "保存"}「${name}」，可在每日论文中筛选。`);
});
applyTopic.addEventListener("click", () => {
  const topic = readTopics().find(entry => entry.id === topicSelect.value);
  if (!topic) { refreshTopics(); return; }
  topicName.value = topic.name;
  navigate(1, topicParams(topic));
});
deleteTopic.addEventListener("click", () => {
  changeTopics(readTopics().filter(topic => topic.id !== topicSelect.value), "", "已删除关注主题。");
});
refreshTopics();
window.addEventListener("storage", event => {
  if (event.key === null || event.key === SAVED_TOPICS_KEY) refreshTopics();
});
window.addEventListener("pageshow", event => { if (event.persisted) refreshTopics(); });

const storage = browserStorage();
const reading = paperReadingState(storage, portalPaperAliases());
const hideRead = document.querySelector("#hide-read");
hideRead.checked = reading.hideRead;
const normalize = text => text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
let profiles = [];
const followed = new Map();

function updateFollows() {
  const state = readingState(profiles.map(profile => profile.id), storage);
  followed.clear();
  for (const profile of profiles) {
    if (!state.follows(profile.id)) continue;
    const names = new Set([profile.name, profile.name_en, ...profile.aliases ?? []].filter(Boolean).map(normalize));
    for (const paper of profile.papers) {
      if (paper.identity !== "verified") continue;
      const matches = paper.authors.filter(name => names.has(normalize(name)));
      if (matches.length !== 1) continue;
      if (!followed.has(paper.key)) followed.set(paper.key, new Set());
      followed.get(paper.key).add(matches[0]);
    }
  }
  for (const item of results.children) highlightFollows(item);
}
function highlightFollows(item) {
  for (const name of item.querySelectorAll(".paper-authors span")) {
    const active = followed.get(item.dataset.paperKey)?.has(name.textContent) ?? false;
    name.classList.toggle("following", active);
    if (active) name.title = "已关注 · 已核实";
    else name.removeAttribute("title");
  }
}
fetch("/authors.json").then(response => response.json()).then(data => {
  profiles = data.authors;
  updateFollows();
}).catch(() => { /* Search still works independently of the watchlist. */ });

function updateReading() {
  hideRead.checked = reading.hideRead;
  for (const item of results.children) {
    const key = item.dataset.paperKey;
    for (const [action, pressed, label] of [
      ["favorite", reading.isFavorite(key), reading.isFavorite(key) ? "★ 已收藏" : "☆ 收藏"],
      ["read", reading.isRead(key), reading.isRead(key) ? "✓ 已阅读" : "标为已读"],
      ["pending", reading.isPending(key), reading.isPending(key) ? "✓ 待阅读" : "待阅读"],
    ]) {
      const button = item.querySelector(`[data-reading-action="${action}"]`);
      button.textContent = label;
      button.setAttribute("aria-pressed", pressed);
    }
  }
}

function refreshReading() {
  if (reading.hideRead || hideRead.checked) search(new URLSearchParams(location.search), true);
  updateReading();
  if (!reading.available) topicStatus.textContent = "浏览器存储不可用，阅读状态仅在当前页面有效。";
}
hideRead.addEventListener("change", () => {
  reading.setHideRead(hideRead.checked);
  search(new URLSearchParams(location.search));
});
window.addEventListener("storage", event => {
  if (!event.key || event.key === AUTHOR_PREFERENCES_KEY) updateFollows();
  if (!event.key || event.key === HIDE_READ_PAPERS_KEY || event.key?.startsWith(PAPER_READING_PREFIX) || event.key?.startsWith(PERSONAL_PREFIX)) refreshReading();
});
window.addEventListener("pageshow", event => {
  if (event.persisted) { updateFollows(); refreshReading(); }
});

function card(paper) {
  const item = element("li", undefined, "paper-item");
  const key = [paper.venue, paper.year, paper.id].join("/");
  item.dataset.paperKey = key;
  const label = labels.get(paper.venue) || paper.venue;
  const meta = element("div", undefined, "paper-meta");
  meta.append(element("span", `${label} ${paper.year}`), element("span", paper.status));
  for (const badge of paper.labels) {
    if (badge !== paper.status) meta.append(element("span", badge, "identity-tag"));
  }
  const link = element("a");
  link.href = `/${paper.venue}/${paper.year}/?paper=${encodeURIComponent(paper.id)}`;
  renderPaperTitle(link, paper.title, paper.matches["标题"]);
  const title = element("h2");
  const copy = element("button", "复制题目", "copy-title");
  copy.addEventListener("click", async () => {
    try { await copyText(paper.title); copy.textContent = "已复制"; }
    catch { copy.textContent = "复制失败，重试"; }
  });
  title.append(link, copy);
  item.append(meta, title);
  const byline = element("p", undefined, "paper-authors");
  paper.authors.forEach((name, i) => {
    if (i) byline.append(" · ");
    byline.append(element("span", name));
  });
  if (paper.authors.length > 20) {
    const details = element("details");
    details.append(element("summary", `${paper.authors.length} 位作者`), byline);
    item.append(details);
  } else if (paper.authors.length) item.append(byline);
  highlightFollows(item);
  if (paper.abstract) {
    const abstract = element("p", undefined, "search-abstract");
    if (paper.preprint) abstract.append(element("strong", "预印本摘要 · "));
    renderPaperTitle(abstract, reflowAbstractText(unwrapLatexAbstract(paper.abstract)), paper.matches["摘要"]);
    item.append(abstract);
  } else item.append(element("p", "暂无可展示摘要", "small-note"));
  if (paper.keywords.length) {
    const keywords = element("div", undefined, "topic-tags");
    keywords.setAttribute("aria-label", "作者关键词");
    keywords.append(...paper.keywords.map(term => element("span", term)));
    item.append(keywords);
  }
  const evidence = Object.keys(paper.matches);
  const info = element("div", undefined, "search-details");
  const explanation = [paper.direction, evidence.length && "命中 " + evidence.join("、"),
    paper.inferred.length && "规则匹配 · " + paper.inferred.join("、")].filter(Boolean);
  if (evidence.length) {
    const details = element("details");
    details.append(element("summary", explanation.join("　")));
    for (const [field, terms] of Object.entries(paper.matches)) {
      details.append(element("p", field + " · " + terms.join("、")));
    }
    info.append(details);
  } else info.append(element("span", explanation.join("　")));
  const actions = element("div", undefined, "reading-actions");
  const group = event => openReadingGroupMenu(event, reading, { key, title: paper.title, label }, refreshReading);
  item.addEventListener("contextmenu", group);
  for (const action of ["favorite", "pending", "group", "read"]) {
    const button = element("button", action === "group" ? "分组" : "");
    button.dataset.readingAction = action;
    button.addEventListener("click", event => {
      if (action === "group") return group(event);
      if (action === "favorite") reading.toggleFavorite(key, paper.title);
      else if (action === "read") reading.mark(key, !reading.isRead(key), paper.title);
      else if (reading.isPending(key)) reading.removePending(key);
      else reading.addPending(key, paper.title, label);
      refreshReading();
    });
    actions.append(button);
  }
  info.append(actions);
  item.append(info);
  return item;
}

async function search(params, keepPosition = false) {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  if (!keepPosition) results.replaceChildren();
  pagination.hidden = true;
  if (!params.get("q")?.trim() && !facets.some(key => params.get(key))) {
    status.textContent = "";
    return;
  }
  status.textContent = "正在搜索…";
  const waiting = setTimeout(() => {
    if (!request.signal.aborted) status.textContent = "正在加载搜索索引，请稍候。";
  }, 2000);
  try {
    const hidden = reading.hideRead ? [...reading.readKeys({ includeAliases: true })]
      .filter(key => /^[a-z0-9-]+\/20[0-9]{2}\/[A-Za-z0-9_-]{1,100}$/.test(key)) : [];
    const response = await fetch(`/api/library-search?${params}`, {
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(120_000)]),
      ...(hidden.length ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(hidden) } : {}),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const { total, papers, pageSize } = await response.json();
    if (request.signal.aborted) return;
    const pages = Math.max(1, Math.ceil(total / pageSize));
    if (page > pages) {
      params.set("page", pages);
      history.replaceState(null, "", `?${params}`);
      restore();
      return;
    }
    results.replaceChildren(...papers.map(card));
    updateReading();
    status.textContent = total ? `找到 ${total.toLocaleString("zh-CN")} 篇论文` : "没有找到匹配的论文。";
    if (pages > 1) {
      document.querySelector("#paper-search-page").textContent = `第 ${page} / ${pages} 页`;
      previous.disabled = page === 1;
      next.disabled = page >= pages;
      pagination.hidden = false;
    }
  } catch {
    if (!request.signal.aborted) {
      results.replaceChildren();
      status.textContent = "搜索暂时不可用，请重试。";
    }
  } finally { clearTimeout(waiting); }
}

function restore() {
  const input = new URLSearchParams(location.search);
  for (const key of filters) form.elements[key].value = input.get(key) || "";
  query.value = (input.get("q") || "").slice(0, 240);
  venue.value = input.get("venue") || "";
  year.value = input.get("year") || "";
  author.value = input.get("author") === "1" ? "1" : "";
  updateScope();
  expand.checked = !expand.disabled && input.get("expand") === "1";
  page = /^[1-9]\d{0,3}$/.test(input.get("page")) ? Number(input.get("page")) : 1;
  const params = new URLSearchParams([...input].filter(([key]) => ["q", "venue", "year", "page", "expand", "author", ...filters].includes(key)));
  search(params);
}

function navigate(number, params = new URLSearchParams([...new FormData(form)].filter(([, value]) => value.trim()))) {
  if (number > 1) params.set("page", number);
  else params.delete("page");
  const url = params.size ? `?${params}` : location.pathname;
  if (url !== location.search) history.pushState(null, "", url);
  restore();
}

document.querySelector("#clear-search").onclick = () => navigate(1, new URLSearchParams());
form.elements.sort.addEventListener("change", () => navigate(1));
form.addEventListener("submit", event => { event.preventDefault(); navigate(1); });
previous.addEventListener("click", () => navigate(page - 1, new URLSearchParams(location.search)));
next.addEventListener("click", () => navigate(page + 1, new URLSearchParams(location.search)));
window.addEventListener("popstate", restore);

fetch("/catalog.json").then(response => {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}).then(({ datasets }) => {
  for (const entry of datasets) {
    if (!entry.paperCount || labels.has(entry.venue)) continue;
    labels.set(entry.venue, entry.conference);
    venue.add(new Option(entry.conference, entry.venue));
  }
  venue.value = new URLSearchParams(location.search).get("venue") || "";
}).catch(() => {}).finally(restore);
