import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { AbstractText } from "../src/content/dashboard/AbstractText.jsx";
import { CopyTitle, DetailBody, Keywords, Scores } from "../src/content/dashboard/PaperContent.jsx";
import { STATUS_LABELS } from "../src/content/dashboard/paper-data.mjs";
import { browserStorage, paperReadingState } from "../src/content/shared/paper-reading-state.mjs";
import { openReadingGroupMenu } from "../src/content/shared/reading-group-menu.mjs";
import { portalPaperAliases } from "./reading-state.mjs";
import "../src/content/dashboard/iclr.css";
import "./paper-reader.css";

function PaperReader({ metadata, paper, detail, keywords, labels, labelSources, reading }) {
  const [, setVersion] = useState(0);
  const update = () => setVersion(n => n + 1);
  useEffect(() => {
    window.addEventListener("storage", update);
    window.addEventListener("pageshow", update);
    return () => { window.removeEventListener("storage", update); window.removeEventListener("pageshow", update); };
  }, []);
  const key = [metadata.venue, metadata.year, paper.id].join("/");
  const pending = reading.isPending(key), read = reading.isRead(key);
  const scale = metadata.scoreScales?.[paper.score_scale_key];
  const threshold = metadata.venue === "iclr" ? ({2026: 6, 2027: 3})[metadata.year] : null;
  const groupMenu = event => openReadingGroupMenu(event, reading, { key, title: paper.title, label: metadata.label }, update);
  return <article className="reader" onContextMenu={groupMenu}>
    <a href={`/${metadata.venue}/${metadata.year}/`} className="reader-venue">← {metadata.conference}</a>
    <div className="reader-heading"><h1><AbstractText as="span" className="iclr-title-text" text={paper.title} /></h1><CopyTitle title={paper.title} /></div>
    <div className="iclr-paper-meta">
      <span className="iclr-status">{STATUS_LABELS[paper.status] || paper.status}</span>
      {labels.filter(label => label.toLowerCase() !== paper.status.toLowerCase()).map(label => labelSources?.[label]
        ? <a className="iclr-status" data-presentation key={label} href={labelSources[label]} target="_blank" rel="noopener noreferrer">{label} ↗</a>
        : <span className="iclr-status" data-presentation key={label}>{label}</span>)}
      {paper.rating_count > 0 && <><strong>均分 {paper.rating_mean.toFixed(2)}{scale && ` / ${scale.max}`}</strong><Scores paper={paper} positiveThreshold={threshold} /><span>{paper.rating_count} 位评分</span></>}
      {scale && <span>{scale.label} · {scale.min}–{scale.max} 分</span>}
      <button className="iclr-button" type="button" aria-pressed={pending} onClick={() => {
        if (pending) reading.removePending(key); else reading.addPending(key, paper.title, metadata.label);
        update();
      }}>{pending ? "✓ 待阅读" : "待阅读"}</button>
      <button className="iclr-button" type="button" onClick={groupMenu}>分组</button>
      <button className="iclr-button" type="button" aria-pressed={read} onClick={() => { reading.mark(key, !read); update(); }}>{read ? "✓ 已阅读" : "标为已读"}</button>
    </div>
    {!reading.available && <p role="status">浏览器存储不可用，阅读状态仅在当前页面有效。</p>}
    <Keywords text={keywords} />
    <DetailBody metadata={metadata} paper={paper} detail={detail} />
  </article>;
}

const data = JSON.parse(document.getElementById("paper-data").textContent);
const root = document.getElementById("paper-reader");
const reading = paperReadingState(browserStorage(), portalPaperAliases());
createRoot(root).render(<PaperReader {...data} reading={reading} />);
