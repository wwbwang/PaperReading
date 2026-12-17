import React from "react";
import { createRoot } from "react-dom/client";
import { EditionContent } from "../src/content/dashboard/EditionContent.jsx";
import "./edition.css";

function Section({ id, title, children }) {
  return <section className="edition-panel" aria-label={title} id={id}>
    {id === "coverage-heading" ? <h1>{title}</h1> : <h2 className="sr-only">{title}</h2>}
    {children}
  </section>;
}
function Metric({ title, value, loading, loadingError }) {
  return <div><span>{title}</span><strong>{loading || loadingError ? "—" : value}</strong></div>;
}
function Panel({ headerControls, loading, loadingError, onRetry, className, children }) {
  if (loadingError) return <p role="alert">{loadingError} <button type="button" onClick={onRetry}>重试</button></p>;
  return <div className={className} aria-busy={loading}>{headerControls}{children}</div>;
}

const main = document.querySelector("main[data-snapshot]");
async function load() {
  const response = await fetch(main.dataset.snapshot);
  if (!response.ok) throw new Error("Snapshot unavailable");
  const snapshot = await response.json();
  document.title = snapshot.iclr.conference + " · PaperReading";
  createRoot(main).render(<EditionContent portal snapshot={snapshot} queries={snapshot.queries}
    visible={() => true} Section={Section} MetricCard={Metric} DataComponent={Panel} />);
}
load().catch(() => {
  const retry = document.createElement("button");
  retry.textContent = "刷新重试";
  retry.onclick = () => location.reload();
  main.replaceChildren("暂时无法加载论文。", retry);
});
