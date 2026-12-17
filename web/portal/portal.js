import { bindFilterHistory, element, externalLink } from "/reading-state.mjs";

const tabs = [...document.querySelectorAll(".category-tabs button")];
const search = document.querySelector("#venue-search");
const year = document.querySelector("#library-year");
const readable = document.querySelector("#library-readable");
const frame = document.querySelector(".directory-frame");
const table = frame.querySelector("table");
const columns = [...table.querySelectorAll("thead [data-year]")];
const reset = document.querySelector("#reset-library");
const statisticsGuide = document.querySelector("#statistics-guide");
const statisticsSources = document.querySelector("#statistics-sources");
const statisticsStatus = document.querySelector("#statistics-status");
const retryStatistics = document.querySelector("#retry-statistics");
let statisticsNotes, loadingStatistics = false;
const normalize = value => value.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
const aliases = { NeurIPS: "NIPS", TPAMI: "PAMI", "Pattern Recognition": "PR" };
const venues = [...table.tBodies[0].rows].map(row => {
  const label = row.querySelector(".venue-label").textContent;
  const name = row.querySelector(".venue-name").textContent;
  return { row, text: normalize([label, name, aliases[label] || ""].join(" ")), cells: [...row.querySelectorAll("td")] };
});
let kind = "all";

function filter() {
  const ranges = [];
  const nameQuery = search.value.normalize("NFKC").replace(/(\d{4})\s*年?(?:\s*[-–—~至]\s*(\d{4})\s*年?)?/gu, (_, first, last = first) => {
    ranges.push([first, last]);
    return " ";
  });
  const terms = nameQuery.split(/\s+/u).map(normalize).filter(Boolean);
  const queryYears = columns.map(col => col.dataset.year).filter(value =>
    !ranges.length || ranges.some(([first, last]) => value >= first && value <= last));
  const visibleYears = new Set(queryYears.filter(value => year.value === "all" || year.value === value));
  for (const col of columns) col.hidden = !visibleYears.has(col.dataset.year);
  table.toggleAttribute("data-single-year", visibleYears.size === 1);
  let sources = 0, editions = 0;
  const totals = { all: 0, conference: 0, journal: 0, workshop: 0 };
  for (const { row, text, cells } of venues) {
    let hasEdition = false, accessible = 0;
    for (const cell of cells) {
      cell.hidden = !visibleYears.has(cell.dataset.year);
      const hasPapers = cell.hasAttribute("data-readable");
      const link = cell.querySelector("a");
      if (link) link.hidden = readable.checked && !hasPapers;
      if (!cell.hidden && link && !link.hidden) hasEdition = true;
      if (!cell.hidden && hasPapers) accessible++;
    }
    const matches = hasEdition && terms.every(term => text.includes(term));
    if (matches) { totals.all++; totals[row.dataset.kind]++; }
    row.hidden = !matches || (kind !== "all" && row.dataset.kind !== kind);
    if (!row.hidden) { sources++; editions += accessible; }
  }
  for (const tab of tabs) {
    tab.setAttribute("aria-pressed", String(tab.dataset.kind === kind));
    tab.querySelector("span").textContent = totals[tab.dataset.kind];
  }
  document.querySelector("#venue-count").textContent = `${sources} 个来源 · ${editions} 个可读届次`;
  frame.hidden = sources === 0;
  document.querySelector("#no-venues").hidden = sources !== 0;
  const conflict = queryYears.length > 0 && visibleYears.size === 0;
  document.querySelector("#year-conflict").hidden = !conflict;
  document.querySelector("#no-venues-hint").hidden = conflict;
  reset.hidden = !search.value && kind === "all" && year.value === "all" && !readable.checked;
  filterStatistics();
}

const update = bindFilterHistory("paperreadingLibrary", search, {
  read: () => ({ kind, query: search.value, year: year.value, readable: readable.checked }),
  apply(saved) {
    kind = tabs.some(tab => tab.dataset.kind === saved.kind) ? saved.kind : "all";
    search.value = typeof saved.query === "string" ? saved.query : "";
    year.value = columns.some(col => col.dataset.year === saved.year) ? saved.year : "all";
    readable.checked = saved.readable === true;
    filter();
  },
});
for (const tab of tabs) tab.addEventListener("click", () => {
  if (kind === tab.dataset.kind) return;
  kind = tab.dataset.kind;
  update();
});
year.addEventListener("change", update);
document.querySelector("#use-search-year").addEventListener("click", () => {
  year.value = "all";
  update();
  search.focus();
});
readable.addEventListener("change", update);
reset.addEventListener("click", () => {
  kind = "all";
  search.value = "";
  year.value = "all";
  readable.checked = false;
  update();
  search.focus();
});

