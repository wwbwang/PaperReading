const REQUEST_TIMEOUT_MS = 30_000;
const REVIEW_TIMEOUT_MS = 60_000;

async function requestPaperJson(url, { signal, ...options }, statusError) {
  const deadline = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
  const requestSignal = signal ? AbortSignal.any([signal, deadline]) : deadline;
  try {
    const response = await fetch(url, { ...options, signal: requestSignal });
    const message = statusError(response);
    if (message) throw new Error(message);
    return await response.json();
  } catch (error) {
    if (requestSignal.aborted) {
      if (deadline.aborted && requestSignal.reason === deadline.reason) {
        throw new Error("论文数据请求超时，请重试。", { cause: error });
      }
      throw requestSignal.reason;
    }
    if (error instanceof SyntaxError) throw new Error("论文数据格式异常，请重试。", { cause: error });
    if (error instanceof TypeError) throw new Error("暂时无法连接论文库，请重试。", { cause: error });
    throw error;
  }
}

// Share requests while retaining only a small number of detail chunks in memory.
const chunks = new Map();
const DETAIL_INDEX_UNAVAILABLE = "索引未提供此版本";

export async function loadPaperDetails(metadata, paper) {
  const params = new URLSearchParams({ conference: metadata.venue || "iclr", year: metadata.year,
    revision: metadata.revision, paper_id: paper.id });
  try {
    const result = await requestPaperJson(`/api/paper-detail?${params}`, {}, response => {
      if ([404, 409, 501, 503].includes(response.status) ||
          (response.ok && response.headers?.get("content-type")?.includes("text/html")))
        return DETAIL_INDEX_UNAVAILABLE;
      return response.ok ? "" : "无法读取论文详情，请重试。";
    });
    if (result?.revision !== metadata.revision || result.detail?.id !== paper.id)
      throw new Error("论文详情与当前快照不一致，请刷新页面。");
    return result.detail;
  } catch (error) {
    if (error.message !== DETAIL_INDEX_UNAVAILABLE) throw error;
  }

  // Older snapshots and static deployments still have immutable detail chunks.
  const url = `${metadata.detailBase}${paper.detail_chunk}.json`;
  if (!chunks.has(url)) {
    const request = requestPaperJson(url, {}, response => response.ok ? "" : "无法读取论文详情，请重试。")
      .catch(error => {
        if (chunks.get(url) === request) chunks.delete(url);
        throw error;
      });
    chunks.set(url, request);
    if (chunks.size > 16) chunks.delete(chunks.keys().next().value);
  }
  return chunks.get(url).then(rows => {
    if (!rows?.[paper.id]) throw new Error("论文详情与当前快照不一致，请刷新页面。");
    return rows[paper.id];
  });
}

export async function searchPaperResults(metadata, query, signal, keywords = "", keywordScope = "all", authors = "", topics = [], topicMode = "all", exclude = "", subtopics = false) {
  const params = new URLSearchParams({ conference: metadata.venue || "iclr", year: metadata.year, revision: metadata.revision, q: query.trim() });
  if (keywords.trim()) params.set("keywords", keywords.trim());
  if (keywords.trim() && subtopics) params.set("subtopics", "1");
  if (exclude.trim()) params.set("exclude", exclude.trim());
  if (keywords.trim() || exclude.trim()) params.set("keyword_scope", keywordScope);
  if (authors.trim()) params.set("authors", authors.trim());
  if (topics.length) {
    params.set("topics", JSON.stringify(topics));
    if (topicMode === "any") params.set("topic_mode", topicMode);
  }
  const result = await requestPaperJson(`/api/search?${params}`, { signal }, response => {
    if (response.ok) return "";
    if (response.status === 409) return "数据已更新，请刷新页面后搜索。";
    if (response.status === 422) return "当前年份的快照未提供作者信息，暂不可按作者搜索。";
    return "搜索暂不可用，请重试。";
  });
  if (result?.revision !== metadata.revision) throw new Error("搜索结果版本不一致，请刷新页面。");
  if (!Array.isArray(result.ids) || result.ids.some(id => typeof id !== "string" || !id)) throw new Error("搜索结果格式异常，请重试。");
  return { ids: new Set(result.ids), matches: result.matches || {} };
}

export async function searchPapers(...args) {
  return (await searchPaperResults(...args)).ids;
}

export async function loadWordCloud(metadata, ids, signal, { offset, limit, exclude = false, paperCount = ids.length } = {}) {
  const result = await requestPaperJson("/api/wordcloud", { method: "POST", signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ year: metadata.year, revision: metadata.revision, ids, offset, limit, ...(exclude ? { exclude } : {}),
      ...(metadata.venue && metadata.venue !== "iclr" ? { conference: metadata.venue } : {}) }) },
    response => response.ok ? "" : response.status === 409 ? "数据已更新，请刷新页面。" : "主题词云暂不可用，请重试。");
  const extracted = result?.extracted_papers ?? 0;
  if (result?.revision !== metadata.revision || result.paper_count !== paperCount || !Array.isArray(result.words)
    || result.words.some(word => typeof word?.key !== "string" || !word.key || typeof word.label !== "string"
      || !Number.isInteger(word.count) || word.count < 1 || word.count > result.paper_count
      || !Number.isFinite(word.percentage) || word.percentage < 0 || word.percentage > 100)
    || !Number.isInteger(result.keyword_papers) || result.keyword_papers < 0 || result.keyword_papers > result.paper_count
    || result.missing_keywords !== result.paper_count - result.keyword_papers
    || !Number.isInteger(extracted) || extracted < 0 || extracted > result.missing_keywords
    || !Number.isInteger(result.topic_count) || result.topic_count < result.words.length
    || (offset !== undefined && (result.offset !== offset || result.words.length !== Math.min(limit, Math.max(0, result.topic_count - offset)))))
    throw new Error("词云与当前筛选结果不一致，请重试。");
  return result;
}

