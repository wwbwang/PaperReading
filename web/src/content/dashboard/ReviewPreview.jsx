import React, { useId, useRef, useState } from "react";
import { loadReviewText } from "./paper-loader.mjs";
import { AbstractText } from "./AbstractText.jsx";
import { matchReviewNotes, reviewRatingDiffers } from "./review-matching.mjs";

function ReviewNotes({ notes, snapshotRating }) {
  return notes.map(note => <div key={note.id} className="iclr-review-note" data-note-id={note.id}>
    {reviewRatingDiffers(note.rating, snapshotRating)
      && <p className="iclr-muted">公开审稿原文评分 {note.rating} · 快照评分 {snapshotRating}</p>}
    {note.sections.map(section => <section key={section.field}><h4>{section.label}</h4><AbstractText text={section.text} className="iclr-review-rich-text" fallback="" reflow={false} /></section>)}
    <a href={note.url} target="_blank" rel="noopener noreferrer">查看评价原始页面 ↗</a>
    {note.archive_url && <> · <a href={note.archive_url} target="_blank" rel="noopener noreferrer">公开归档 ↗</a>
      {note.archive_retrieved_at && ` · ${note.archive_retrieved_at.slice(0, 10)}`}</>}
    {note.license === "CC-BY-4.0" && <> · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">CC BY 4.0</a></>}
  </div>);
}

function ReviewList({ notes }) {
  return notes.map((note, i) => <details key={note.id}>
    <summary>公开审稿意见 {i + 1}{note.rating != null && note.rating !== "" ? ` · 原文评分 ${note.rating}` : ""}</summary>
    <ReviewNotes notes={[note]} /></details>);
}

export function ReviewTable({ paper, reviews, fields, metadata }) {
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef(null);
  const unmatchedHeading = useRef(null);
  const notes = (result?.reviews ?? []).filter(note => note.sections.length);
  const columns = fields?.length ? fields : ["rating"];
  const { byScore, unmatched } = matchReviewNotes(reviews, notes);
  const attempted = result || error || busy;
  const needsVerification = ["verification_required", "login_required"].includes(result?.browser_status);
  const sourceUrl = needsVerification ? paper.paper_url : result?.source_url || paper.paper_url;
  const showUnmatched = unmatched.length ? () => {
    unmatchedHeading.current?.focus({ preventScroll: true });
    unmatchedHeading.current?.scrollIntoView({ block: "nearest" });
  } : undefined;

  async function load(refresh = false) {
    if (request.current || (result && !refresh)) return;
    setBusy(true); setError("");
    try {
      request.current = loadReviewText(metadata, paper.id, refresh);
      const updated = await request.current;
      if (updated.status === "available" || updated.status === "empty") setResult(updated);
      else {
        setError(updated.message || "暂时无法获取公开审稿。");
        setResult(previous => previous?.reviews.length ? previous : updated);
      }
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); request.current = null; }
  }

  return <>
    {(!reviews.length || attempted) && <button type="button" className="iclr-button" disabled={busy}
      onClick={() => load(Boolean(result || error))}>{attempted ? "重新获取公开审稿" : "查看公开审稿"}</button>}
    {busy && <p className="iclr-muted" role="status">正在获取公开审稿评价…</p>}
    {error && <p role="alert">{error}</p>}
    {result?.stale && <p className="iclr-muted" role="status">{result.message}</p>}
    {result?.status === "empty" && <p className="iclr-muted">{result.message || "上次查询未见公开审稿正文。"}</p>}
    {result?.status === "available" && notes.length > 0 && !paper.rating_count && <p className="iclr-muted">
      {notes.some(note => note.rating != null && note.rating !== "")
        ? "原文评分见下方审稿意见。"
        : "公开审稿含有评价正文，原文未提供总体推荐分。"}
    </p>}
    {result?.retrieved_at && <p className="iclr-review-text-source">{result.archive_url
      ? <><a href={result.archive_url} target="_blank" rel="noopener noreferrer">公开审稿归档 ↗</a> · 归档版本 {result.retrieved_at.slice(0, 10)}</>
      : <>OpenReview 公开评价 · {new Date(result.retrieved_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}（北京时间）</>}</p>}
    {result?.archive_title && <p className="iclr-muted">同一投稿的归档题名为 {result.archive_title}。</p>}
    {reviews.length > 0 &&
      <div className="iclr-review-scroll"><table className="iclr-review-table">
        <caption className="iclr-sr-only">{paper.title} 的评分和公开评价，点击首列评分展开评价</caption>
        <thead><tr>{columns.map(field => <th key={field} scope="col">{field === "rating" ? "总评分" : field[0].toUpperCase() + field.slice(1)}</th>)}</tr></thead>
        <tbody>{reviews.map((review, i) =>
          <ReviewPreview key={`${i}-${review.reviewer}`} review={review} notes={byScore[i]} index={i} fields={columns}
            result={result} load={load} showUnmatched={showUnmatched} />)}</tbody>
      </table></div>}
    {unmatched.length > 0 && <div className="iclr-review-body">
      {reviews.length > 0 && <h4 ref={unmatchedHeading} tabIndex={-1}>
        {unmatched.length === notes.length ? "公开审稿意见" : "其他公开审稿意见"}
      </h4>}
      <ReviewList notes={unmatched} />
    </div>}
    {sourceUrl && (error || result?.status === "empty" || needsVerification) && <p><a href={sourceUrl}
      target="_blank" rel="noopener noreferrer">{needsVerification ? "在 OpenReview 打开论文与公开审稿 ↗" : "查看论文来源 ↗"}</a></p>}
  </>;
}

function ReviewPreview({ review, notes, index, fields, result, load, showUnmatched }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const [firstField, ...otherFields] = fields;
  const label = `第 ${index + 1} 条审稿意见`;
  return <>
    <tr className="iclr-review-score-row">
      <th scope="row"><button type="button" className="iclr-review-toggle" aria-expanded={open}
        aria-controls={open ? panelId : undefined} aria-label={`${open ? "收起" : "展开"}${label}，评分 ${review[firstField] ?? "缺失"}`}
        title={open ? "收起审稿意见" : "展开审稿意见"} onClick={() => { if (!open) load(); setOpen(!open); }}>
        <span aria-hidden="true">{open ? "▾" : "▸"}</span><span>{review[firstField] ?? "—"}</span>
      </button></th>
      {otherFields.map(field => <td key={field}>{review[field] ?? "—"}</td>)}
    </tr>
    {open && <tr className="iclr-review-detail-row"><td colSpan={fields.length}>
      <div id={panelId} className="iclr-review-body" role="region" aria-label={label}>
        {result?.status === "available" && !notes.length && <>
          <p className="iclr-muted">这条评分快照尚未关联到审稿正文。</p>
          {showUnmatched && <button type="button" className="iclr-button" onClick={showUnmatched}>查看本篇公开审稿意见</button>}
        </>}
        <ReviewNotes notes={notes} snapshotRating={review.rating} />
      </div>
    </td></tr>}
  </>;
}
