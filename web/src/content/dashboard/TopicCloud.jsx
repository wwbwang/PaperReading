import React, { useEffect, useMemo, useRef, useState } from "react";
import { loadWordCloud } from "./paper-loader.mjs";
import { layoutWordCloud } from "./wordcloud-layout.mjs";

const RANKING_PAGE_SIZE = 20;
const number = value => value.toLocaleString("zh-CN");

function TopicRanking({ metadata, scope, exclude, result, selected, onSelect }) {
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const pages = Math.ceil(result.topic_count / RANKING_PAGE_SIZE);
  const end = Math.min(offset + RANKING_PAGE_SIZE, result.topic_count);
  const local = end <= result.words.length;
  const remote = page?.offset === offset ? page : null;
  const words = local ? result.words.slice(offset, end) : remote?.words;
  const failure = !local && remote?.error;
  useEffect(() => {
    if (local) return;
    const controller = new AbortController();
    loadWordCloud(metadata, scope === null ? null : scope.split(","), controller.signal,
      { offset, limit: RANKING_PAGE_SIZE, exclude, paperCount: result.paper_count })
      .then(value => { if (!controller.signal.aborted) setPage({ offset, words: value.words }); })
      .catch(error => { if (!controller.signal.aborted) setPage({ offset, error: error.message }); });
    return () => controller.abort();
  }, [metadata, scope, exclude, offset, local, attempt, result.paper_count]);
  return <section className="iclr-topic-rank-panel" aria-label="主题占比排名">
    <h3>按占比排名</h3>
    <nav className="iclr-pagination iclr-topic-pages" aria-label="主题排名分页">
      <span className="iclr-muted">{number(offset + 1)}–{number(end)} / {number(result.topic_count)} 个主题</span>
      <div>
        <button className="iclr-button" type="button" disabled={offset === 0} onClick={() => setOffset(offset - RANKING_PAGE_SIZE)}>上一页</button>
        <span aria-live="polite">{number(offset / RANKING_PAGE_SIZE + 1)} / {number(pages)}</span>
        <button className="iclr-button" type="button" disabled={end >= result.topic_count} onClick={() => setOffset(offset + RANKING_PAGE_SIZE)}>下一页</button>
      </div>
    </nav>
    {failure && <p role="alert">{failure} <button className="iclr-button" type="button" onClick={() => { setPage(null); setAttempt(value => value + 1); }}>重试</button></p>}
    {!words && !failure && <p className="iclr-muted" role="status">正在加载排名…</p>}
    {words && <div className="iclr-topic-ranking-frame">
      <div key={offset} className="iclr-topic-ranking-scroll">
        <table className="iclr-topic-ranking" aria-label="主题按论文占比从高到低排名">
          <thead><tr><th scope="col">排名</th><th scope="col">主题</th><th scope="col">论文数</th><th scope="col" aria-sort="descending">占比 ↓</th></tr></thead>
          <tbody>{words.map((word, index) => {
            const active = selected.some(topic => topic.key === word.key);
            return <tr key={word.key}>
              <td>{number(offset + index + 1)}</td>
              <td><button className="iclr-rank-word" type="button" aria-pressed={active}
                disabled={!active && selected.length >= 12} onClick={event => onSelect({ key: word.key, label: word.label }, event)}>{word.label}</button></td>
              <td>{number(word.count)}</td>
              <td>{word.percentage.toFixed(2)}%</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
    </div>}
  </section>;
}

function TopicLookup({ metadata, scope, exclude, selected, onSelect }) {
  const [query, setQuery] = useState("");
  const [options, setOptions] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setOptions(null);
    setFailed(false);
    if (!query.trim()) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const response = await fetch("/api/wordcloud", {
          method: "POST", headers: { "Content-Type": "application/json" },
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
          body: JSON.stringify({ conference: metadata.venue || "iclr", year: metadata.year, revision: metadata.revision,
            ids: scope === null ? null : scope ? scope.split(",") : [], exclude, suggest: query.trim() }),
        });
        if (!response.ok) throw new Error();
        const result = await response.json();
        if (!controller.signal.aborted) setOptions(result.suggestions);
      } catch { if (!controller.signal.aborted) setFailed(true); }
    }, 180);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [metadata, scope, exclude, query]);
  function choose(word, event) {
    if (!word || selected.some(topic => topic.key === word.key)) return;
    onSelect({ key: word.key, label: word.label }, event);
    setQuery("");
  }
  return <div className="iclr-topic-filters">
    <form className="iclr-topic-add" onSubmit={event => { event.preventDefault(); choose(options?.[0], event); }}>
      <input type="search" aria-label="搜索候选主题" placeholder="搜索候选主题，如视频超分" value={query} maxLength={200}
        onChange={event => { setOptions(null); setQuery(event.target.value); }} disabled={selected.length >= 12} />
    </form>
    {options?.map(word => <button key={word.key} className="iclr-button" type="button"
      disabled={selected.some(topic => topic.key === word.key) || selected.length >= 12}
      onClick={event => choose(word, event)}>{word.label} · {word.count}</button>)}
    {query.trim() && (failed || !options?.length) && <span role="status">
      {failed ? "候选主题加载失败，请重新输入" : options ? "当前范围无匹配主题" : "查找中…"}</span>}
  </div>;
}

