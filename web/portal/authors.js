import { favoriteButton, bindFilterHistory, readingState, element, externalLink, portalPaperAliases } from "/reading-state.mjs";
import { browserStorage, paperReadingState, AUTHOR_PREFERENCES_KEY, PAPER_READING_PREFIX, PERSONAL_PREFIX } from "/author-assets/paper-reading-state.mjs";
import { openReadingGroupMenu } from "/author-assets/reading-group-menu.mjs";
import { renderPaperTitle } from "/paper-title.mjs";
import { copyText } from "/author-assets/copy-text.mjs";

const $ = selector => document.querySelector(selector);
const authorButtons = new Map();
const viewKey = "paperreadingAuthor";
const pageSize = 30;
let data, author, authorNames, state, reading, readKeys, filtered = [], limit = pageSize;
let drag = null, dragFrame = 0, suppressClick = false;
const normalize = value => value.normalize("NFKC").toLocaleLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
function storageStatus() { $("#storage-status").textContent = state.available && reading.available ? "" : "浏览器存储不可用，本次已读与关注更改仅在当前页面有效。"; }
function followButton() {
  $("#follow-author").hidden = author.id === "following";
  if ($("#follow-author").hidden) return;
  const followed = state.follows(author.id);
  $("#follow-author").textContent = followed ? "已关注 ✓" : "+ 关注作者";
  $("#follow-author").classList.toggle("primary", !followed);
  $("#follow-author").setAttribute("aria-pressed", String(followed));
  $("#follow-author").setAttribute("aria-label", `${followed ? "取消关注" : "关注"}${author.name}`);
}
function updateAuthorButton(item) {
  if (item.id === "following") {
    $("#author-feed").setAttribute("aria-pressed", author === item);
    return;
  }
  const { button, status } = authorButtons.get(item.id);
  if (item === author) button.setAttribute("aria-current", "true");
  else button.removeAttribute("aria-current");
  const unread = item.papers.filter(paper => paper.identity === "verified" && !readKeys.has(paper.key)).length;
  const label = state.follows(item.id) ? `${unread} 未读` : "未关注";
  const text = `${label} · 共 ${item.verifiedCount}`;
  if (status.textContent !== text) status.textContent = text;
}
function applyAuthorOrder() {
  const query = normalize($("#author-find").value);
  const grouping = $("#author-group").value;
  const list = $("#author-list");
  const groups = new Map();
  for (const id of state.authorOrder) {
    const profile = data.authors.find(item => item.id === id);
    if (![profile.name, profile.name_en, ...(profile.aliases ?? [])].some(name => name && normalize(name).includes(query))) continue;
    const label = grouping === "topics" ? profile.topics[0] : grouping ? profile.affiliation.split("（")[0] : "";
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(authorButtons.get(id).row);
  }
  list.replaceChildren();
  for (const [label, rows] of [...groups].sort(([a],[b]) => (a || "").localeCompare(b || "", "zh"))) {
    if (grouping) list.append(element("li", label || "其他", "directory-group"));
    list.append(...rows);
  }
  $(".directory-heading span").textContent = grouping === "topics" ? "按首个方向" : grouping || query ? "" : "拖动调整顺序";
  $("#no-authors").hidden = groups.size > 0;
}

