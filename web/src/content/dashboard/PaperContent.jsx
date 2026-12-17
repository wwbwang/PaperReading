import React, { useState } from "react";
import { PaperLink } from "../shared/PaperLink.jsx";
import { copyText } from "../shared/copy-text.mjs";
import { PaperAbstract } from "./AbstractText.jsx";
import { STATUS_LABELS } from "./paper-data.mjs";
import { reviewForumUrl } from "./paper-loader.mjs";
import { ReviewTable } from "./ReviewPreview.jsx";

function readList(json) {
  try {
    const values = JSON.parse(json);
    return Array.isArray(values) ? values : [];
  } catch {
    return [];
  }
}

function isICIPAcceptanceRecord(metadata, paper) {
  return metadata.venue === "icip" && metadata.year === 2026
    && (paper.id.startsWith("icip-2026-accept-")
      || (paper.status === "Work-in-Progress" && paper.id.startsWith("icip-2026-roster-")));
}

export function missingAbstractNotice(metadata, paper) {
  if (metadata.publisherAbstractNotices?.[paper.id]) return "出版社公开页面未列出摘要。";
  if (paper.status === "Publication Removed") return "出版方已撤下此文。";
  if (paper.status === "Retracted") return "出版方已撤回此文。";
  if (paper.status === "Correction Notice" || paper.status === "Removal Notice") return "通知内容见出版方原始页面。";
  if (isICIPAcceptanceRecord(metadata, paper)) return "官方录取名单提供题名和作者，尚未取得公开摘要。";
  if (paper.status?.endsWith(" (program only)")) {
    return "这项工作收录自官方日程，尚未取得公开摘要。";
  }
}

export function ExternalAbstractLink({ link }) {
  return <a className="iclr-abstract-source" href={link.url} target="_blank" rel="noopener noreferrer">在{link.source}阅读摘要 ↗</a>;
}

export function PaperStatus({ status, href }) {
  if (!status) return null;
  const label = STATUS_LABELS[status] || status;
  return href
    ? <a className="iclr-status" data-status={status} data-presentation href={href} target="_blank" rel="noopener noreferrer">{label} ↗</a>
    : <span className="iclr-status" data-status={status}>{label}</span>;
}

export function CopyTitle({ title }) {
  const [label, setLabel] = useState("复制题目");
  return <button className="iclr-button iclr-copy-title" type="button" aria-label={`${label} · ${title}`} aria-live="polite"
    onClick={() => copyText(title).then(() => setLabel("已复制"), () => setLabel("复制失败，重试"))}>{label}</button>;
}

export function Keywords({ text = "", onSelect }) {
  const values = (typeof text === "string" ? text : "").split(";").map(value => value.trim()).filter(Boolean);
  if (!values.length) return null;
  return <div className="iclr-keywords" aria-label="论文关键词">{values.map((value, index) => onSelect
    ? <button key={index} type="button" className="iclr-keyword" onClick={() => onSelect(value)} title={`按关键词筛选：${value}`}>{value}</button>
    : <span key={index} className="iclr-keyword">{value}</span>)}</div>;
}

export function Scores({ paper, positiveThreshold }) {
  const values = readList(paper.ratings_json).map(value => Number.isFinite(value) ? value : null);
  return <div className="iclr-scores" aria-label={`审稿人评分：${values.map(v => v ?? "缺失").join("、") || "未收录"}`}>
    {values.map((value, index) => <span key={index}
      className={`iclr-score-chip ${value === null ? "is-missing" : positiveThreshold != null && value >= positiveThreshold ? "is-positive" : ""}`}>{value ?? "—"}</span>)}
  </div>;
}