export async function loadPaperPreviews(metadata, ids, signal) {
  if (!ids.length) return { keywords: {}, abstracts: {} };
  const params = new URLSearchParams({ year: metadata.year, revision: metadata.revision, ids: ids.join(",") });
  if (metadata.venue && metadata.venue !== "iclr") params.set("conference", metadata.venue);
  const result = await requestPaperJson(`/api/paper-previews?${params}`, { signal },
    response => response.ok ? "" : response.status === 409 ? "数据已更新，请刷新页面后查看摘要和关键词。" : "摘要和关键词暂不可用，请重试。");
  if (result?.revision !== metadata.revision || ids.some(id => typeof result.keywords?.[id] !== "string" || typeof result.abstracts?.[id] !== "string")) {
    throw new Error("摘要和关键词与当前快照不一致，请刷新页面。");
  }
  return result;
}

// Reviews are fetched only after a visitor opens an evaluation preview.
export function reviewForumUrl(metadata, detail, paperId) {
  const venue = metadata.venue || "iclr";
  if (!["iclr", "icml", "neurips"].includes(venue)) return "";
  const forumUrl = id => `https://openreview.net/forum?id=${id}`;
  const verifiedId = detail.review_forum_id || "";
  if (/^[A-Za-z0-9_-]{10}$/.test(verifiedId) && !/^\d+$/.test(verifiedId)) return forumUrl(verifiedId);
  for (const value of [detail.paper_url, detail.pdf_url, detail.program_url]) {
    if (!value) continue;
    try {
      const url = new URL(value);
      const id = url.searchParams.get("id") || "";
      if (url.hostname === "openreview.net" && ["/forum", "/pdf"].includes(url.pathname)
          && /^[A-Za-z0-9_-]{10}$/.test(id) && !/^\d+$/.test(id)
          && (id === paperId || (/^\d+$/.test(paperId) && url.pathname === "/forum"))) return forumUrl(id);
      if (!/^[A-Za-z0-9_-]{10}$/.test(paperId) || /^\d+$/.test(paperId)) continue;
      const schedule = ["icml", "neurips"].includes(venue) && url.hostname === `${venue}.cc`
        && url.pathname.startsWith(`/virtual/${metadata.year}/`);
      // Position-paper records use the forum ID linked by both PMLR and the ICML schedule.
      const position = venue === "icml" && detail.program_type === "Position Paper"
        && url.hostname === "proceedings.mlr.press" && /^\/v\d+\/[^/]+\.html$/.test(url.pathname);
      if (schedule || position) return forumUrl(paperId);
    } catch { continue; }
  }
  return "";
}

export function isOpenReviewPaper(metadata, detail, paperId) {
  return Boolean(reviewForumUrl(metadata, detail, paperId));
}

const reviewRequests = new Map();
export function loadReviewText(metadata, paperId, refresh = false) {
  const params = new URLSearchParams({ year: metadata.year, revision: metadata.revision, paper_id: paperId });
  if (metadata.venue && metadata.venue !== "iclr") params.set("conference", metadata.venue);
  const key = params.toString();
  if (refresh) params.set("refresh", "1");
  const cached = reviewRequests.get(key);
  if (cached && (!refresh || cached.refresh)) return cached.promise;
  const pending = { refresh };
  const deadline = AbortSignal.timeout(REVIEW_TIMEOUT_MS);
  pending.promise = fetch(`/api/reviews?${params}`, { signal: deadline }).then(async response => {
    if (response.status === 409) throw new Error("论文快照已更新，请刷新页面后查看审稿意见。");
    if (response.status === 404) throw new Error("当前年份的快照中找不到这篇论文。");
    const result = await response.json().catch(() => null);
    if (result?.paper_id && result.paper_id !== paperId) throw new Error("评价正文与当前论文不一致，请刷新页面。");
    if (!Array.isArray(result?.reviews) || result.reviews.some(note => !Array.isArray(note?.sections))) {
      throw new Error("暂时无法读取审稿意见，请重试或打开 OpenReview 原始页面。");
    }
    return result;
  }, () => {
    throw new Error("暂时无法连接审稿服务，请重试。");
  }).catch(error => {
    if (deadline.aborted) throw new Error("审稿请求超时，请重试。", { cause: error });
    throw error;
  }).finally(() => { if (reviewRequests.get(key) === pending) reviewRequests.delete(key); });
  reviewRequests.set(key, pending);
  return pending.promise;
}