function filterStatistics() {
  if (!statisticsGuide.open || !statisticsNotes) return;
  let visible = 0;
  for (const [link, note] of statisticsNotes) {
    note.hidden = Boolean(link.closest("[hidden]"));
    if (!note.hidden) visible++;
  }
  statisticsStatus.hidden = visible > 0;
  if (!visible) statisticsStatus.textContent = "当前筛选下暂无逐届统计来源。";
}

async function loadStatistics() {
  if (!statisticsGuide.open || loadingStatistics) return;
  if (statisticsNotes) { filterStatistics(); return; }
  loadingStatistics = true;
  statisticsStatus.hidden = false;
  statisticsStatus.textContent = "正在加载统计来源…";
  retryStatistics.hidden = true;
  try {
    const response = await fetch("/catalog.json");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const { datasets } = await response.json();
    const editionLinks = new Map(Array.from(table.querySelectorAll(".edition-link"), link => [link.pathname, link]));
    const notes = new Map();
    const coverageLabels = { abstract: "站内摘要", externalAbstract: "外部摘要入口", keywords: "作者关键词", topics: "官方日程主题",
      authors: "公开作者", paperLink: "论文来源", pdf: "PDF／开放全文", doi: "DOI", arxiv: "arXiv" };
    const number = new Intl.NumberFormat("zh-CN");
    const percent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });
    for (const { conference, year, url, statistics, paperCount, coverage } of datasets) {
      const edition = editionLinks.get(url);
      if ((!statistics && !paperCount) || !edition) continue;
      const note = element("li");
      const heading = element("div", undefined, "source-heading");
      heading.append(element("strong", `${conference} ${year}`));
      if (statistics?.verified_at) {
        const date = element("time", `统计核实于 ${statistics.verified_at}`);
        date.dateTime = statistics.verified_at;
        heading.append(date);
      }
      const links = element("div", undefined, "source-links");
      for (const source of statistics?.sources || []) {
        if (/^https?:\/\//i.test(source.url)) links.append(externalLink(`${source.label} ↗`, source.url));
      }
      note.append(heading);
      if (statistics?.scope) note.append(element("p", statistics.scope));
      if (coverage && paperCount) {
        const counts = element("dl", undefined, "edition-coverage");
        for (const [key, label] of Object.entries(coverageLabels)) {
          const count = coverage[key];
          if (!Number.isInteger(count)) continue;
          const cell = element("div");
          const amount = element("dd", `${number.format(count)} / ${number.format(paperCount)}`);
          amount.append(element("small", percent.format(count / paperCount)));
          cell.append(element("dt", label), amount);
          counts.append(cell);
        }
        note.append(counts);
      }
      note.append(links);
      notes.set(edition, note);
    }
    statisticsSources.replaceChildren(...notes.values());
    statisticsNotes = notes;
    filterStatistics();
  } catch {
    statisticsStatus.textContent = "暂时无法加载统计来源。";
    retryStatistics.hidden = false;
  } finally {
    loadingStatistics = false;
  }
}

statisticsGuide.addEventListener("toggle", loadStatistics);
retryStatistics.addEventListener("click", loadStatistics);
const statisticsAnchor = "#statistics-guide";
const statisticsSummary = statisticsGuide.querySelector("summary");
function syncStatisticsGuide() {
  statisticsGuide.open = location.hash === statisticsAnchor;
}
function setStatisticsGuide(open) {
  const url = new URL(location.href);
  if (open) url.hash = statisticsAnchor;
  else if (url.hash === statisticsAnchor) url.hash = "";
  if (url.href !== location.href) history.pushState(history.state, "", url);
  syncStatisticsGuide();
}
document.querySelector("#open-statistics").addEventListener("click", event => {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  setStatisticsGuide(true);
  statisticsSummary.focus({ preventScroll: true });
  statisticsGuide.scrollIntoView();
});
statisticsSummary.addEventListener("click", event => {
  event.preventDefault();
  setStatisticsGuide(!statisticsGuide.open);
});
window.addEventListener("hashchange", syncStatisticsGuide);
syncStatisticsGuide();
loadStatistics();
