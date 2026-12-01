import { readingState, element, externalLink, portalPaperAliases } from "/reading-state.mjs";
import { browserStorage, paperReadingState, AUTHOR_PREFERENCES_KEY, PAPER_READING_PREFIX } from "/author-assets/paper-reading-state.mjs";
import { openReadingGroupMenu } from "/author-assets/reading-group-menu.mjs";
import { renderPaperTitle } from "/paper-title.mjs";
import { copyText } from "/author-assets/copy-text.mjs";

const $ = selector => document.querySelector(selector);
const authorButtons = new Map();
let data, author, state, reading, filtered = [], limit = 30;
let drag = null, dragFrame = 0, suppressClick = false;
const normalize = value => value.normalize("NFKC").toLocaleLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
function storageStatus() { $("#storage-status").textContent = state.available && reading.available ? "" : "浏览器存储不可用，本次已读与关注更改仅在当前页面有效。"; }
function followButton() {
  const followed = state.follows(author.id);
  $("#follow-author").textContent = followed ? "已关注 ✓" : "+ 关注作者";
  $("#follow-author").classList.toggle("primary", !followed);
  $("#follow-author").setAttribute("aria-pressed", String(followed));
  $("#follow-author").setAttribute("aria-label", `${followed ? "取消关注" : "关注"}${author.name}`);
}
function updateAuthorButton(item) {
  const { button, status } = authorButtons.get(item.id);
  if (item === author) button.setAttribute("aria-current", "true");
  else button.removeAttribute("aria-current");
  const unread = item.papers.filter(paper => paper.identity === "verified" && !reading.isRead(paper.key)).length;
  const label = state.follows(item.id) ? `${unread} 未读` : "未关注";
  status.textContent = `${label} · 共 ${item.verifiedCount}`;
}
function applyAuthorOrder() {
  $("#author-list").append(...state.authorOrder.map(id => authorButtons.get(id).row));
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
      if ((!suppressClick || event.detail === 0) && item !== author) setAuthor(item);
    });
    button.addEventListener("keydown", event => {
      if (!event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
      event.preventDefault();
      const order = state.authorOrder;
      const destination = order.indexOf(item.id) + (event.key === "ArrowUp" ? -1 : 1);
      if (destination >= 0 && destination < order.length) moveAuthor(item.id, destination);
    });
    button.addEventListener("pointerdown", event => {
      if (event.button !== 0 || drag) return;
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
function setAuthor(selected, push = true) {
  limit = 30;
  const previous = author;
  author = selected;
  $(".author-main").hidden = !author;
  $("#author-filters").reset();
  if (previous) updateAuthorButton(previous);
  if (!author) {
    document.title = "作者跟踪 · PaperReading";
    return;
  }
  if (push) {
    const url = new URL(location.href);
    url.searchParams.set("author", author.id);
    history.pushState(null, "", url);
  }
  document.title = `${author.name} · 作者跟踪 · PaperReading`;
  $("#author-name").textContent = author.name;
  $("#author-name-en").textContent = author.name_en === author.name ? "" : author.name_en;
  $("#author-avatar").textContent = author.initials;
  $("#author-affiliation").textContent = [author.affiliation, author.department].filter(Boolean).join(" · ");
  $("#author-topics").replaceChildren(...author.topics.map(topic => element("span", topic)));
  const links = [["作者主页 ↗", author.profile_url], ["团队主页 ↗", author.team_url], ["论文目录 ↗", author.publications_url]];
  $("#author-links").replaceChildren(...links.filter(([, url]) => url).map(([label, url]) => externalLink(label, url)));
  const venues = [...new Map(author.papers.map(paper => [paper.venue, paper.venueLabel])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  $("#author-venue").replaceChildren(new Option("全部来源", "all"), ...venues.map(([value, label]) => new Option(label, value)));
  followButton();storageStatus();render();
}
function paperCard(paper) {
  const card = element("article", undefined, "paper-item");
  card.dataset.paperKey = paper.key;
  const body = element("div"), meta = element("div", undefined, "paper-meta");
  meta.append(element("span", `${paper.venueLabel} ${paper.year}`), element("span", paper.identity === "verified" ? "已核实" : "同名待核实", `identity-tag ${paper.identity}`), element("span", paper.status));
  if (paper.rating_count) meta.append(element("span", `均分 ${Number(paper.rating_mean).toFixed(2)} · ${paper.rating_count} 位评分`));
  const title = element("h3"), titleText = paper.paper_url ? externalLink("", paper.paper_url) : element("span");
  renderPaperTitle(titleText, paper.title);
  if (paper.paper_url) titleText.append(document.createTextNode(" ↗"));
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
  if (paper.paper_url) links.append(externalLink("论文来源 ↗", paper.paper_url));
  if (paper.pdf_url) links.append(externalLink("论文 PDF ↗", paper.pdf_url));
  if (paper.arxiv_url && paper.arxiv_url !== paper.paper_url) links.append(externalLink("arXiv ↗", paper.arxiv_url));
  if (paper.evidence_url) links.append(externalLink("身份核实依据 ↗", paper.evidence_url));
  const library = element("a", "库内详情 →");library.href = `/${paper.venue}/${paper.year}/?${new URLSearchParams({paper: paper.id})}`;links.append(library);
  body.append(meta, title, element("p", paper.authors.join(" · "), "paper-authors"), links);
  const read = reading.isRead(paper.key), button = element("button", read ? "已读 ✓" : "标为已读", "read-button");
  button.dataset.readingAction = "read";
  button.type = "button";button.setAttribute("aria-pressed", String(read));button.setAttribute("aria-label", `${read ? "标为未读" : "标为已读"}：${paper.title}`);
  button.addEventListener("click", () => { reading.mark(paper.key, !reading.isRead(paper.key));storageStatus();render(); });
  const pending = reading.isPending(paper.key);
  const queue = element("button", pending ? "✓ 待阅读" : "待阅读", "read-button");
  queue.type = "button";
  queue.dataset.readingAction = "pending";
  queue.setAttribute("aria-pressed", String(pending));
  queue.setAttribute("aria-label", `待阅读 · ${paper.title}`);
  queue.addEventListener("click", () => {
    if (reading.isPending(paper.key)) reading.removePending(paper.key);
    else reading.addPending(paper.key, paper.title, paper.venueLabel);
    storageStatus();render();
  });
  const actions = element("div", undefined, "reading-actions");
  const group = element("button", "分组", "read-button");
  group.type = "button";
  group.dataset.readingAction = "group";
  const groupMenu = event => openReadingGroupMenu(event, reading, { ...paper, label: paper.venueLabel }, render);
  card.addEventListener("contextmenu", groupMenu);
  group.addEventListener("click", groupMenu);
  actions.append(queue, group, button);
  card.append(body, actions);return card;
}
function render() {
  const results = $("#author-papers");
  const focused = document.activeElement;
  const readingAction = results.contains(focused) && focused.dataset.readingAction;
  const focusedCard = readingAction ? focused.closest("article") : null;
  const focusedIndex = focusedCard ? Array.from(results.children).indexOf(focusedCard) : -1;
  const query = normalize($("#author-query").value), year = $("#author-year").value, venue = $("#author-venue").value, identity = $("#identity-filter").value;
  filtered = author.papers.filter(paper => (year === "all" || String(paper.year) === year) && (venue === "all" || paper.venue === venue)
    && (identity === "all" || paper.identity === identity) && normalize(paper.title).includes(query) && (!$("#unread-only").checked || !reading.isRead(paper.key)));
  const unread = filtered.filter(paper => !reading.isRead(paper.key)).length;
  $("#paper-count").textContent = `${filtered.length} 条收录记录 · ${unread} 条未读`;
  results.replaceChildren(...(filtered.length ? filtered.slice(0, limit).map(paperCard) : [element("p", "当前筛选下没有记录。可以调整年份、来源或身份核实条件。", "empty-state")]));
  if (focusedIndex >= 0) {
    const current = Array.from(results.children).find(card => card.dataset.paperKey === focusedCard.dataset.paperKey);
    const target = current ?? results.children[Math.min(focusedIndex, results.children.length - 1)];
    (target?.querySelector(`[data-reading-action="${readingAction}"]`) ?? $("#unread-only")).focus({ preventScroll: true });
  }
  $("#load-more").hidden = filtered.length <= limit;
  $("#mark-visible-read").disabled = !unread;
  data.authors.forEach(updateAuthorButton);
}
async function init() {
  const storage = browserStorage();
  const response = await fetch("/authors.json");
  if (!response.ok) throw new Error("Author index unavailable");
  data = await response.json();if (!data.authors.length) throw new Error("Watchlist empty");
  state = readingState(data.authors.map(item => item.id), storage);
  reading = paperReadingState(storage, portalPaperAliases());
  buildAuthorList();
  const syncPreferences = () => {
    state = readingState(data.authors.map(item => item.id), storage);
    applyAuthorOrder();
    if (author) followButton();
  };
  window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    syncPreferences();
    if (author) render(); else data.authors.forEach(updateAuthorButton);
  });
  window.addEventListener("storage", event => {
    if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY) syncPreferences();
    else if (!event.key.startsWith(PAPER_READING_PREFIX)) return;
    if (author) render();
    else data.authors.forEach(updateAuthorButton);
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
  const restoreAuthor = () => setAuthor(data.authors.find(item => item.id === new URLSearchParams(location.search).get("author")), false);
  window.addEventListener("popstate", restoreAuthor);
  $("#author-filters").addEventListener("submit", event => event.preventDefault());
  $("#author-filters").addEventListener("input", () => { limit = 30;render(); });
  $("#author-filters").addEventListener("change", () => { limit = 30;render(); });
  $("#follow-author").addEventListener("click", () => { state.follow(author.id);followButton();storageStatus();updateAuthorButton(author); });
  $("#mark-visible-read").addEventListener("click", () => {
    for (const paper of filtered) reading.mark(paper.key, true);
    storageStatus();render();
  });
  $("#load-more").addEventListener("click", () => { limit += 30;render(); });
  restoreAuthor();
  storageStatus();
  $("#load-status").hidden = true;$("#author-content").hidden = false;
}
init().catch(() => { $("#load-status").replaceChildren(document.createTextNode("作者索引暂不可用。"));const retry = element("button", "重新加载");retry.type = "button";retry.addEventListener("click", () => location.reload());$("#load-status").append(retry); });
