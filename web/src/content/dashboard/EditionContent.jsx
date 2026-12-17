import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { binLabel, countAxis, meanLabel, pageOf, papersInSelection, restoreScoreSelection, scoreDistributions, sortPapers, STATUS_LABELS } from "./paper-data.mjs";
import { decisionStatus, paperRecognition } from "./paper-recognition.mjs";
import recognitionAnnouncements from "./paper-recognition.json";
import { loadPaperPreviews, loadPaperDetails } from "./paper-loader.mjs";
import { usePaperSearch } from "./usePaperSearch.mjs";
import { DEFAULT_PAPER_FILTERS, usePaperFilterHistory } from "./usePaperFilterHistory.mjs";
import { CopyTitle, Keywords, KeywordStatus, Scores, DetailBody, ExternalAbstractLink, PaperStatus, missingAbstractNotice } from "./PaperContent.jsx";
import restorationTopics from "./restoration-topics.json";
import { TopicCloud } from "./TopicCloud.jsx";
import { AbstractText, PaperAbstract } from "./AbstractText.jsx";
import { AUTHOR_PREFERENCES_KEY, browserStorage, cachedPaperAliases, HIDE_READ_PAPERS_KEY, loadPaperAliases, PAPER_ALIASES_KEY, paperReadingState, PAPER_READING_PREFIX, PERSONAL_PREFIX, TOPIC_MODE_KEY } from "../shared/paper-reading-state.mjs";
import { openReadingGroupMenu } from "../shared/reading-group-menu.mjs";
import "./iclr.css";

const number = value => value.toLocaleString("zh-CN");
const score = value => value === null ? "—" : value.toFixed(2);
const FUZZY_SCOPES = { all: "全部（标题 + Keywords + 摘要）", both: "标题 + Keywords", keywords: "只查 Keywords", title: "只查标题", abstract: "只查摘要" };
const TOPIC_MODES = { all: "主题同时包含（与）", any: "主题包含任一项（或）" };
const FILTER_STATUS_LABELS = { ...STATUS_LABELS, Accepted: "已录用 / 已发表", "Journal Presentation": "期刊论文", Published: "已发表" };
const REVIEW_POLICY_LABELS = {
  open_discussion: "公开评审",
  accepted_and_opt_in: "录取公开 · 拒稿可选公开",
  not_released: "官方不公开",
  confidential_process: "评审流程保密",
  author_disclosure: "允许作者匿名分享",
  release_unconfirmed: "公开范围待核实",
};

function PaperDetails({ paper, metadata, onProgramTopic }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setDetail(null); setError(null);
    loadPaperDetails(metadata, paper).then(value => { if (active) setDetail(value); })
      .catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [metadata, paper, attempt]);
  if (error) return <div className="iclr-details" role="alert">{error} <button className="iclr-button" onClick={() => setAttempt(attempt + 1)}>重试</button></div>;
  if (!detail) return <div className="iclr-details iclr-muted" role="status">正在加载摘要与评分详情…</div>;
  return <DetailBody paper={paper} metadata={metadata} detail={detail} onProgramTopic={onProgramTopic} />;
}

function Distribution({ bins, selection, onSelect, scale, exact, grouped }) {
  const [hovered, setHovered] = useState(null);
  const maximum = Math.max(1, ...bins.map(bin => bin.count));
  const { ceiling, ticks } = countAxis(maximum);
  const selected = selection !== "all" && selection !== "missing";
  const active = bins.find(bin => bin.bin === (hovered ?? selection));
  return <div className="iclr-distribution">
    <div className="iclr-chart-caption" aria-live="polite">
      <span>{exact ? "每个精确均分一根柱 · 点击查看对应论文" : "每档 0.5 分 · 点击柱子查看论文"}</span>
      {active ? <strong>{active.range} · {number(active.count)} 篇 · {(active.share * 100).toFixed(2)}%</strong>
        : <span className="iclr-muted">纵轴：论文数量</span>}
    </div>
    <div className="iclr-chart-scroll">
      <div className="iclr-histogram" data-reviewed-rows="papers" style={exact ? { minWidth: Math.max(760, bins.length * 35 + 56) } : undefined}>
        <div className="iclr-y-axis" aria-hidden="true">{ticks.map(tick => <span key={tick}>{number(tick)}</span>)}</div>
        <div className="iclr-plot" role="group" aria-label={`平均分分布，${bins.length} 个${exact ? "精确均分" : "半分区间"}`}>
          <div className="iclr-grid-lines" aria-hidden="true">{ticks.map(tick => <span key={tick} />)}</div>
          <div className={`iclr-bars ${exact ? "is-exact" : ""}`} style={{ gridTemplateColumns: `repeat(${bins.length}, minmax(0, 1fr))` }}>
            {/* Exact means use reduced fractions as keys, independent of display rounding. */}
            {bins.map(bin => <button key={bin.bin} type="button"
              className={`iclr-bin ${selection === bin.bin ? "is-selected" : ""} ${selected && selection !== bin.bin ? "is-dimmed" : ""}`}
              aria-pressed={selection === bin.bin}
              aria-label={`${bin.range} 分，${bin.count} 篇，占${grouped ? "本量表" : ""}有评分论文 ${(bin.share * 100).toFixed(2)}%，查看${exact ? "该均分" : "该区间"}论文`}
              title={`${bin.range} 分 · ${number(bin.count)} 篇`}
              onMouseEnter={() => setHovered(bin.bin)} onMouseLeave={() => setHovered(null)}
              onFocus={() => setHovered(bin.bin)} onBlur={() => setHovered(null)}
              onClick={() => onSelect(selection === bin.bin ? "all" : bin.bin)}>
              <span className="iclr-bin-body">
                <span className="iclr-bin-bar" style={{ height: `${100 * bin.count / ceiling}%` }}>
                  <span className="iclr-bin-count">{number(bin.count)}</span>
                </span>
              </span>
              <span className="iclr-bin-label">{exact ? bin.range : (scale.min + bin.bin / 2).toFixed(1)}</span>
            </button>)}
          </div>
        </div>
      </div>
    </div>
    <p className="iclr-chart-note">{exact
      ? `原始评分 ${scale.min}–${scale.max} 分。横轴按精确均分从低到高等距排列，标签保留两位小数。未收录评分的论文单独列出。`
      : <>原始评分 {scale.min}–{scale.max} 分，未换算为十分制。横轴为区间下界，左闭右开；末档 {binLabel(bins.length - 1, scale)} 包含 {scale.max}。分档使用未四舍五入的平均分。</>}</p>
  </div>;
}

