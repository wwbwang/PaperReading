export const PAGE_SIZE = 25;
export const STATUS_LABELS = {
  Active: "Active · 审稿中",
  "Poster (program only)": "Poster · 仅日程收录",
  "Oral (program only)": "Oral · 仅日程收录",
  "Satellite Workshop (program only)": "卫星工作坊 · 仅日程收录",
  "Grand Challenge (program only)": "挑战赛 · 仅日程收录",
  "Demo (program only)": "演示 · 仅日程收录",
  "Mirror only": "镜像收录 · 录取未核实",
  "Journal Presentation": "期刊论文展示",
  "Work-in-Progress": "一页摘要 · 研究进行中",
  Poster: "Poster · 录用", Oral: "Oral · 录用", Reject: "Reject · 拒稿",
  Withdraw: "Withdraw · 撤稿", "Desk Reject": "Desk Reject · 直接拒稿",
  "Retracted Acceptance": "录取后已撤稿",
  "Correction Notice": "更正通知",
  "Guest Editorial": "客座社论",
  "Editor's Note": "编者按",
  Editorial: "社论",
  "Removal Notice": "撤回通知",
  "Publication Removed": "出版方已撤下",
  Retracted: "已撤回（出版后）",
};

export const DEFAULT_SCALE = { min: 1, max: 4 };

// Integer counts at equally spaced positions; never round fractional ticks.
export function countAxis(maximum) {
  const maximumCount = Math.max(1, maximum);
  const step = maximumCount <= 4 ? 1 : 10 ** Math.floor(Math.log10(maximumCount / 4));
  const interval = Math.max(1, Math.ceil(maximumCount / 4 / step) * step);
  const ceiling = Math.ceil(maximumCount / interval) * interval;
  return { ceiling, ticks: Array.from({ length: ceiling / interval + 1 }, (_, i) => ceiling - i * interval) };
}

export function binCount(scale = DEFAULT_SCALE) {
  return 2 * (scale.max - scale.min);
}

export function binLabel(index, scale = DEFAULT_SCALE) {
  return `[${(scale.min + index / 2).toFixed(1)}, ${(scale.min + (index + 1) / 2).toFixed(1)}${index === binCount(scale) - 1 ? "]" : ")"}`;
}

export function scoreBin(scores, scale = DEFAULT_SCALE) {
  const valid = scores.filter(value => value !== null);
  if (valid.some(value => !Number.isFinite(value) || value < scale.min || value > scale.max)) throw new RangeError("Rating is outside the conference scale");
  return valid.length ? Math.min(binCount(scale) - 1,
    Math.floor((2 * valid.reduce((a, b) => a + b, 0) - 2 * scale.min * valid.length) / valid.length)) : null;
}

export function exactMeanKey(scores) {
  const valid = scores.filter(value => value !== null);
  if (!valid.length) return null;
  if (valid.some(value => !Number.isInteger(value))) throw new RangeError("Ratings must be integers");
  const sum = valid.reduce((a, b) => a + b, 0);
  let a = Math.abs(sum), b = valid.length;
  while (b) [a, b] = [b, a % b];
  return `${sum / a}/${valid.length / a}`;
}

export function meanLabel(key) {
  const [numerator, denominator] = key.split("/").map(Number);
  return (numerator / denominator).toFixed(2);
}

export function exactHistogram(rows, domain = rows) {
  const keys = new Set(domain.map(row => row.bin));
  keys.delete(null);
  const bins = new Map([...keys].map(bin => [bin, { bin, range: meanLabel(bin), count: 0, share: 0 }]));
  let scored = 0;
  for (const row of rows) {
    if (row.bin === null) continue;
    bins.get(row.bin).count += 1;
    scored += 1;
  }
  return [...bins.values()].sort((a, b) => {
    const [an, ad] = a.bin.split("/").map(Number);
    const [bn, bd] = b.bin.split("/").map(Number);
    return an * bd - bn * ad;
  }).map(row => ({ ...row, share: scored ? row.count / scored : 0 }));
}

