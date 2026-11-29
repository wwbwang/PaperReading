import React, { useEffect, useMemo, useState } from "react";
import { abstractParts, normalizeTex, reflowAbstractText, unwrapLatexAbstract } from "./abstract-math.mjs";

const katexModule = "/author-assets/katex-loader.mjs";
const katexStyles = "/author-assets/katex.css";
let enginePromise;
let katexPromise;

function loadKatex() {
  if (katexPromise) return katexPromise;
  let css = document.querySelector(`link[href="${katexStyles}"]`);
  if (!css) css = Object.assign(document.createElement("link"), { rel: "stylesheet", href: katexStyles });
  const stylesReady = css.sheet ? Promise.resolve() : new Promise((resolve, reject) => {
    css.addEventListener("load", resolve, { once: true });
    css.addEventListener("error", () => { css.remove(); reject(new Error("KaTeX stylesheet unavailable")); }, { once: true });
  });
  if (!css.isConnected) document.head.append(css);
  enginePromise ??= new Promise((resolve, reject) => {
    const script = Object.assign(document.createElement("script"), { type: "module", src: katexModule });
    const onReady = event => resolve(event.detail);
    document.addEventListener("paperreading:katex-ready", onReady, { once: true });
    script.addEventListener("error", () => {
      document.removeEventListener("paperreading:katex-ready", onReady);
      script.remove();
      reject(new Error("KaTeX module unavailable"));
    }, { once: true });
    document.head.append(script);
  }).catch(error => { enginePromise = undefined; throw error; });
  katexPromise = Promise.all([enginePromise, stylesReady])
    .then(([katex]) => katex)
    .catch(error => { katexPromise = undefined; throw error; });
  return katexPromise;
}

function hasMath(parts) {
  return parts.some(part => part.tex !== undefined || (part.children && hasMath(part.children)));
}

function renderParts(parts, reflow, allowLinks, katex) {
  return parts.map((part, index) => {
    if (part.tag) {
      const link = allowLinks && part.tag === "a";
      const Inline = part.tag === "a" && !link ? "span" : part.tag;
      return <Inline key={index} style={part.style} {...(link ? { href: part.href, target: "_blank", rel: "noopener noreferrer" } : {})}>
        {renderParts(part.children, reflow, allowLinks && !link, katex)}
      </Inline>;
    }
    if (part.tex === undefined) return <React.Fragment key={index}>{reflow ? reflowAbstractText(part.text) : part.text}</React.Fragment>;
    if (!katex) return <React.Fragment key={index}>{part.source}</React.Fragment>;
    try {
      const html = katex.renderToString(normalizeTex(part.tex), {
        displayMode: part.display, output: "htmlAndMathml", trust: false,
        throwOnError: true, strict: "ignore", maxExpand: 1000, maxSize: 20,
      });
      return <span key={index} className={part.display ? "iclr-math-block" : "iclr-math-inline"}
        dangerouslySetInnerHTML={{ __html: html }} />;
    } catch {
      return <React.Fragment key={index}>{part.source}</React.Fragment>;
    }
  });
}

export function AbstractText({ text, className = "iclr-abstract", fallback = "这篇论文尚未收录摘要。", reflow = true, as: Tag = "div" }) {
  const parts = useMemo(() => abstractParts(text || fallback), [text, fallback]);
  const needsMath = hasMath(parts);
  const [katex, setKatex] = useState(null);
  useEffect(() => {
    if (!needsMath) return;
    let active = true;
    loadKatex().then(module => { if (active) setKatex(module); }).catch(() => {});
    return () => { active = false; };
  }, [needsMath]);
  const rendered = useMemo(() => renderParts(parts, reflow, Tag !== "span", katex), [parts, reflow, Tag, katex]);
  return <Tag className={`iclr-rich-text ${className}`}>{rendered}</Tag>;
}

export function PaperAbstract({ text, className, fallback }) {
  return <AbstractText text={unwrapLatexAbstract(text)} className={className} fallback={fallback} />;
}