function CrossrefDetails({ record, paperId }) {
  const [entries, setEntries] = useState(null);
  const [state, setState] = useState("");
  async function loadReferences() {
    if (state === "loading" || entries) return;
    setState("loading");
    try {
      const response = await fetch(record.reference_url);
      if (!response.ok) throw new Error("References unavailable");
      const rows = (await response.json())[paperId];
      if (!Array.isArray(rows) || rows.length !== record.reference_count) throw new Error("References missing");
      setEntries(rows);
      setState("");
    } catch {
      setState("error");
    }
  }
  const doiLink = doi => `https://doi.org/${encodeURI(doi)}`;
  return <>
    {Number.isInteger(record.citation_count) && <p className="iclr-paper-authors">
      <strong>Crossref 引用</strong> <span>{record.citation_count.toLocaleString()} · {record.observed_at}
        {record.date_basis === "indexed" ? " 索引记录" : " 快照"}</span>
      {" · "}<a href={record.source_url} target="_blank" rel="noopener noreferrer">出版 DOI ↗</a>
    </p>}
    {record.authors?.length > 0 && <details className="iclr-paper-authors">
      <summary>Crossref 作者单位与 ORCID</summary>
      <ul>{record.authors.map(author => <li key={author.name}>{author.name}
        {author.affiliations?.length > 0 && <> · {author.affiliations.join("；")}</>}
        {author.orcid && <> · <a href={`https://orcid.org/${author.orcid}`} target="_blank" rel="noopener noreferrer">ORCID {author.orcid} ↗</a></>}
      </li>)}</ul>
    </details>}
    {record.funders?.length > 0 && <details className="iclr-paper-authors">
      <summary>基金信息 · Crossref</summary>
      <ul>{record.funders.map((item, i) => <li key={i}>
        {item.doi ? <a href={doiLink(item.doi)} target="_blank" rel="noopener noreferrer">{item.name} ↗</a> : item.name}
        {item.awards?.length > 0 && <> · {item.awards.join("、")}</>}
      </li>)}</ul>
    </details>}
    {/^\/data\/[a-z0-9-]+\/20\d{2}\/[a-f0-9]{64}\/references-[a-f0-9]{2}\.json$/.test(record.reference_url || "") &&
      <details className="iclr-paper-authors"
      onToggle={event => { if (event.currentTarget.open) loadReferences(); }}>
      <summary>参考文献 · Crossref 已登记 {record.reference_count} 条</summary>
      <p className="iclr-muted">仅显示 Crossref 登记的条目，可能不是完整书目。</p>
      {state === "loading" && <p role="status">正在加载参考文献…</p>}
      {state === "error" && <button type="button" onClick={loadReferences}>重新获取参考文献</button>}
      {entries && <ol>{entries.map((item, i) => <li key={i}>
        {item.text || [item.title, item.author, item.venue, item.year].filter(Boolean).join(" · ")}
        {item.library_url ? <> · <a href={item.library_url}>站内详情</a></> : item.doi &&
          <> · <a href={doiLink(item.doi)} target="_blank" rel="noopener noreferrer">出版 DOI ↗</a></>}
      </li>)}</ol>}
    </details>}
  </>;
}

export function KeywordStatus({ value }) {
  if (!value) return null;
  return <small className="iclr-muted">作者关键词 · {value === "verified_absent" ? "已核验，来源未公开" : "尚未核验"}</small>;
}

