import { element } from "./reading-state.mjs";
import { renderPaperTitle } from "./paper-title.mjs";
import { readTopics, writeTopics, topicParams, SAVED_TOPICS_KEY } from "./saved-topics.mjs";

const form = document.querySelector("#paper-search-form");
const query = form.elements.q;
const venue = form.elements.venue;
const year = form.elements.year;
const expand = form.elements.expand;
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
  if (!q || q.split(/\s+/).length > 16) {
    topicStatus.textContent = "请输入搜索词，每个主题最多 16 个词。";
    query.focus();
    return;
  }
  const name = topicName.value.trim() || q.slice(0, 80);
  const topics = readTopics();
  const existing = topics.find(topic => topic.name === name);
  const id = existing?.id ?? Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(36)).join("-");
  const saved = { id, name, q, venue: venue.value, year: year.value, expand: expand.checked };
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

function card(paper) {
  const item = element("li");
  const link = element("a");
  link.href = `/${encodeURIComponent(paper.venue)}/${paper.year}/?paper=${encodeURIComponent(paper.id)}`;
  renderPaperTitle(link, paper.title);
  const title = element("h2");
  title.append(link);
  const matches = Object.entries(paper.matches).map(([field, terms]) => `${field} · ${terms.join("、")}`);
  if (paper.direction) matches.unshift(`子方向 · ${paper.direction}`);
  item.append(element("p", `${labels.get(paper.venue) || paper.venue} ${paper.year}`, "paper-search-venue"), title,
    element("p", matches.join("　"), "paper-search-matches"));
  return item;
}

async function search(params) {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  results.replaceChildren();
  pagination.hidden = true;
  if (!params.get("q")?.trim()) {
    status.textContent = "";
    return;
  }
  status.textContent = "正在搜索…";
  try {
    const response = await fetch(`/api/library-search?${params}`,
      { signal: AbortSignal.any([request.signal, AbortSignal.timeout(15_000)]) });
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
    status.textContent = total ? `找到 ${total.toLocaleString("zh-CN")} 篇论文` : "没有找到匹配的论文。";
    if (pages > 1) {
      document.querySelector("#paper-search-page").textContent = `第 ${page} / ${pages} 页`;
      previous.disabled = page === 1;
      next.disabled = page >= pages;
      pagination.hidden = false;
    }
  } catch {
    if (!request.signal.aborted) status.textContent = "搜索暂时不可用，请重试。";
  }
}

function restore() {
  const input = new URLSearchParams(location.search);
  query.value = (input.get("q") || "").slice(0, 240);
  venue.value = input.get("venue") || "";
  year.value = input.get("year") || "";
  expand.checked = input.get("expand") === "1";
  page = /^[1-9]\d{0,3}$/.test(input.get("page")) ? Number(input.get("page")) : 1;
  const params = new URLSearchParams([...input].filter(([key]) => ["q", "venue", "year", "page", "expand"].includes(key)));
  search(params);
}

function navigate(number, params = new URLSearchParams([...new FormData(form)].filter(([, value]) => value.trim()))) {
  if (number > 1) params.set("page", number);
  else params.delete("page");
  const url = params.size ? `?${params}` : location.pathname;
  if (url !== location.search) history.pushState(null, "", url);
  restore();
}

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