function followedPapers() {
  const papers = new Map();
  for (const profile of data.authors.filter(item => state.follows(item.id))) {
    for (const paper of profile.papers) {
      if (paper.identity !== "verified") continue;
      const item = papers.get(paper.key) ?? { ...paper, tracked: [] };
      item.tracked.push(profile.name);
      if (paper.first_seen < item.first_seen) item.first_seen = paper.first_seen;
      papers.set(paper.key, item);
    }
  }
  return { id: "following", name: "关注动态", initials: "★", topics: [],
    affiliation: "仅展示已核实的论文，按首次在作者跟踪中出现的时间排序，合著论文只列一次",
    papers: [...papers.values()].sort((a, b) => b.first_seen.localeCompare(a.first_seen) || b.year - a.year || a.title.localeCompare(b.title)) };
}
function moveAuthor(id, position) {
  state.moveAuthor(id, position);
  applyAuthorOrder();
  authorButtons.get(id).button.focus({ preventScroll: true });
  storageStatus();
}
function buildAuthorList() {
  for (const item of data.authors) {
    const row = element("li");
    const button = element("button");
    const name = element("span", item.name, "directory-name");
    const status = element("span", undefined, "directory-status");
    button.type = "button";
    button.setAttribute("aria-keyshortcuts", "Alt+ArrowUp Alt+ArrowDown");
    button.append(name, status);
    button.addEventListener("click", event => {
      if ((!suppressClick || event.detail === 0) && item !== author) selectAuthor(item);
    });
    button.addEventListener("keydown", event => {
      if ($("#author-group").value || $("#author-find").value || !event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
      event.preventDefault();
      const order = state.authorOrder;
      const destination = order.indexOf(item.id) + (event.key === "ArrowUp" ? -1 : 1);
      if (destination >= 0 && destination < order.length) moveAuthor(item.id, destination);
    });
    button.addEventListener("pointerdown", event => {
      if ($("#author-group").value || $("#author-find").value || event.button !== 0 || drag) return;
      suppressClick = false;
      drag = { id: item.id, pointerId: event.pointerId, row, button, x: event.clientX, y: event.clientY,
        scrollY: window.scrollY, pageHeight: document.scrollingElement.scrollHeight };
    });
    row.append(button);
    authorButtons.set(item.id, { row, button, status });
    updateAuthorButton(item);
  }
  applyAuthorOrder();
}
function authorRowAt(event) {
  return document.elementFromPoint(event.clientX, event.clientY)?.closest("#author-list > li");
}
function positionDraggedAuthor() {
  const { row, button, clientX, clientY, x, y, scrollY } = drag;
  drag.paintedScrollY = window.scrollY;
  button.style.transform = `translate(${clientX - x}px, ${clientY - y + drag.paintedScrollY - scrollY}px)`;
  $("#author-list .drop-target")?.classList.remove("drop-target");
  const target = authorRowAt(drag);
  if (target && target !== row) target.classList.add("drop-target");
}
function scrollAuthorDrag() {
  const edge = 80;
  const y = drag.clientY;
  const distance = Math.max(0, y - window.innerHeight + edge) - Math.max(0, edge - y);
  const bottom = Math.max(0, drag.pageHeight - window.innerHeight);
  if (distance) window.scrollTo({ top: Math.min(bottom, Math.max(0, window.scrollY + distance / 4)), behavior: "instant" });
  if (drag.paintedScrollY !== window.scrollY) positionDraggedAuthor();
  dragFrame = requestAnimationFrame(scrollAuthorDrag);
}
function endDrag(event) {
  if (!drag || (event.type !== "blur" && drag.pointerId !== event.pointerId)) return;
  const { id, row, button, active } = drag;
  cancelAnimationFrame(dragFrame);
  dragFrame = 0;
  drag = null;
  button.style.transform = "";
  row.classList.remove("dragging");
  $("#author-list .drop-target")?.classList.remove("drop-target");
  suppressClick = Boolean(active);
  const target = active && event.type === "pointerup" && authorRowAt(event);
  if (target && target !== row) moveAuthor(id, Array.from($("#author-list").children).indexOf(target));
}
function selectAuthor(item) {
  if (author) saveView({ scrollY: window.scrollY });
  const url = new URL(location.href);
  url.searchParams.set("author", item.id);
  history.pushState(null, "", url);
  applyView({});
  const profile = $(".author-profile");
  if (profile.getBoundingClientRect().top < 0) profile.scrollIntoView({ block: "start" });
}

function showProfile(selected) {
  const previous = author;
  author = selected;
  $(".author-main").hidden = !author;
  if (previous) updateAuthorButton(previous);
  $("#identity-filter").parentElement.hidden = author?.id === "following";
  if (!author) {
    document.title = "作者跟踪 · PaperReading";
    return;
  }
  updateAuthorButton(author);
  authorNames = new Set([author.name, author.name_en, ...(author.aliases ?? [])].filter(Boolean).map(normalize));
  document.title = `${author.name} · 作者跟踪 · PaperReading`;
  $("#author-name").textContent = author.name;
  $("#author-name-en").textContent = author.name_en === author.name ? "" : author.name_en;
  $("#author-avatar").textContent = author.initials;
  $("#author-affiliation").textContent = [author.affiliation, author.department].filter(Boolean).join(" · ");
  $("#author-topics").replaceChildren(...author.topics.map(topic => element("span", topic)));
  const links = new Map();
  for (const [label, url] of [["作者主页", author.profile_url], ["团队主页", author.team_url], ["论文目录", author.publications_url]]) {
    if (url) links.set(url, links.has(url) ? `${links.get(url)} / ${label}` : label);
  }
  $("#author-links").replaceChildren(...Array.from(links, ([url, label]) => externalLink(`${label} ↗`, url)));
  const venues = [...new Map(author.papers.map(paper => [paper.venue, paper.venueLabel])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  $("#author-venue").replaceChildren(new Option("全部来源", "all"), ...venues.map(([value, label]) => new Option(label, value)));
  followButton();
}

function readFilters() {
  return { recognition: $("#author-recognition").value, query: $("#author-query").value, year: $("#author-year").value, venue: $("#author-venue").value,
    identity: $("#identity-filter").value, unread: $("#unread-only").checked, scope: $("#author-query-scope").value };
}

function saveView(position) {
  history.replaceState({ ...history.state, [viewKey]: { ...readFilters(), limit, ...position } }, "");
}

function rememberPosition(card) {
  if (!author) return;
  const position = { scrollY: window.scrollY };
  if (card) {
    position.paper = card.dataset.paperKey;
    position.offset = card.getBoundingClientRect().top;
  }
  saveView(position);
}

function applyView(saved) {
  const id = new URLSearchParams(location.search).get("author");
  const selected = id === "following" ? followedPapers() : data.authors.find(item => item.id === id);
  if (selected !== author) showProfile(selected);
  if (!author) return;
  $("#author-query").value = saved.query ?? "";
  for (const [selector, value, fallback] of [
    ["#author-year", saved.year, "all"], ["#author-venue", saved.venue, "all"],
    ["#identity-filter", id === "following" ? "verified" : saved.identity, "verified"],
    ["#author-recognition", saved.recognition, "all"],
    ["#author-query-scope", saved.scope, "all"],
  ]) {
    const control = $(selector);
    control.value = value ?? fallback;
    if (control.selectedIndex < 0) control.value = fallback;
  }
  $("#unread-only").checked = saved.unread === true;
  limit = Number.isSafeInteger(saved.limit) && saved.limit >= pageSize ? saved.limit : pageSize;
  render();
  if (Number.isFinite(saved.scrollY)) {
    const card = saved.paper && $(`#author-papers [data-paper-key="${CSS.escape(saved.paper)}"]`);
    const top = card && Number.isFinite(saved.offset) ? window.scrollY + card.getBoundingClientRect().top - saved.offset : saved.scrollY;
    window.scrollTo({ top, behavior: "instant" });
    if (card) card.querySelector("h3 a").focus({ preventScroll: true });
  }
}
function paperByline(paper, expanded) {
  const names = paper.authors;
  const matches = paper.identity === "verified" ? names.filter(name => authorNames.has(normalize(name))) : [];
  const tracked = matches.length === 1 ? matches[0] : null;
  const line = element("p", undefined, "paper-authors");
  if (tracked) {
    const index = names.indexOf(tracked);
    if (index > 0) line.append(names.slice(0, index).join(" · ") + " · ");
    line.append(element("strong", tracked));
    if (index + 1 < names.length) line.append(" · " + names.slice(index + 1).join(" · "));
  } else {
    line.textContent = names.join(" · ");
  }
  if (names.length <= 20) return line;
  const details = element("details", undefined, "author-byline");
  const summary = element("summary", `${names.length} 位作者`);
  if (tracked) summary.append(" · 含 ", element("strong", tracked));
  details.append(summary, line);
  details.open = expanded;
  return details;
}

function paperCard(paper, expanded) {
  const card = element("article", undefined, "paper-item");
  card.dataset.paperKey = paper.key;
  const meta = element("div", undefined, "paper-meta");
  meta.append(element("span", `${paper.venueLabel} ${paper.year}`), element("span", paper.identity === "verified" ? "已核实" : "同名待核实", `identity-tag ${paper.identity}`), element("span", paper.status));
  if (paper.tracked) meta.append(element("span", paper.first_seen.slice(0, 10) + " · " + paper.tracked.join("、")));
  for (const label of paper.labels ?? []) {
    if (label !== paper.status) meta.append(element("span", label, "identity-tag"));
  }
  if (paper.rating_count) meta.append(element("span", `均分 ${Number(paper.rating_mean).toFixed(2)} · ${paper.rating_count} 位评分`));
  const title = element("h3"), titleText = element("a");
  titleText.href = `/${paper.venue}/${paper.year}/?${new URLSearchParams({ paper: paper.id })}`;
  titleText.addEventListener("click", () => rememberPosition(card));
  renderPaperTitle(titleText, paper.title);
  title.append(titleText);
  const links = element("div", undefined, "paper-links");
  const copyTitle = element("button", "复制题目", "copy-title");
  copyTitle.type = "button";
  copyTitle.setAttribute("aria-label", `复制题目 · ${paper.title}`);
  copyTitle.setAttribute("aria-live", "polite");
  copyTitle.addEventListener("click", async () => {
    try {
      await copyText(paper.title);
      copyTitle.textContent = "已复制";
    } catch {
      copyTitle.textContent = "复制失败，重试";
    }
  });
  title.append(copyTitle);
  const libraryLink = element("a", "站内详情");
  libraryLink.href = `/${encodeURIComponent(paper.venue)}/${encodeURIComponent(paper.year)}/?paper=${encodeURIComponent(paper.id)}`;
  links.append(libraryLink);
  if (paper.paper_url) links.append(externalLink("论文来源 ↗", paper.paper_url));
  if (paper.pdf_url) links.append(externalLink("论文 PDF ↗", paper.pdf_url));
  if (paper.arxiv_url && paper.arxiv_url !== paper.paper_url) links.append(externalLink("arXiv ↗", paper.arxiv_url));
  if (paper.evidence_url) links.append(externalLink("身份核实依据 ↗", paper.evidence_url));
  const read = readKeys.has(paper.key), button = element("button", read ? "已读 ✓" : "标为已读", "read-button");
  button.dataset.readingAction = "read";
  button.type = "button";button.setAttribute("aria-pressed", String(read));button.setAttribute("aria-label", `${read ? "标为未读" : "标为已读"}：${paper.title}`);
  button.addEventListener("click", () => { reading.mark(paper.key, !reading.isRead(paper.key), paper.title); refreshReading(); });
  const pending = reading.isPending(paper.key);
  const queue = element("button", pending ? "✓ 待阅读" : "待阅读", "read-button");
  queue.type = "button";
  queue.dataset.readingAction = "pending";
  queue.setAttribute("aria-pressed", String(pending));
  queue.setAttribute("aria-label", `待阅读 · ${paper.title}`);
  queue.addEventListener("click", () => {
    if (reading.isPending(paper.key)) reading.removePending(paper.key);
    else reading.addPending(paper.key, paper.title, paper.venueLabel);
    refreshReading();
  });
  const actions = element("div", undefined, "reading-actions");
  const group = element("button", "分组", "read-button");
  group.type = "button";
  group.dataset.readingAction = "group";
  const groupMenu = event => openReadingGroupMenu(event, reading, { ...paper, label: paper.venueLabel }, refreshReading);
  card.addEventListener("contextmenu", groupMenu);
  group.addEventListener("click", groupMenu);
  actions.append(favoriteButton(reading, paper), queue, group, button);
  const tools = element("div", undefined, "author-paper-tools");
  tools.append(links, actions);
  card.append(meta, title, paperByline(paper, expanded));
  if (paper.keywords?.length) {
    const keywords = element("div", undefined, "topic-tags author-paper-keywords");
    keywords.setAttribute("role", "group");
    keywords.setAttribute("aria-label", "论文关键词");
    keywords.append(...paper.keywords.map(term => element("span", term)));
    card.append(keywords);
  } else {
    card.append(element("p", paper.keyword_status === "verified_absent"
      ? "作者关键词 · 已核验，来源未公开" : "作者关键词 · 尚未核验", "author-keyword-status"));
  }
  if (paper.program_topics?.length) {
    const topics = element("p", undefined, "author-program-topics");
    topics.append(element("strong", "官方日程主题"));
    for (const name of paper.program_topics) {
      const button = element("button", name, "author-topic-button");
      button.type = "button";
      button.addEventListener("click", () => {
        const scope = $("#author-query-scope");
        $("#author-query").value = name;
        scope.value = "program";
        scope.dispatchEvent(new Event("change", { bubbles: true }));
        $("#author-query").focus();
      });
      topics.append(" · ", button);
    }
    if (paper.program_topics_source) topics.append(" · ", externalLink("来源 ↗", paper.program_topics_source));
    card.append(topics);
  }
  card.append(tools);
  return card;
}
function matchesAuthorQuery(paper, query, scope) {
  if (!query) return true;
  const fields = { title: [paper.title], keywords: paper.keywords ?? [], program: paper.program_topics ?? [] };
  const candidates = scope === "all" ? Object.values(fields).flat() : fields[scope];
  return candidates.some(value => normalize(value).includes(query));
}

function render() {
  const results = $("#author-papers");
  const focused = document.activeElement;
  const readingAction = results.contains(focused) && focused.dataset.readingAction;
  const focusedCard = readingAction ? focused.closest("article") : null;
  const focusedIndex = focusedCard ? Array.from(results.children).indexOf(focusedCard) : -1;
  const { query, year, venue, recognition, identity, unread: onlyUnread, scope } = readFilters();
  const normalizedQuery = normalize(query);
  filtered = author.papers.filter(paper => (year === "all" || String(paper.year) === year) && (venue === "all" || paper.venue === venue)
    && (recognition === "all" || (recognition === "award" ? paper.hasAward :
      paper.labels?.some(label => label === recognition || recognition === "Oral" && label === "Oral (SIGGRAPH Asia)")))
    && (identity === "all" || paper.identity === identity) && matchesAuthorQuery(paper, normalizedQuery, scope)
    && (!onlyUnread || !readKeys.has(paper.key)));
  const unread = filtered.filter(paper => !readKeys.has(paper.key)).length;
  const remaining = Math.max(0, filtered.length - limit);
  $("#paper-count").textContent = `${filtered.length} 条收录记录 · ${unread} 条未读${remaining ? ` · 已显示 ${limit} 条` : ""}`;
  const expanded = new Set(Array.from(results.querySelectorAll(".author-byline[open]"), node => node.closest("article").dataset.paperKey));
  const cards = filtered.slice(0, limit).map(paper => paperCard(paper, expanded.has(paper.key)));
  results.replaceChildren(...(cards.length ? cards : [element("p", "当前筛选下没有记录。可以调整年份、来源或身份核实条件。", "empty-state")]));
  if (focusedIndex >= 0) {
    const current = Array.from(results.children).find(card => card.dataset.paperKey === focusedCard.dataset.paperKey);
    const target = current ?? results.children[Math.min(focusedIndex, results.children.length - 1)];
    (target?.querySelector(`[data-reading-action="${readingAction}"]`) ?? $("#unread-only")).focus({ preventScroll: true });
  }
  $("#load-more").hidden = !remaining;
  if (remaining) $("#load-more").textContent = `再显示 ${Math.min(pageSize, remaining)} 条`;
  const bulk = $("#mark-visible-read");
  bulk.hidden = !filtered.length;
  bulk.disabled = !unread;
  bulk.textContent = unread ? `将 ${unread} 条未读记录标为已读` : "全部已读";
}

function syncReading() {
  readKeys = reading.readKeys({ includeAliases: true });
  data.authors.forEach(updateAuthorButton);
  storageStatus();
}

function refreshReading() {
  syncReading();
  if (author) render();
}

function markFilteredRead() {
  const targets = filtered.filter(paper => !reading.isRead(paper.key));
  if (!targets.length) { refreshReading(); return; }
  const shown = new Set(filtered.slice(0, limit));
  const unseen = targets.filter(paper => !shown.has(paper)).length;
  const pending = targets.filter(paper => reading.isPending(paper.key)).length;
  const message = [`将当前筛选的 ${targets.length} 条未读记录标为已读？`];
  if (unseen) message.push(`其中 ${unseen} 条尚未展开。`);
  if (pending) message.push(`${pending} 条也会从待阅读及其分组中移出。`);
  if ((targets.length > 1 || pending) && !window.confirm(message.join("\n"))) return;
  for (const paper of targets) reading.mark(paper.key, true, paper.title);
  refreshReading();
}
async function init() {
  const storage = browserStorage();
  const response = await fetch("/authors.json");
  if (!response.ok) throw new Error("Author index unavailable");
  data = await response.json();if (!data.authors.length) throw new Error("Watchlist empty");
  state = readingState(data.authors.map(item => item.id), storage);
  reading = paperReadingState(storage, portalPaperAliases());
  readKeys = reading.readKeys({ includeAliases: true });
  buildAuthorList();
  $("#author-find").addEventListener("input", applyAuthorOrder);
  $("#author-group").addEventListener("change", applyAuthorOrder);
  $("#author-feed").addEventListener("click", () => selectAuthor({ id: "following" }));
  const syncPreferences = () => {
    state = readingState(data.authors.map(item => item.id), storage);
    applyAuthorOrder();
    if (author?.id === "following") applyView({ ...readFilters(), limit });
    else if (author) followButton();
  };
  window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    syncPreferences();
    syncReading();
  });
  let refreshFrame = 0;
  window.addEventListener("storage", event => {
    if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY) syncPreferences();
    else if (!event.key.startsWith(PAPER_READING_PREFIX) && !event.key.startsWith(PERSONAL_PREFIX)) return;
    if (!refreshFrame) refreshFrame = requestAnimationFrame(() => { refreshFrame = 0; refreshReading(); });
  });
  document.addEventListener("pointermove", event => {
    if (drag?.pointerId !== event.pointerId) return;
    drag.clientX = event.clientX;
    drag.clientY = event.clientY;
    if (!drag.active) {
      if (Math.hypot(drag.clientX - drag.x, drag.clientY - drag.y) < 6) return;
      drag.active = true;
      drag.row.classList.add("dragging");
      dragFrame = requestAnimationFrame(scrollAuthorDrag);
    }
    positionDraggedAuthor();
  });
  document.addEventListener("pointerup", endDrag);
  document.addEventListener("pointercancel", endDrag);
  window.addEventListener("blur", endDrag);
  $("#load-status").hidden = true;
  $("#author-content").hidden = false;
  const updateFilters = bindFilterHistory(viewKey, $("#author-query"), { read: readFilters, apply: applyView });
  window.addEventListener("pagehide", () => rememberPosition(document.activeElement?.closest("#author-papers article")));
  $("#author-filters").addEventListener("submit", event => event.preventDefault());
  $("#author-filters").addEventListener("change", event => {
    if (event.target.id !== "author-query") updateFilters();
  });
  $("#follow-author").addEventListener("click", () => { state.follow(author.id);followButton();storageStatus();updateAuthorButton(author); });
  $("#mark-visible-read").addEventListener("click", markFilteredRead);
  $("#load-more").addEventListener("click", event => {
    const firstNew = filtered[limit];
    limit += pageSize;
    saveView();
    render();
    if (event.detail === 0 && firstNew) $(`#author-papers [data-paper-key="${CSS.escape(firstNew.key)}"] h3 a`).focus();
  });
  storageStatus();
}
init().catch(() => { $("#load-status").replaceChildren(document.createTextNode("作者索引暂不可用。"));const retry = element("button", "重新加载");retry.type = "button";retry.addEventListener("click", () => location.reload());$("#load-status").append(retry); });