export function TopicCloud({ DataComponent, metadata, rows, domain, selected, onSelect, scopeFilters, busy, error, retryScope }) {
  const paperCount = rows.length;
  const exclude = paperCount > domain.length / 2 && paperCount < domain.length;
  const scope = useMemo(() => {
    if (paperCount === domain.length) return null;
    if (!exclude) return rows.map(row => row.id).sort().join(",");
    const included = new Set(rows.map(row => row.id));
    return domain.filter(row => !included.has(row.id)).map(row => row.id).sort().join(",");
  }, [rows, paperCount, domain, exclude]);
  const key = `${metadata.year}:${metadata.revision}:${exclude ? "-" : "+"}${scope ?? "*"}`;
  const [response, setResponse] = useState(null);
  const [failure, setFailure] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const plot = useRef(null);
  const [{ width, height }, setPlotSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    if (busy || error) return;
    const controller = new AbortController();
    setFailure(null);
    const ids = scope === null ? null : scope ? scope.split(",") : [];
    loadWordCloud(metadata, ids, controller.signal, { paperCount, exclude })
      .then(value => { if (!controller.signal.aborted) setResponse({ key, value }); })
      .catch(value => { if (!controller.signal.aborted) setFailure({ key, message: value.message }); });
    return () => controller.abort();
  }, [metadata, key, scope, exclude, paperCount, busy, error, attempt]);
  const result = response?.key === key && !busy && !error ? response.value : null;
  const message = error || (failure?.key === key ? failure.message : null);
  useEffect(() => {
    if (!plot.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const width = Math.floor(entry.contentRect.width);
      const height = Math.floor(entry.contentRect.height);
      setPlotSize(size => size.width === width && size.height === height ? size : { width, height });
    });
    observer.observe(plot.current);
    return () => observer.disconnect();
  }, [result]);
  const words = useMemo(() => {
    if (!result || !width || !height) return [];
    const context = document.createElement("canvas").getContext("2d");
    return layoutWordCloud(result.words, width, height, (label, size) => {
      context.font = `600 ${size}px system-ui, sans-serif`;
      return context.measureText(label).width;
    });
  }, [result, width, height]);
  const loading = busy || (!result && !message);
  const extracted = result?.extracted_papers || 0;
  const count = result?.topic_count > 0 && width > 0
    ? <span className="iclr-topic-count" data-reviewed-rows>
      {number(words.length)} / {number(result.topic_count)} 个主题 · 占比按 {number(result.paper_count)} 篇计算
      {extracted > 0 && ` · ${number(result.keyword_papers)} 篇使用作者关键词，${number(extracted)} 篇从标题和摘要提取主题`}
    </span>
    : undefined;
  return <DataComponent id="topic-cloud" queryId="papers" kind="custom" variant="card" className="iclr-topic-card" title="主题词云" showHeading={false}
    headerControls={count}
    loading={loading} loadingError={message || undefined} onRetry={() => error ? retryScope() : setAttempt(value => value + 1)}
    displayRows={result?.words || []} sourceRows={rows} scopeFilters={scopeFilters}>
    <TopicLookup metadata={metadata} scope={scope} exclude={exclude} selected={selected} onSelect={onSelect} />
    <div className="iclr-topic-cloud" data-reviewed-rows="papers">
      {result?.words.length > 0 ?
        <div className="iclr-topic-grid">
          <div ref={plot} className="iclr-wordcloud-plot">
            <svg width="100%" height="100%" viewBox={`0 0 ${Math.max(width, 1)} ${Math.max(height, 1)}`} role="group" aria-label="当前筛选论文的主题词云">
              {words.map(word => {
                const active = selected.some(topic => topic.key === word.key);
                const disabled = !active && selected.length >= 12;
                return <g key={word.key} role="button" tabIndex={disabled ? -1 : 0} aria-disabled={disabled || undefined}
                  aria-pressed={active} aria-label={`${word.fullLabel}，${word.count} 篇论文`}
                  data-topic={word.key} data-count={word.count} transform={`translate(${word.x},${word.y})`}
                  onClick={event => { if (!disabled) onSelect({ key: word.key, label: word.fullLabel }, event); }}
                  onKeyDown={event => { if (!disabled && ["Enter", " "].includes(event.key)) { event.preventDefault(); onSelect({ key: word.key, label: word.fullLabel }, event); } }}>
                  <title>{word.fullLabel} · {word.count.toLocaleString("zh-CN")} 篇 · {word.percentage.toFixed(2)}%{active ? " · 点击移除主题筛选" : " · 点击叠加主题筛选"}</title>
                  <rect x={-word.box.width / 2} y={-word.box.height / 2} width={word.box.width} height={word.box.height} rx="5" />
                  <text textAnchor="middle" dominantBaseline="central" style={{ fontSize: word.fontSize, fill: `color-mix(in srgb, var(--chart-${word.color}) 85%, var(--text))` }}>{word.label}</text>
                </g>;
              })}
            </svg>
          </div>
          <TopicRanking key={key} metadata={metadata} scope={scope} exclude={exclude} result={result} selected={selected} onSelect={onSelect} />
        </div>
        : result && <p className="iclr-empty" role="status">{result.paper_count ? "当前结果没有可统计的主题。" : "当前筛选没有论文，可移除主题或调整其他筛选条件。"}</p>}
    </div>
  </DataComponent>;
}