export function createPaperIndex(rows) {
  const search = new Map(rows.map(row => [row.id, `${row.title}\n${row.abstract || ""}`.toLowerCase()]));
  return { rows, search };
}

export function filterPapers(index, { query = "", status = "all" } = {}) {
  const needle = query.trim().toLowerCase();
  return index.rows.filter(row => (status === "all" || row.status === status)
    && (!needle || index.search.get(row.id).includes(needle)));
}

export function histogram(rows, scale = DEFAULT_SCALE) {
  const bins = Array.from({ length: binCount(scale) }, (_, bin) => ({ bin, range: binLabel(bin, scale), count: 0, share: 0 }));
  let scored = 0;
  for (const row of rows) {
    if (row.bin === null) continue;
    bins[row.bin].count += 1;
    scored += 1;
  }
  return bins.map(row => ({ ...row, share: scored ? row.count / scored : 0 }));
}

export function scoreDistributions(rows, domain, exact, defaultScale, scales, scope = "all") {
  const groups = scales ? Object.entries(scales).filter(([key]) => scope === "all" || key === scope) : [[null, defaultScale]];
  return groups.map(([key, scale]) => {
    const inGroup = paper => !key || paper.score_scale_key === key;
    const subset = key ? rows.filter(inGroup) : rows;
    return { key, scale, bins: exact ? exactHistogram(subset, key ? domain.filter(inGroup) : domain) : histogram(subset, scale) };
  });
}

export function papersInSelection(rows, selection, scales, selectionScale) {
  if (selection === "all") return rows;
  const binScale = selectionScale ?? Object.keys(scales || {})[0];
  return rows.filter(row => selection === "missing" ? row.bin === null :
    row.bin === selection && (!binScale || row.score_scale_key === binScale));
}

export function restoreScoreSelection(rows, filters, exact, scales) {
  const { selection, selectionScale } = filters;
  const scoreScale = scales && Object.hasOwn(scales, filters.scoreScale) ? filters.scoreScale : "all";
  if (selection === "all" || selection === "missing") return { selection, selectionScale: null, scoreScale };
  const binScale = scales
    ? selectionScale ?? (scoreScale === "all" ? Object.keys(scales)[0] : scoreScale)
    : null;
  // Only test against the whole edition. Other active filters may legitimately leave an existing bin empty.
  const wrongScale = (selectionScale && (!scales || !Object.hasOwn(scales, selectionScale)))
    || (scoreScale !== "all" && scoreScale !== binScale);
  if (wrongScale || (exact && !rows.some(row => row.bin === selection && (!binScale || row.score_scale_key === binScale)))) {
    return { selection: "all", selectionScale: null, scoreScale };
  }
  return { selection, selectionScale: binScale, scoreScale };
}

export function sortPapers(rows, order = "desc", scales) {
  const scaleOrder = Object.keys(scales || {});
  const ranks = new Map(scaleOrder.map((key, index) => [key, index]));
  return [...rows]
    .sort((a, b) => {
      if (a.rating_mean === null && b.rating_mean !== null) return 1;
      if (a.rating_mean !== null && b.rating_mean === null) return -1;
      if (scaleOrder.length && a.score_scale_key !== b.score_scale_key) {
        return (ranks.get(a.score_scale_key) ?? ranks.size) - (ranks.get(b.score_scale_key) ?? ranks.size) || a.id.localeCompare(b.id, "en");
      }
      const difference = a.rating_mean === null ? 0 : (a.rating_mean - b.rating_mean) * (order === "asc" ? 1 : -1);
      return difference || a.id.localeCompare(b.id, "en");
    });
}

export function selectPapers(rows, selection = "all", order = "desc", scales, selectionScale = null) {
  return sortPapers(papersInSelection(rows, selection, scales, selectionScale), order, scales);
}

export function pageOf(rows, requestedPage) {
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const page = Math.min(Math.max(0, requestedPage), pages - 1);
  return { rows: rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE), page, pages };
}