export function DetailBody({ paper, metadata, detail, onProgramTopic }) {
  const reviews = readList(detail.reviews_json).filter(value => value && typeof value === "object" && !Array.isArray(value));
  const { reviewFields, reviewPolicy: editionPolicy } = metadata;
  const reviewPolicy = editionPolicy?.tracks?.[detail.program_type] ?? editionPolicy;
  const abstractNoticeUrl = !detail.abstract && !detail.preprint_abstract && !detail.external_abstract
    && metadata.publisherAbstractNotices?.[paper.id];
  const relatedSource = detail.related_source ?? detail.related_workshop;
  const publisher = detail.publisher_details;
  const journalPresentation = paper.status === "Journal Presentation";
  const forumUrl = journalPresentation ? "" : reviewForumUrl(metadata, detail, paper.id);
  const canShowReviews = reviews.length > 0 || (reviewPolicy?.code !== "not_released" && forumUrl);
  const sourceLabel = detail.paper_url?.includes("openreview.net") ? "OpenReview" : paper.status === "Mirror only" ? "镜像记录"
    : isICIPAcceptanceRecord(metadata, paper) ? "官方录取名单"
    : paper.status?.endsWith(" (program only)") ? "官方日程" : "论文原始页面";
  return <div className="iclr-details" data-reviewed-rows="papers">
    <div className="iclr-detail-links">
      {detail.paper_url && <a href={detail.paper_url} target="_blank" rel="noopener noreferrer">{sourceLabel} ↗</a>}
      {detail.pdf_url && <a href={detail.pdf_url} target="_blank" rel="noopener noreferrer">论文 PDF ↗</a>}
      {!detail.pdf_url && publisher?.open_fulltext_url &&
        <a href={publisher.open_fulltext_url} target="_blank" rel="noopener noreferrer">IEEE 开放全文入口 ↗</a>}
      {detail.doi_url && <a href={detail.doi_url} target="_blank" rel="noopener noreferrer">出版 DOI ↗</a>}
      {detail.program_url && <a href={detail.program_url} target="_blank" rel="noopener noreferrer">官方日程 ↗</a>}
      {detail.conference_page_url && <a href={detail.conference_page_url} target="_blank" rel="noopener noreferrer">会议论文页 ↗</a>}
      {detail.challenge_report_url && <a href={detail.challenge_report_url} target="_blank" rel="noopener noreferrer">官方挑战报告 ↗</a>}
      {detail.arxiv_url && <a href={detail.arxiv_url} target="_blank" rel="noopener noreferrer">arXiv ↗</a>}
      {relatedSource && relatedSource.url !== detail.external_abstract?.url && relatedSource.url !== detail.preprint_url
        && <a href={relatedSource.url} target="_blank" rel="noopener noreferrer">{relatedSource.label} ↗</a>}
      {detail.presentation_media && detail.presentation_media.url !== relatedSource?.url
        && <a href={detail.presentation_media.url} target="_blank" rel="noopener noreferrer">{detail.presentation_media.label} ↗</a>}
      <span className="iclr-muted">{paper.id}</span>
    </div>
    {detail.program_type && <p className="iclr-paper-authors"><strong>收录类别</strong> <span>{detail.program_type}</span></p>}
    {detail.program_topics?.length > 0 && <p className="iclr-paper-authors">
      <strong>官方日程主题</strong> {detail.program_topics.map((topic, i) => <React.Fragment key={topic}>
        {i > 0 && " · "}
        {onProgramTopic ? <button type="button" className="iclr-button iclr-program-topic" onClick={() => onProgramTopic(topic)}>{topic}</button>
          : metadata.venue && metadata.year
            ? <PaperLink href={`/${metadata.venue}/${metadata.year}/?programTopic=${encodeURIComponent(topic)}`}>{topic}</PaperLink>
            : <span>{topic}</span>}
      </React.Fragment>)}
      {detail.program_topics_source && <> · <a href={detail.program_topics_source} target="_blank" rel="noopener noreferrer">来源 ↗</a></>}
    </p>}
    <p className="iclr-paper-authors"><strong>作者</strong> <span>{detail.authors?.length ? detail.authors.join("；") : "来源未提供作者信息。"}</span></p>
    {(publisher?.publication_date || publisher?.volume) && <p className="iclr-paper-authors">
      <strong>正式出版</strong> <span>{[publisher.publisher_label, publisher.publication_date,
        publisher.volume && `LNCS 第 ${publisher.volume} 卷`].filter(Boolean).join(" · ")}</span>
      {" · "}<a href={publisher.source_url} target="_blank" rel="noopener noreferrer">来源 ↗</a>
    </p>}
    {publisher?.authors?.length > 0 && <details className="iclr-paper-authors">
      <summary>作者单位与 ORCID</summary>
      <ul>{publisher.authors.map(author => <li key={author.name}>
        <strong>{author.name}</strong>
        {author.affiliations?.length > 0 && <> · {author.affiliations.join("；")}</>}
        {author.orcid && <> · <a href={`https://orcid.org/${author.orcid}`} target="_blank" rel="noopener noreferrer">ORCID {author.orcid} ↗</a></>}
      </li>)}</ul>
    </details>}
    {Number.isInteger(publisher?.citation_count) && <p className="iclr-paper-authors">
      <strong>IEEE Xplore 论文引用</strong> <span>{publisher.citation_count.toLocaleString()} · {publisher.observed_at} 快照</span>
      {" · "}<a className="iclr-abstract-source" href={publisher.source_url} target="_blank" rel="noopener noreferrer">来源 ↗</a>
    </p>}
    {detail.crossref_details && <CrossrefDetails key={paper.id} record={detail.crossref_details} paperId={paper.id} />}
    {detail.keywords_url && <p className="iclr-paper-authors">
      <a className="iclr-abstract-source" href={detail.keywords_url} target="_blank" rel="noopener noreferrer">关键词来源 ↗</a>
    </p>}
    <h3>{paper.preprint_preview || (detail.preprint_abstract && !detail.abstract) ? "作者稿摘要" : "摘要"}</h3>
    {!detail.abstract && !detail.preprint_abstract && detail.external_abstract
      ? <ExternalAbstractLink link={detail.external_abstract} />
      : <PaperAbstract text={detail.abstract || detail.preprint_abstract} fallback={missingAbstractNotice(metadata, paper)} />}
    {!detail.abstract && detail.preprint_url && <a className="iclr-abstract-source" href={detail.preprint_url} target="_blank" rel="noopener noreferrer">{detail.preprint_source} ↗</a>}
    {abstractNoticeUrl && <a className="iclr-abstract-source" href={abstractNoticeUrl} target="_blank" rel="noopener noreferrer">出版页面 ↗</a>}
    {detail.abstract_url && detail.abstract_url !== detail.paper_url
      ? <a className="iclr-abstract-source" href={detail.abstract_url} target="_blank" rel="noopener noreferrer">{detail.abstract_source || "摘要来源"} ↗</a>
      : detail.abstract_source && <span className="iclr-muted">摘要来源 · {detail.abstract_source}</span>}
    <h3>审稿评分与意见</h3>
    {detail.rating_archive && <p className="iclr-muted">评分取自公开审稿中的总体推荐分。 <a href={detail.rating_archive} target="_blank" rel="noopener noreferrer">查看评分来源 ↗</a></p>}
    {journalPresentation ? <p className="iclr-muted">这篇论文以期刊成果在会议展示。审稿信息以原发表期刊为准。</p> : reviewPolicy?.label && <p className="iclr-muted">{reviewPolicy.label}
      {reviewPolicy.url && <> · <a href={reviewPolicy.url} target="_blank" rel="noopener noreferrer">来源 ↗</a></>}
    </p>}
    {canShowReviews && forumUrl && forumUrl !== detail.paper_url && <p>
      <a href={forumUrl} target="_blank" rel="noopener noreferrer">在 OpenReview 查看审稿 ↗</a>
    </p>}
    {canShowReviews ? <ReviewTable key={paper.id} paper={{ ...paper, paper_url: forumUrl || detail.paper_url }}
      reviews={reviews} fields={reviewFields} metadata={metadata} />
      : !journalPresentation && !reviewPolicy?.label && <p className="iclr-muted">本地尚未收录公开评分或审稿意见。</p>}
  </div>;
}
