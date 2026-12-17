import { browserStorage, paperReadingState } from "/author-assets/paper-reading-state.mjs";
import { element, portalPaperAliases } from "/reading-state.mjs";
import { renderPaperTitle } from "/paper-title.mjs";
import { personalBackup, restorePersonalBackup } from "/author-assets/personal-backup.mjs";

const $ = selector => document.querySelector(selector);
const storage = browserStorage();
const reading = paperReadingState(storage, portalPaperAliases());
const favorites = new URLSearchParams(location.search).get("favorites") === "1";
$(favorites ? "#history-favorites" : "#history-read").setAttribute("aria-current", "page");
const status = $("#backup-status");
const titles = new Map(), labels = new Map();
let shown = 40, generation = 0;

function card({ key, title, time }) {
  const [venue, year, id] = key.split("/");
  const row = element("li", undefined, "paper-item");
  row.dataset.paperKey = key;
  const body = element("div"), heading = element("h2"), link = element("a");
  link.href = "/" + venue + "/" + year + "/?paper=" + encodeURIComponent(id);
  renderPaperTitle(link, title);
  heading.append(link);
  const date = time ? new Date(time).toLocaleString("zh-CN") : "早期记录，时间未知";
  body.append(element("p", (labels.get(venue) ?? venue.toUpperCase()) + " " + year + " · " + date, "paper-meta"), heading);
  const actions = element("div", undefined, "reading-actions");
  const favorite = element("button", reading.isFavorite(key) ? "★ 已收藏" : "☆ 收藏");
  favorite.setAttribute("aria-pressed", reading.isFavorite(key));
  favorite.onclick = () => { reading.toggleFavorite(key, title); render(); };
  const read = element("button", reading.isRead(key) ? "撤销已读" : "标为已读");
  read.onclick = () => { reading.mark(key, !reading.isRead(key), title); render(); };
  actions.append(favorite, read);
  row.append(body, actions);
  return row;
}

function render() {
  const q = $("#history-search").value.trim().toLowerCase();
  const records = reading.history(favorites).map(item => ({ ...item, title: item.title || titles.get(item.key) || item.key }))
    .filter(item => [item.title, item.key, labels.get(item.key.split("/")[0])].join(" ").toLowerCase().includes(q));
  $("#history-count").textContent = records.length + " 篇";
  $("#history-papers").replaceChildren(...records.slice(0, shown).map(card));
  $("#history-more").hidden = records.length <= shown;
  $("#history-empty").hidden = records.length > 0;
  $("#history-empty").textContent = q ? "没有匹配的记录" : favorites ? "点击论文旁的「收藏」后在这里查看。" : "标为已读后，论文会出现在这里。";
  if (!reading.available) status.textContent = "浏览器存储不可用。";
}

async function refresh() {
  const current = ++generation;
  render();
  const missing = reading.history(favorites).filter(item => !item.title && !titles.has(item.key)).map(item => item.key);
  for (let i = 0; i < missing.length; i += 500) {
    const response = await fetch("/api/paper-titles", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(missing.slice(i, i + 500)) });
    if (!response.ok || current !== generation) return;
    for (const [key, title] of Object.entries(await response.json())) titles.set(key, title);
    render();
  }
}

$("#backup-save").onclick = () => {
  try {
    const backup = personalBackup(storage);
    if (!Object.keys(backup.values).length) { status.textContent = "暂无个人数据可导出。"; return; }
    const a = element("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(backup)], { type: "application/json" }));
    a.download = "paperreading-personal-" + new Date().toISOString().slice(0, 10) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  } catch { status.textContent = "无法导出，请检查浏览器存储。"; }
};
$("#backup-open").onclick = () => $("#backup-file").click();
$("#backup-file").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    if (restorePersonalBackup(storage, JSON.parse(await file.text()), message => window.confirm(message))) {
      status.textContent = "已恢复个人数据。";
      refresh();
    }
  } catch (error) { status.textContent = error instanceof SyntaxError ? "文件格式有误，未恢复。" : error.message; }
};
$("#history-more").onclick = () => { shown += 40; render(); };
$("#history-search").oninput = () => { shown = 40; render(); };
window.addEventListener("storage", refresh);
window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
fetch("/catalog.json").then(res => res.json()).then(data => {
  for (const item of data.datasets) labels.set(item.venue, item.conference);
  render();
}).catch(() => {});
refresh();
