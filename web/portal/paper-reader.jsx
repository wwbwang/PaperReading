import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { AbstractText } from "../src/content/dashboard/AbstractText.jsx";
import { CopyTitle, DetailBody, Keywords, PaperStatus, Scores } from "../src/content/dashboard/PaperContent.jsx";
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
  const statusLabel = labels.find(label => label.toLowerCase() === paper.status?.toLowerCase());
  const threshold = metadata.venue === "iclr" ? ({2026: 6, 2027: 3})[metadata.year] : null;
  const groupMenu = event => openReadingGroupMenu(event, reading, { key, title: paper.title, label: metadata.label }, update);
  return <article className="reader" onContextMenu={groupMenu}>
    <a href={`/${metadata.venue}/${metadata.year}/`} className="reader-venue">← {metadata.conference}</a>
    <div className="reader-heading"><h1><AbstractText as="span" className="iclr-title-text" text={paper.title} /></h1><CopyTitle title={paper.title} /></div>
    <div className="iclr-paper-meta">
      <PaperStatus status={paper.status} href={labelSources?.[statusLabel]} />
      {labels.filter(label => label !== statusLabel).map(label => labelSources?.[label]
        ? <a className="iclr-status" data-presentation key={label} href={labelSources[label]} target="_blank" rel="noopener noreferrer">{label} ↗</a>
        : <span className="iclr-status" data-presentation key={label}>{label}</span>)}
      {paper.rating_count > 0 && Number.isFinite(paper.rating_mean) && <><strong>均分 {paper.rating_mean.toFixed(2)}{scale && ` / ${scale.max}`}</strong><Scores paper={paper} positiveThreshold={threshold} /><span>{paper.rating_count} 位评分</span></>}
      {scale && <span>{scale.label} · {scale.min}–{scale.max} 分</span>}
      <button className="iclr-button" type="button" aria-pressed={pending} onClick={() => {
        if (pending) reading.removePending(key); else reading.addPending(key, paper.title, metadata.label);
        update();
      }}>{pending ? "✓ 待阅读" : "待阅读"}</button>
      <button className="iclr-button" type="button" onClick={groupMenu}>分组</button>
      <button className="iclr-button" type="button" aria-pressed={reading.isFavorite(key)}
        onClick={() => { reading.toggleFavorite(key, paper.title); update(); }}>{reading.isFavorite(key) ? "★ 已收藏" : "☆ 收藏"}</button>
      <button className="iclr-button" type="button" aria-pressed={read} onClick={() => { reading.mark(key, !read, paper.title); update(); }}>{read ? "✓ 已阅读" : "标为已读"}</button>
    </div>
    {!reading.available && <p role="status">浏览器存储不可用，阅读状态仅在当前页面有效。</p>}
    <Keywords text={keywords} />
    <DetailBody metadata={metadata} paper={paper} detail={detail} />
  </article>;
}

function ReaderUnavailable() {
  return <p className="reader" role="alert">论文详情暂时无法显示。 <a href="/">返回论文库</a></p>;
}

class ReaderBoundary extends React.Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? <ReaderUnavailable /> : this.props.children;
  }
}

const root = createRoot(document.getElementById("paper-reader"));
try {
  const { metadata, paper, detail, keywords, labels, labelSources } =
    JSON.parse(document.getElementById("paper-data").textContent);
  if (!metadata?.venue || !paper?.id || typeof paper.title !== "string" || !detail) {
    throw new Error("Invalid paper data");
  }
  const reading = paperReadingState(browserStorage(), portalPaperAliases());
  const presentationLabels = Array.isArray(labels) ? labels.filter(label => typeof label === "string") : [];
  root.render(<ReaderBoundary>
    <PaperReader metadata={metadata} paper={paper} detail={detail} keywords={keywords}
      labels={presentationLabels} labelSources={labelSources} reading={reading} />
  </ReaderBoundary>);
} catch {
  root.render(<ReaderUnavailable />);
}