export function EditionContent({ snapshot, queries, visible, DataComponent, MetricCard, Section, portal = false }) {
  const allRows = queries.papers.rows;
  const metadata = snapshot.iclr;
  const scale = metadata.ratingScale;
  const venue = metadata.venue || "iclr";
  const [linkedPaperId] = useState(() => new URLSearchParams(window.location.search).get("paper"));
  const [reading] = useState(() => paperReadingState(browserStorage()));
  const [, setReadingVersion] = useState(0);
  const [readKeys, setReadKeys] = useState(() => !linkedPaperId && reading.hideRead ? reading.readKeys({ includeAliases: true }) : null);
  const hideRead = readKeys !== null;
  const editionPrefix = `${venue}/${metadata.year}/`;
  useEffect(() => {
    let active = true;
    function refreshReading() {
      setReadKeys(!linkedPaperId && reading.hideRead ? reading.readKeys({ includeAliases: true }) : null);
      setReadingVersion(version => version + 1);
    }
    function onStorage(event) {
      if (event.key === PAPER_ALIASES_KEY) {
        reading.setAliases(cachedPaperAliases(browserStorage()));
        refreshReading();
        return;
      }
      if (event.key === null || event.key === AUTHOR_PREFERENCES_KEY || event.key === HIDE_READ_PAPERS_KEY
        || event.key === TOPIC_MODE_KEY || event.key.startsWith(PAPER_READING_PREFIX) || event.key.startsWith(PERSONAL_PREFIX)) refreshReading();
    }
    function onPageShow(event) { if (event.persisted) refreshReading(); }
    function onVisibilityChange() { if (document.visibilityState === "visible") refreshReading(); }
    loadPaperAliases(browserStorage()).then(aliases => {
      if (active) { reading.setAliases(aliases); refreshReading(); }
    });
    window.addEventListener("storage", onStorage);
    window.addEventListener("pageshow", onPageShow);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      active = false;
      window.removeEventListener("storage", onStorage);
      window.removeEventListener("pageshow", onPageShow);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [linkedPaperId, reading]);

  function toggleRead(key, button, title) {
    const read = !reading.isRead(key);
    if (read && hideRead && document.activeElement === button) {
      const item = button.closest(".iclr-paper-item");
      const neighbor = item.nextElementSibling ?? item.previousElementSibling;
      const target = neighbor?.querySelector(".iclr-paper-title")
        ?? item.closest(".iclr-dashboard").querySelector(".iclr-hide-read input");
      target?.focus({ preventScroll: true });
    }
    reading.mark(key, read, title);
    if (hideRead) setReadKeys(reading.readKeys({ includeAliases: true }));
    setReadingVersion(version => version + 1);
  }
  const iclr = venue === "iclr";
  const exact = metadata.exactScores ?? metadata.year === 2027;
  const hasRatings = useMemo(() => allRows.some(row => row.rating_count > 0), [allRows]);
  const iclr2027 = iclr && metadata.year === 2027;
  const missingSubmissionCount = metadata.officialSubmissionCount === null && metadata.reportedSubmissionCount == null;
  const coverageNote = metadata.kind !== "journal" && missingSubmissionCount && allRows.length
    ? ` · ${metadata.source.includes("镜像") ? "镜像" : "本地"}收录 ${number(allRows.length)} 篇，官方总投稿仍待核实`
    : metadata.officialCoverageVerified ? "" : " · 尚未确认官方全量覆盖";
  const announcement = recognitionAnnouncements[`${venue}/${metadata.year}`];
  const recognition = useMemo(() => paperRecognition(allRows, announcement, metadata.presentations), [allRows, announcement, metadata.presentations]);
  const recognitionSources = new Map();
  for (const { label, source } of recognition) {
    if (!source) continue;
    if (!recognitionSources.has(source)) recognitionSources.set(source, []);
    recognitionSources.get(source).push(label);
  }
  const statuses = useMemo(() => [...new Set(allRows.map(row => decisionStatus(row.status, metadata.kind)))], [allRows, metadata.kind]);
  const defaultTopicMode = reading.topicMode;
  const [savedFilters, recordFilters, finishTyping] = usePaperFilterHistory(defaultTopicMode);
  const topicMode = savedFilters.topicMode ?? defaultTopicMode;
  const scales = metadata.scoreScales;
  const canSearchAuthors = Boolean(metadata.authorPaperCount);
  // Keep history intact while applying only filters supported by this snapshot.
  const filters = useMemo(() => {
    const decision = decisionStatus(savedFilters.status, metadata.kind);
    const status = statuses.includes(decision) ? decision : "all";
    const authorInput = canSearchAuthors ? savedFilters.authorInput : "";
    return { ...savedFilters, status, authorInput, ...restoreScoreSelection(allRows, savedFilters, exact, scales) };
  }, [allRows, savedFilters, statuses, metadata.kind, exact, scales, canSearchAuthors]);
  const { input, keywordInput, excludeInput, keywordScope, authorInput, topics, programInput, listInput,
    status, recognitionLabel, selection, selectionScale, scoreScale, order, page } = filters;
  const sortedRows = useMemo(() => sortPapers(allRows, order, scales), [allRows, order, scales]);
  const programTopicsById = useMemo(() => new Map(allRows.filter(row => row.official_topics?.length).map(row =>
    [row.id, row.official_topics.map(topic => topic.normalize("NFKC").toLowerCase())])), [allRows]);
  const hasProgramTopics = !linkedPaperId && programTopicsById.size > 0;
  const requestedProgramQuery = hasProgramTopics ? programInput.trim().normalize("NFKC").toLowerCase() : "";
  const [appliedProgramQuery, setAppliedProgramQuery] = useState(requestedProgramQuery);
  useEffect(() => {
    if (!requestedProgramQuery) {
      setAppliedProgramQuery("");
      return;
    }
    const timeout = setTimeout(() => setAppliedProgramQuery(requestedProgramQuery), 200);
    return () => clearTimeout(timeout);
  }, [requestedProgramQuery]);
  const programQuery = requestedProgramQuery ? appliedProgramQuery : "";
  const visibleRows = useMemo(() => readKeys?.size ? sortedRows.filter(row => !readKeys.has(editionPrefix + row.id)) : sortedRows,
    [sortedRows, readKeys, editionPrefix]);
  const chosenScale = scales?.[selectionScale];
  const label = value => {
    const valueLabel = exact ? meanLabel(value) : binLabel(value, chosenScale || scale);
    return chosenScale ? `${chosenScale.label} · ${valueLabel}` : valueLabel;
  };
  const tabs = { list: "论文列表", topics: "主题分析", ...(hasRatings ? { scores: "评分分布" } : {}), stats: "收录统计" };
  const view = portal && Object.hasOwn(tabs, filters.view) ? filters.view : "list";
  const [advanced, setAdvanced] = useState(() => Boolean(requestedProgramQuery));
  const showing = name => !portal || view === name;
  const topicControls = useRef(null);
  const pendingTopicFocus = useRef(null);
  const topicKeys = useMemo(() => topics.map(topic => topic.key), [topics]);
  const activeTopicMode = topicKeys.length ? topicMode : "all";
  useLayoutEffect(() => {
    const key = pendingTopicFocus.current;
    if (key === null) return;
    pendingTopicFocus.current = null;
    const controls = topicControls.current;
    if (!controls) return;
    const button = Array.from(controls.querySelectorAll("button[data-selected-topic]"))
      .find(element => element.dataset.selectedTopic === key);
    (button ?? controls.querySelector("select"))?.focus();
  }, [topics]);
  function toggleTopic(topic, event) {
    const index = topicKeys.indexOf(topic.key);
    if (index < 0 && topics.length >= 12) return;
    const next = index < 0 ? [...topics, topic] : topics.filter(value => value.key !== topic.key);
    // The cloud and ranking are replaced for the new scope. Keep keyboard focus on the selection controls.
    if (event?.currentTarget === document.activeElement && (event.type === "keydown" || event.detail === 0)) {
      pendingTopicFocus.current = index < 0 ? topic.key : next[index]?.key ?? next.at(-1)?.key ?? "";
    }
    recordFilters({ topics: next });
  }
  const setSelection = (selection, key = null) => recordFilters({ ...(portal && selection !== "all" ? { view: "list" } : {}), selection, selectionScale: selection === "all" || selection === "missing" ? null : key });
  const query = input.trim(), keywordQuery = keywordInput.trim(), excludeQuery = excludeInput.trim();
  const authorQuery = authorInput.trim(), listQuery = listInput.trim();
  const noKeywords = metadata.keywordPaperCount === 0;
  const emptyKeywordScope = !linkedPaperId && noKeywords && keywordScope === "keywords";
  const scopeLabels = noKeywords ? { ...FUZZY_SCOPES, all: "标题 + 摘要", keywords: "只查 Keywords（本届暂无）" } : FUZZY_SCOPES;
  const selectKeyword = value => recordFilters({ keywordInput: value });
  const recognized = recognition.find(view => view.label === recognitionLabel);
  const [expanded, setExpanded] = useState(linkedPaperId);
  const queryWords = new Set(keywordQuery.normalize("NFKC").toLowerCase().split(/[^\p{L}\p{N}]+/u));
  const canExpand = restorationTopics.some(topic => topic.parents.some(alias => alias.split(" ").every(word => queryWords.has(word))));
  const expand = canExpand && filters.subtopics;
  const hasFilters = topics.length > 0 || Object.entries(DEFAULT_PAPER_FILTERS).some(([key, value]) =>
    key !== "topics" && key !== "order" && key !== "page" && (key !== "programInput" || hasProgramTopics)
    && (value === "" ? Boolean(filters[key].trim()) : filters[key] !== value));
  const search = usePaperSearch(metadata, query, keywordQuery, keywordScope, authorQuery, topicKeys, activeTopicMode, emptyKeywordScope ? "" : excludeQuery, expand);
  const listSearch = usePaperSearch(metadata, listQuery);
  const searching = search.loading;
  const searchError = search.error;
  const retrySearch = search.retry;
  useLayoutEffect(() => {
    if (!searching && !listSearch.loading) finishTyping();
  }, [finishTyping, searching, searchError, search.ids, listSearch.loading, listSearch.error, listSearch.ids]);
  const scoped = useMemo(() => visibleRows.filter(row => (status === "all" || decisionStatus(row.status, metadata.kind) === status)
    && (scoreScale === "all" || row.score_scale_key === scoreScale)
    && (!linkedPaperId || row.id === linkedPaperId)
    && (!programQuery || programTopicsById.get(row.id)?.some(topic => topic.includes(programQuery)))), [visibleRows, status, metadata.kind, scoreScale, linkedPaperId, programQuery, programTopicsById]);
  const scopeRows = useMemo(() => search.active ? scoped.filter(row => search.ids?.has(row.id)) : scoped,
    [scoped, search.active, search.ids]);
  const recognitionCounts = useMemo(() => recognition.map(({ ids }) =>
    scopeRows.length === allRows.length ? ids.size : scopeRows.reduce((count, row) => count + Number(ids.has(row.id)), 0)),
    [recognition, scopeRows, allRows.length]);
  const baseRows = useMemo(() => recognized ? scopeRows.filter(row => recognized.ids.has(row.id)) : scopeRows, [scopeRows, recognized]);
  const distributions = useMemo(() => scoreDistributions(baseRows, allRows, exact, scale, scales, scoreScale),
    [baseRows, allRows, exact, scale, scales, scoreScale]);
  const chartRows = useMemo(() => distributions.flatMap(({ key, scale, bins }) => key ? bins.map(bin => ({ ...bin, scale: scale.label })) : bins), [distributions]);
  const selectedRows = useMemo(() => papersInSelection(baseRows, selection, scales, selectionScale), [baseRows, selection, scales, selectionScale]);
  const matching = useMemo(() => listSearch.active ? selectedRows.filter(row => listSearch.ids?.has(row.id)) : selectedRows,
    [selectedRows, listSearch.active, listSearch.ids]);
  // In OR mode another term may have no papers in common with the current selection.
  const suggestUnion = showing("topics") && topicMode === "any" && topics.length > 0;
  const candidates = usePaperSearch(metadata, suggestUnion ? query : "", suggestUnion ? keywordQuery : "",
    keywordScope, suggestUnion ? authorQuery : "", [], "all", suggestUnion && !emptyKeywordScope ? excludeQuery : "", expand);
  const cloudRows = useMemo(() => {
    if (!suggestUnion) return matching;
    const pool = scoped.filter(row => (!recognized || recognized.ids.has(row.id))
      && (!candidates.active || candidates.ids?.has(row.id)) && (!listSearch.active || listSearch.ids?.has(row.id)));
    return papersInSelection(pool, selection, scales, selectionScale);
  }, [suggestUnion, matching, scoped, recognized, candidates.active, candidates.ids, listSearch.active, listSearch.ids,
    selection, scales, selectionScale]);
  const pagination = useMemo(() => pageOf(matching, page), [matching, page]);
  useEffect(() => {
    if (expanded && !searching && !listSearch.loading && !searchError && !listSearch.error
        && !pagination.rows.some(row => row.id === expanded)) setExpanded(null);
  }, [expanded, pagination.rows, searching, searchError, listSearch.loading, listSearch.error]);
  const scrollToPapers = () => document.getElementById("edition-papers")?.scrollIntoView();
  function changePage(page) {
    recordFilters({ page });
    scrollToPapers();
  }
  const pageIds = pagination.rows.map(row => row.id).join(",");
  const [previews, setPreviews] = useState(null);
  const [previewError, setPreviewError] = useState(null);
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const { keywords = {}, abstracts = {} } = previews?.metadata === metadata ? previews : {};
  useEffect(() => {
    const ids = pageIds ? pageIds.split(",") : [];
    const current = previews?.metadata === metadata ? previews : null;
    // Keeping the overlap avoids collapsing the other abstracts when a read paper is hidden.
    const missing = ids.filter(id => !Object.hasOwn(current?.abstracts ?? {}, id));
    if (!missing.length) return;
    const controller = new AbortController();
    loadPaperPreviews(metadata, missing, controller.signal)
      .then(value => {
        if (controller.signal.aborted) return;
        const forPage = field => Object.fromEntries(ids.map(id => [id, value[field][id] ?? current?.[field][id]]));
        setPreviews({ metadata, keywords: forPage("keywords"), abstracts: forPage("abstracts") });
        setPreviewError(null);
      })
      .catch(error => {
        if (!controller.signal.aborted) setPreviewError({ metadata, pageIds, attempt: previewAttempt, message: error.message });
      });
    return () => controller.abort();
  }, [metadata, pageIds, previewAttempt, previews]);
  const failedPreview = previewError?.metadata === metadata && previewError.pageIds === pageIds
    && previewError.attempt === previewAttempt ? previewError.message : null;
  const scored = chartRows.reduce((sum, bin) => sum + bin.count, 0);
  const missing = baseRows.length - scored;
  const scopeFilters = [
    ...(scoreScale !== "all" ? [{ id: "score-scale", label: "评分量表", value: scales[scoreScale].label }] : []),
    ...(hideRead ? [{ id: "hide-read", label: "阅读状态", value: "隐藏已读" }] : []),
    ...(recognized ? [{ id: "recognition", label: "奖项与展示", value: recognized.label }] : []),
    ...(status !== "all" ? [{ id: "status", label: "投稿状态", value: FILTER_STATUS_LABELS[status] || status }] : []),
    ...(query.trim() ? [{ id: "search", label: "标题或摘要", value: query.trim() }] : []),
    ...(keywordQuery.trim() ? [{ id: "keywords", label: FUZZY_SCOPES[keywordScope], value: keywordQuery.trim() }] : []),
    ...(expand ? [{ id: "subtopics", label: "模糊查询", value: "包含修复子方向" }] : []),
    ...(excludeQuery ? [{ id: "exclude", label: `模糊排除（${scopeLabels[keywordScope]}）`, value: excludeQuery }] : []),
    ...(authorQuery ? [{ id: "authors", label: "作者", value: authorQuery }] : []),
    ...(programQuery ? [{ id: "program", label: "官方日程主题", value: programInput.trim() }] : []),
    ...(topics.length ? [{ id: "topics", label: TOPIC_MODES[topicMode], value: topics.map(topic => topic.label).join("、") }] : []),
  ];
  const tableFilters = [...scopeFilters, ...(selection === "all" ? [] : [{ id: "score-range", label: exact ? "精确平均分" : "平均分区间", value: selection === "missing" ? "未收录评分" : label(selection) }]),
    ...(listQuery.trim() ? [{ id: "selection-search", label: "当前结果内搜索", value: listQuery.trim() }] : [])];
  const selectionLabel = linkedPaperId ? "论文详情"
    : selection === "missing" ? "未收录评分的论文"
    : selection !== "all" ? `${label(selection)} 分`
    : recognized?.label ?? (tableFilters.length ? "筛选结果" : "全部论文");
  const retrieved = new Date(snapshot.iclr.retrievedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
  const editionNav = portal ? <nav className="iclr-library-nav" aria-label="年份"><div>{[2025, 2026, 2027].map(year => <a key={year} href={`/${venue}/${year}/`} aria-current={metadata.year === year ? "page" : undefined}>{year}</a>)}</div></nav> : <nav className="iclr-library-nav" aria-label="论文库导航"><div><a href="/">← 论文库首页</a><a href="/reading-list/">待阅读</a><a href="/authors/">作者跟踪</a></div><div><span>{metadata.label || "ICLR"}</span>{[2025, 2026, 2027].map(year => <a key={year} href={`/${venue}/${year}/`} aria-current={!linkedPaperId && metadata.year === year ? "page" : undefined}>{year}</a>)}</div></nav>;
  const audit = metadata.presentations;
  const [provenanceOpen, setProvenanceOpen] = useState(false);
  const [liveCoverage, setLiveCoverage] = useState(null);
  const hasCoverage = Boolean(metadata.reviewCoverage);
  const { year, revision } = metadata;
  useEffect(() => {
    if (!provenanceOpen || !hasCoverage || !revision) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ conference: venue, year, revision });
    fetch(`/api/review-coverage?${params}`, { signal: controller.signal })
      .then(response => response.ok ? response.json() : null)
      .then(data => {
        if (!controller.signal.aborted && data?.revision === revision) {
          setLiveCoverage({ venue, year, data });
        }
      })
      .catch(() => { /* The built snapshot remains available when the local server is unreachable. */ });
    return () => controller.abort();
  }, [provenanceOpen, hasCoverage, venue, year, revision]);
  const coverage = liveCoverage?.venue === venue && liveCoverage.year === year && liveCoverage.data.revision === revision
    ? liveCoverage.data : metadata.reviewCoverage;
  const showCheckedEmpty = coverage?.tracks?.some(track => track.checked_empty > 0);
  const statisticsLinks = metadata.statisticsSources?.length > 0 && <p>
    {metadata.statisticsSources.map(({ label, url }, index) => <React.Fragment key={url}>
      {index > 0 && " · "}<a href={url} target="_blank" rel="noopener noreferrer">{label} ↗</a>
    </React.Fragment>)}
  </p>;
  if (metadata.datasetStatus && !["available", "existing"].includes(metadata.datasetStatus)) return <article className="iclr-dashboard">
    {editionNav}
    <Section id="coverage-heading" title={`${metadata.conference} · ${metadata.availabilityNotice?.label ?? (metadata.datasetStatus === "not_held" ? "本年份不举办" : "公开数据暂未取得")}`}>
      {metadata.availabilityNotice
        ? <p>{metadata.availabilityNotice.description} <a href={metadata.availabilityNotice.url} target="_blank" rel="noopener noreferrer">查看来源 ↗</a></p>
        : <p className="iclr-source-note">{metadata.coverageMessage}</p>}
      {metadata.availabilityNotice && statisticsLinks && <p className="iclr-source-note">{metadata.coverageMessage}</p>}
      {statisticsLinks}
      {audit?.note && <p>{audit.note} {audit.source && <a href={audit.source} target="_blank" rel="noopener noreferrer">官方日程 ↗</a>}</p>}
      {!metadata.availabilityNotice && <p><a href={metadata.homepage} target="_blank" rel="noopener noreferrer">查看官方网站 ↗</a></p>}
      <p className="iclr-muted">论文快照检查时间：{retrieved}（北京时间）。</p>
    </Section>
  </article>;
  return <article className="iclr-dashboard">
    {!portal && editionNav}
    <header className="iclr-edition-header">
      <h1>{metadata.conference}</h1>
      {portal ? editionNav : !linkedPaperId && <a href="#edition-papers" onClick={event => {
        event.preventDefault();
        scrollToPapers();
      }}>查看论文列表 ↓</a>}
    </header>
    {!linkedPaperId && <>
    <div className="iclr-filters">
      <label className="iclr-keyword-filter"><span>搜索论文</span><input type="search" name="keywords" maxLength={500} value={keywordInput} onChange={event => recordFilters({ keywordInput: event.target.value }, "keywordInput")} onBlur={finishTyping} aria-describedby="fuzzy-search-scope" placeholder="标题、关键词、摘要，支持中英文主题…" /></label>
      <label className="iclr-author-filter"><span>作者搜索</span><input type="search" name="authors" maxLength={500} value={authorInput}
        onChange={event => recordFilters({ authorInput: event.target.value }, "authorInput")} onBlur={finishTyping} disabled={!canSearchAuthors} aria-describedby="author-search-availability"
        placeholder={canSearchAuthors ? "作者姓名，支持部分匹配…" : "当前快照未提供公开作者"} /></label>
      <label><span>投稿状态</span><select name="paper-status" value={status} onChange={event => recordFilters({ status: event.target.value })}>
        <option value="all">全部状态</option>{statuses.map(value => <option key={value} value={value}>{FILTER_STATUS_LABELS[value] || value}</option>)}
      </select></label>
      {portal && <button className="iclr-button" type="button" aria-expanded={advanced}
        onClick={() => setAdvanced(value => !value)}>高级筛选 {advanced ? "−" : "+"}</button>}
      {hasFilters && <button type="button" className="iclr-button" onClick={() => recordFilters({ ...DEFAULT_PAPER_FILTERS, order })}>重置筛选</button>}
      {(!portal || advanced) && <>
      {scales && <label><span>评分量表</span><select name="score-scale" value={scoreScale}
        onChange={event => recordFilters({ scoreScale: event.target.value, selection: "all", selectionScale: null })}>
        <option value="all">全部量表</option>
        {Object.entries(scales).map(([key, value]) => <option key={key} value={key}>{value.label} · {value.min}–{value.max} 分</option>)}
      </select></label>}
      <label className="iclr-search"><span>连续文字</span><input type="search" name="paper-search" maxLength={500} value={input} onChange={event => recordFilters({ input: event.target.value }, "input")} onBlur={finishTyping} placeholder="搜索标题或摘要…" /></label>
      {hasProgramTopics && <label><span>官方日程主题</span><input type="search" name="official-program-topic"
        maxLength={200} value={programInput} onChange={event => recordFilters({ programInput: event.target.value }, "programInput")}
        onBlur={finishTyping} placeholder="输入会议公开主题…" /></label>}
      <label className="iclr-keyword-filter"><span>模糊排除</span><input type="search" name="exclude" maxLength={500} value={excludeInput} onChange={event => recordFilters({ excludeInput: event.target.value }, "excludeInput")} onBlur={finishTyping} aria-describedby="fuzzy-search-scope" placeholder="输入要排除的词…" /></label>
      <label><span>模糊匹配范围</span><select name="keyword-scope" value={keywordScope} onChange={event => recordFilters({ keywordScope: event.target.value })}>
        {Object.entries(scopeLabels).filter(([value]) => value !== "both" || !noKeywords || keywordScope === "both")
          .map(([value, text]) => <option key={value} value={value} disabled={value === "keywords" && noKeywords}>{text}</option>)}
      </select></label>
      </>}
    </div>
    {canExpand && <label className="iclr-expand-search"><input type="checkbox" checked={filters.subtopics}
      onChange={event => recordFilters({ subtopics: event.target.checked })} /> 包含子方向 <span>超分辨率、去噪、去模糊等</span></label>}
    {(!portal || advanced) && <details className="iclr-provenance"><summary>搜索规则与字段覆盖</summary>
    <p id="fuzzy-search-scope" className="iclr-author-note iclr-muted">模糊查询和排除共用范围（{scopeLabels[keywordScope]}）。多个词须全部命中，可分布在不同字段，忽略大小写和词序。“连续文字”按连续文字匹配。</p>
    {Number.isInteger(metadata.keywordPaperCount) && <p className="iclr-author-note iclr-muted">{noKeywords
      ? "本届尚无公开 Keywords。可搜索标题或摘要，也可点击词云中的主题筛选论文。"
      : `当前快照中有 ${number(metadata.keywordPaperCount)} / ${number(allRows.length)} 篇提供 Keywords。`}</p>}
    <p id="author-search-availability" className="iclr-author-note iclr-muted">{canSearchAuthors
      ? `${number(metadata.authorPaperCount)} / ${number(allRows.length)} 篇有作者信息；支持姓名部分匹配，多个词需匹配同一位作者。`
      : iclr2027
        ? <>当前快照尚无会议正式作者名单。同步正式署名后即可搜索。 <a href="https://iclr.cc/Conferences/2027/AuthorGuidelines#reviewing-process" target="_blank" rel="noopener noreferrer">官方作者指南 ↗</a></>
        : "当前年份的快照未提供会议公开作者信息，暂不可按作者搜索。"}</p>
    </details>}
    {recognition.length > 0 && <div className="iclr-topic-filters" role="group" aria-label="奖项与展示" aria-busy={searching || undefined}>
      <button type="button" className={`iclr-button${!recognized ? " is-active" : ""}`} aria-pressed={!recognized} onClick={() => recordFilters({ recognitionLabel: null })}>全部</button>
      {recognition.map((view, index) => <button key={view.label} type="button" className={`iclr-button${view === recognized ? " is-active" : ""}`}
        aria-pressed={view === recognized} onClick={() => recordFilters({ recognitionLabel: view.label })}>{view.label} · {searching || searchError ? "—" : number(recognitionCounts[index])}</button>)}
      {recognized?.source && <a href={recognized.source} target="_blank" rel="noopener noreferrer">查看来源 ↗</a>}
    </div>}
    {portal && <nav className="edition-tabs" aria-label="论文视图">
      {Object.entries(tabs).map(([name, text]) => <button type="button" key={name}
        aria-pressed={view === name} onClick={() => recordFilters({ view: name, page })}>
        {text}{name === "list" && <span>{searching || listSearch.loading || searchError || listSearch.error ? "…" : number(matching.length)}</span>}
      </button>)}
    </nav>}
    {portal && <div className="edition-active">
      {!advanced && tableFilters.filter(f => ["search", "exclude", "program", "score-scale"].includes(f.id)).map(f =>
        <span key={f.id}>{f.label} · {f.value}</span>)}
      {keywordScope !== "all" && !advanced && <span>范围 · {scopeLabels[keywordScope]}</span>}
      {selection !== "all" && <button type="button" onClick={() => setSelection("all")}>{selectionLabel} ×</button>}
    </div>}
    {(showing("topics") || topics.length > 0) && <div ref={topicControls} className="iclr-topic-filters" role="group" aria-label="主题筛选">
      <select name="topic-mode" aria-label="主题匹配方式" value={topicMode} onChange={event => {
        recordFilters({ topicMode: event.target.value });
        reading.setTopicMode(event.target.value);
      }}>
        {Object.entries(TOPIC_MODES).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
      {topics.map(topic => <button key={topic.key} type="button" className="iclr-topic-pill" data-selected-topic={topic.key}
        aria-label={`移除主题 ${topic.label}`} onClick={event => toggleTopic(topic, event)}>{topic.label}<span aria-hidden="true">×</span></button>)}
      {topics.length > 0 && <button type="button" className="iclr-button" onClick={() => recordFilters({ topics: [] })}>清除主题</button>}
    </div>}
    </>}
    {emptyKeywordScope && (keywordQuery || excludeQuery) && <div className="iclr-list-search" role="status">
      <p>{keywordQuery ? "本届尚无公开 Keywords，关键词查询结果为 0 篇。" : "本届尚无公开 Keywords，排除词未影响现有结果。"}</p>
      <button type="button" className="iclr-button" onClick={() => recordFilters({ keywordScope: "all" })}>改查标题和摘要</button>
    </div>}
    {!linkedPaperId && <>
    {searching && <p className="iclr-search-status iclr-muted" role="status">正在搜索论文、关键词和作者…</p>}
    {searchError && <p role="alert">{searchError} <button className="iclr-button" onClick={retrySearch}>重试搜索</button></p>}
    {showing("stats") && <>
    <div className={hasRatings ? "iclr-metrics" : "iclr-metrics iclr-metrics-single"}>
      {[
        ["paper-total", "论文总数", baseRows.length], ["paper-scored", "已收录评分", scored], ["paper-unscored", "未收录评分", missing],
      ].filter(([id]) => hasRatings || id === "paper-total").map(([id, title, count]) => visible(id) && <MetricCard key={id} id={id} queryId="papers" title={title} value={number(count)}
        loading={searching} loadingError={searchError || undefined} onRetry={retrySearch}
        displayRows={[{ category: title, count }]} sourceRows={baseRows} scopeFilters={scopeFilters} />)}
    </div>
    {audit?.announcements?.map(({ label, description, url }) => <p key={url} className="iclr-source-note">
      {description} <a href={url} target="_blank" rel="noopener noreferrer">{label} ↗</a>
    </p>)}
    <details className="iclr-provenance" open={portal || undefined} onToggle={event => setProvenanceOpen(event.currentTarget.open)}><summary>数据来源与收录范围</summary>
      <p>{metadata.source} · 快照 {retrieved}（北京时间）{coverageNote}</p>
      {metadata.coverageMessage && <p>{metadata.coverageMessage}{metadata.coverageNoticeSource && <>
        {" "}<a href={metadata.coverageNoticeSource.url} target="_blank" rel="noopener noreferrer">{metadata.coverageNoticeSource.label} ↗</a>
      </>}</p>}
      {statisticsLinks}
      {recognitionSources.size > 0 && <p>
        奖项与展示来源
        {[...recognitionSources].map(([url, labels]) => <React.Fragment key={url}>
          {" · "}<a href={url} target="_blank" rel="noopener noreferrer">{labels.join("、")} ↗</a>
        </React.Fragment>)}
      </p>}
      {coverage && <p data-reviewed-rows>
        公开审稿正文 · {number(coverage.with_text)} / {number(coverage.papers - coverage.journal_presentations - (coverage.reproduction_presentations ?? 0) - (coverage.demo_presentations ?? 0))} 篇已收录，共 {number(coverage.review_notes)} 条
        {coverage.checked_empty > 0 && ` · ${number(coverage.checked_empty)} 篇查询时未见公开正文`}
        {coverage.without_verified_result > 0 && ` · ${number(coverage.without_verified_result)} 篇尚无核验结果`}
        {coverage.journal_presentations > 0 && ` · 另有 ${number(coverage.journal_presentations)} 篇受邀期刊展示`}
        {coverage.reproduction_presentations > 0 && ` · ${number(coverage.reproduction_presentations)} 篇 MLRC 复现展示`}
        {coverage.demo_presentations > 0 && ` · 另有 ${number(coverage.demo_presentations)} 项现场演示`}
      </p>}
      {coverage && <p className="iclr-muted" data-reviewed-rows>本地统计 {coverage.checked_at}
        {coverage.latest_text_cache_date && ` · 最新正文缓存 ${coverage.latest_text_cache_date}`}（UTC）</p>}
      {coverage?.tracks?.length > 1 && <div className="iclr-review-tracks">
        <table id="review-coverage-tracks" aria-label="各赛道公开审稿正文覆盖" data-reviewed-rows>
          <thead><tr><th scope="col">赛道</th><th scope="col" className="iclr-review-policy">公开政策</th>
            <th scope="col">已收录 / 本地论文</th>
            {showCheckedEmpty && <th scope="col">查询时未见公开正文</th>}
            <th scope="col">尚无核验结果</th><th scope="col">审稿条数</th></tr></thead>
          <tbody>{coverage.tracks.map(track => {
            const policy = metadata.reviewPolicy?.tracks?.[track.label] ?? metadata.reviewPolicy;
            const policyLabel = REVIEW_POLICY_LABELS[policy?.code] ?? policy?.label ?? "—";
            return <tr key={track.label}>
              <th scope="row">{track.label === "Main Conference Track" ? "主赛道" : track.label}</th>
              <td className="iclr-review-policy">{policy?.url
                ? <a href={policy.url} title={policy.label} target="_blank" rel="noopener noreferrer">{policyLabel} ↗</a>
                : policyLabel}</td>
              <td>{number(track.with_text)} / {number(track.papers)}</td>
              {showCheckedEmpty && <td>{number(track.checked_empty)}</td>}
              <td>{number(track.without_verified_result)}</td>
              <td>{number(track.review_notes)}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>}
      {audit?.note && <p>{audit.note} {audit.source && <a href={audit.source} target="_blank" rel="noopener noreferrer">官方日程 ↗</a>}</p>}
    </details>
    {portal && <a className="iclr-muted" href="?dashboard=1">打开原版分析面板 ↗</a>}
    </>}
    {showing("scores") && hasRatings && <Section id="score-distribution-heading" title={exact ? "精确平均分分布" : "平均分分布"} spacing="after-metrics">
      {visible("score-distribution") && <DataComponent id="score-distribution" queryId="papers" kind="custom" variant="card"
        title="平均分分布" showHeading={false} loading={searching} loadingError={searchError || undefined} onRetry={retrySearch} displayRows={chartRows} sourceRows={baseRows} scopeFilters={scopeFilters}>
        {distributions.map(({ key, scale: groupScale, bins }) => <div key={key || "edition"} className="iclr-score-distribution-group">
          {key && <h3>{groupScale.label} <span className="iclr-muted">· {groupScale.min}–{groupScale.max} 分</span></h3>}
          {bins.length ? <Distribution bins={bins} selection={key === selectionScale ? selection : "all"} onSelect={value => setSelection(value, key)} scale={groupScale} exact={exact} grouped={Boolean(key)} />
            : <p className="iclr-empty" role="status">当前筛选没有可绘制的平均分。</p>}
        </div>)}
        <div className="iclr-range-controls">
          <button type="button" className={`iclr-button ${selection === "all" ? "is-active" : ""}`} aria-pressed={selection === "all"} onClick={() => setSelection("all")}>{exact ? "全部均分" : "全部区间"}</button>
          <button type="button" className={`iclr-button ${selection === "missing" ? "is-active" : ""}`} aria-pressed={selection === "missing"} onClick={() => setSelection("missing")}>未收录评分 · {number(missing)} 篇</button>
          {selection !== "all" && selection !== "missing" && <span className="iclr-selection-pill">已选 {label(selection)} <button type="button" aria-label={exact ? "清除均分选择" : "清除分数区间"} onClick={() => setSelection("all")}>×</button></span>}
        </div>
      </DataComponent>}
    </Section>}
    {showing("topics") && <Section id="topic-cloud-heading" title="主题词云">
      {visible("topic-cloud") && <TopicCloud DataComponent={DataComponent} metadata={metadata} rows={cloudRows} domain={allRows} selected={topics} onSelect={toggleTopic}
        scopeFilters={suggestUnion ? tableFilters.filter(f => f.id !== "topics") : tableFilters}
        busy={searching || listSearch.loading || candidates.loading} error={searchError || listSearch.error || candidates.error}
        retryScope={searchError ? retrySearch : candidates.error ? candidates.retry : listSearch.retry} />}
      {suggestUnion && <p className="iclr-muted">「或」模式保留选词前的候选范围，当前匹配 {number(matching.length)} 篇。</p>}
    </Section>}
    </>}
    {showing("list") && <>
    <div id="edition-papers" />
    <Section id="paper-list-heading" title={linkedPaperId ? "论文详情" : "对应论文"}>
      {!linkedPaperId && (!portal || advanced || listInput) && visible("paper-list") && <div className="iclr-list-search">
        <label><span>搜索当前筛选结果</span><input type="search" name="selection-search" maxLength={500} value={listInput}
          onChange={event => recordFilters({ listInput: event.target.value }, "listInput")} onBlur={finishTyping} aria-describedby="selection-search-scope" placeholder="在已选论文中搜索标题或摘要…" /></label>
        {listInput && <button type="button" className="iclr-button" onClick={() => recordFilters({ listInput: "" })}>清除结果内搜索</button>}
        <p id="selection-search-scope" className="iclr-muted">{searchError ? "筛选范围暂不可用，请重试上方搜索。" : searching ? "正在更新筛选范围…" : `搜索范围：${metadata.conference} · 当前筛选下的全部 ${number(selectedRows.length)} 篇论文（含所有分页）。`}</p>
        {listSearch.loading && <p className="iclr-list-search-status iclr-muted" role="status">正在搜索当前筛选结果…</p>}
        {listSearch.error && <p role="alert">{listSearch.error} <button className="iclr-button" onClick={listSearch.retry}>重试结果内搜索</button></p>}
      </div>}
      {(linkedPaperId || visible("paper-list")) && <DataComponent id="paper-list" queryId="papers" kind="table" title="对应论文" showHeading={false}
        loading={searching || listSearch.loading} loadingError={searchError || listSearch.error || undefined} onRetry={searchError ? retrySearch : listSearch.retry}
        displayRows={pagination.rows} sourceRows={matching} scopeFilters={tableFilters}>
        {!linkedPaperId && <div className="iclr-table-toolbar">
          <p aria-live="polite"><strong>{selectionLabel}</strong><span className="iclr-muted"> · {number(matching.length)} 篇</span></p>
          <div className="iclr-table-controls">
            <label className="iclr-hide-read"><input type="checkbox" checked={hideRead} onChange={event => {
              reading.setHideRead(event.target.checked);
              setReadKeys(event.target.checked ? reading.readKeys({ includeAliases: true }) : null);
              setReadingVersion(version => version + 1);
            }} /> 隐藏已读</label>
            {hasRatings && <label><span className="iclr-sr-only">排序方式</span><select value={order} onChange={event => recordFilters({ order: event.target.value })}>
              <option value="desc">{scales && scoreScale === "all" ? "按量表分组 · 组内均分从高到低" : "平均分：从高到低"}</option>
              <option value="asc">{scales && scoreScale === "all" ? "按量表分组 · 组内均分从低到高" : "平均分：从低到高"}</option>
            </select></label>}
          </div>
        </div>}
        {failedPreview && <p role="alert">{failedPreview} <button className="iclr-button" onClick={() => setPreviewAttempt(attempt => attempt + 1)}>重试</button></p>}
        {!reading.available && <p className="iclr-muted" role="status">浏览器存储不可用，阅读状态仅在当前页面有效。</p>}
        <ul className="iclr-paper-list" role="list" aria-label={selectionLabel} data-reviewed-rows="papers">
          {pagination.rows.map(paper => {
            const rowScale = scales?.[paper.score_scale_key];
            const isOpen = expanded === paper.id;
            const readingKey = editionPrefix + paper.id;
            const isRead = reading.isRead(readingKey);
            const isPending = reading.isPending(readingKey);
            const paperGroups = recognition.filter(group => group.ids.has(paper.id));
            const statusGroup = paperGroups.find(group => group.label.toLowerCase() === paper.status?.toLowerCase());
            const linkedProgram = paperGroups.find(group => group.label === paper.program_type && group.evidence?.[paper.id]);
            const groupMenu = event => openReadingGroupMenu(event, reading,
              { key: readingKey, title: paper.title, label: metadata.label || venue.toUpperCase() }, () => {
                if (hideRead) setReadKeys(reading.readKeys({ includeAliases: true }));
                setReadingVersion(version => version + 1);
              });
            return <li key={paper.id} className="iclr-paper-item" onContextMenu={groupMenu}>
              <div className="iclr-paper-card">
                <div className="iclr-paper-heading">
                  <h3><button className="iclr-paper-title" type="button" aria-expanded={isOpen} aria-controls={isOpen ? `details-${paper.id}` : undefined}
                    onClick={() => setExpanded(isOpen ? null : paper.id)}><span className="iclr-expand-arrow" aria-hidden="true">{isOpen ? "▾" : "▸"}</span><AbstractText text={paper.title} as="span" className="iclr-title-text" /></button></h3>
                  <CopyTitle title={paper.title} />
                </div>
                <div className="iclr-paper-meta">
                  {search.matches?.[paper.id] && <span className="iclr-direction">匹配子方向 · {search.matches[paper.id]}</span>}
                  {paper.program_type && !linkedProgram && <span className="iclr-muted">{paper.program_type}</span>}
                  <PaperStatus status={paper.status} href={statusGroup?.evidence?.[paper.id]} />
                  {paperGroups.filter(group => group !== statusGroup && (group.label !== paper.program_type || group === linkedProgram))
                    .map(group => group.evidence?.[paper.id]
                      ? <a className="iclr-status" key={group.label} data-presentation href={group.evidence[paper.id]} target="_blank" rel="noopener noreferrer">{group.label} ↗</a>
                      : <span className="iclr-status" key={group.label} data-presentation>{group.label}</span>)}
                  {paper.rating_count ? <>
                    <div className="iclr-paper-average">
                      <span className="iclr-muted">均分</span>
                      <strong className="iclr-average" data-exact-mean={exact ? paper.bin : undefined} title={exact && paper.bin !== null ? `精确均分 ${meanLabel(paper.bin)}` : undefined}>{score(paper.rating_mean)}</strong>
                      {rowScale && <span className="iclr-muted" title={rowScale.label}>/ {rowScale.max}</span>}
                    </div>
                    <Scores paper={paper} positiveThreshold={iclr && metadata.year === 2027 ? 3 : iclr && metadata.year === 2026 ? 6 : null} />
                    <span className="iclr-rating-count">{paper.rating_count} 位评分</span>
                  </> : <span className="iclr-muted">未收录评分</span>}
                  <button className="iclr-button iclr-read-button" type="button" aria-pressed={reading.isFavorite(readingKey)}
                    aria-label={`收藏 · ${paper.title}`} onClick={() => {
                      reading.toggleFavorite(readingKey, paper.title);
                      setReadingVersion(version => version + 1);
                    }}>{reading.isFavorite(readingKey) ? "★ 已收藏" : "☆ 收藏"}</button>
                  <button className="iclr-button iclr-read-button" type="button" aria-pressed={isPending}
                    aria-label={`待阅读 · ${paper.title}`} title={isPending ? "移出待阅读" : "加入待阅读"}
                    onClick={() => {
                      if (reading.isPending(readingKey)) reading.removePending(readingKey);
                      else reading.addPending(readingKey, paper.title, metadata.label || venue.toUpperCase());
                      setReadingVersion(version => version + 1);
                    }}>{isPending ? "✓ 待阅读" : "待阅读"}</button>
                  <button className="iclr-button" type="button" onClick={groupMenu}>分组</button>
                  <button className="iclr-button iclr-read-button" type="button" aria-pressed={isRead}
                    aria-label={`已阅读 · ${paper.title}`} title={isRead ? "标为未读" : "标为已读"}
                    onClick={event => toggleRead(readingKey, event.currentTarget, paper.title)}>
                    {isRead ? "✓ 已阅读" : "标为已读"}
                  </button>
                </div>
                {!isOpen && paper.preprint_preview && abstracts[paper.id] && <small className="iclr-muted">作者稿摘要</small>}
                {!isOpen && (paper.external_abstract
                  ? <ExternalAbstractLink link={paper.external_abstract} />
                  : abstracts[paper.id] !== undefined && <PaperAbstract text={abstracts[paper.id]} className="iclr-abstract-inline" fallback={missingAbstractNotice(metadata, paper)} />)}
                {keywords[paper.id] !== undefined && <Keywords text={keywords[paper.id]} onSelect={linkedPaperId ? undefined : selectKeyword} />}
                {!isOpen && <KeywordStatus value={paper.keyword_status} />}
              </div>
              {isOpen && <div id={`details-${paper.id}`}><PaperDetails paper={paper} metadata={metadata}
                onProgramTopic={linkedPaperId ? undefined : value => recordFilters({ programInput: value, selection: "all", selectionScale: null, listInput: "" })} /></div>}
            </li>;
          })}
        </ul>
        {!matching.length && !searching && !listSearch.loading && !searchError && !listSearch.error && <div className="iclr-empty" role="status">{linkedPaperId ? "当前快照中找不到这篇论文。" : hideRead ? "当前筛选没有未读论文。可取消勾选「隐藏已读」或调整筛选条件。" : listSearch.active ? "当前筛选范围内没有匹配的论文，可清除结果内搜索或调整筛选条件。" : "没有符合当前筛选条件的论文。可切换均分或重置筛选。"}</div>}
        {!linkedPaperId && <nav className="iclr-pagination" aria-label="论文分页">
          <span className="iclr-muted">{matching.length ? `${number(pagination.page * 25 + 1)}–${number(pagination.page * 25 + pagination.rows.length)} / ${number(matching.length)} 篇` : "0 篇"} · 每页 25 篇</span>
          <div><button className="iclr-button" type="button" disabled={pagination.page === 0} onClick={() => changePage(pagination.page - 1)}>上一页</button>
            <span aria-live="polite">{pagination.page + 1} / {pagination.pages}</span>
            <button className="iclr-button" type="button" disabled={pagination.page + 1 >= pagination.pages} onClick={() => changePage(pagination.page + 1)}>下一页</button></div>
        </nav>}
      </DataComponent>}
    </Section>
    </>}
    {showing("stats") && <p className="iclr-footnote">{!iclr || metadata.year === 2025 ? "只展示当前公开来源已收录的记录；未提供的摘要、关键词和审稿信息保持缺失，录用状态以原始来源为准。" : metadata.year === 2027
      ? <>ICLR 2027 的公开讨论于 11 月 18 日结束。官方计划于 12 月 16 日公布录取决定。Active 表示快照中的在审投稿，均分按已有评分计算。 <a href="https://iclr.cc/Conferences/2027/Dates" target="_blank" rel="noopener noreferrer">官方日程 ↗</a></>
      : "ICLR 2026 评分包含真实 0 分，评审曾回退到 rebuttal 前状态；这些分数不代表逐轮讨论历史。"} PDF 链接尚未批量验证可访问性。</p>}
  </article>;
}
