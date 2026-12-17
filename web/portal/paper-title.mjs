import { abstractParts, renderTex } from "/author-assets/abstract-math.mjs";

let stylesReady;

function waitForStyles() {
  const href = "/author-assets/katex.css";
  const existing = document.querySelector(`link[href="${href}"]`);
  if (existing?.sheet) return Promise.resolve();
  return stylesReady ??= new Promise((resolve, reject) => {
    const css = existing || Object.assign(document.createElement("link"), { rel: "stylesheet", href });
    css.addEventListener("load", resolve, { once: true });
    css.addEventListener("error", () => { css.remove(); reject(new Error("KaTeX stylesheet unavailable")); }, { once: true });
    if (!existing) document.head.append(css);
  }).catch(error => {
    stylesReady = undefined;
    throw error;
  });
}

function containsFormula(parts) {
  return parts.some(part => part.tex !== undefined || (part.children && containsFormula(part.children)));
}

function appendText(node, text, terms) {
  if (!terms?.length) { node.append(text); return; }
  // Match normalized words while preserving the original punctuation and math.
  const tokens = new Set(terms.flatMap(term => term.toLowerCase().split(" ")));
  for (const part of text.split(/([\p{L}\p{N}]+)/gu)) {
    if (tokens.has(part.toLowerCase())) {
      const mark = document.createElement("mark");
      mark.textContent = part;
      node.append(mark);
    } else node.append(part);
  }
}

function appendParts(node, parts, katex, terms) {
  for (const part of parts) {
    if (part.tag) {
      const inline = document.createElement(part.tag === "a" ? "span" : part.tag);
      if (part.style) Object.assign(inline.style, part.style);
      appendParts(inline, part.children, katex, terms);
      node.append(inline);
    } else if (part.tex === undefined) {
      appendText(node, part.text, terms);
    } else {
      const span = document.createElement("span");
      try { span.innerHTML = renderTex(katex, part); }
      catch { span.textContent = part.source; }
      node.append(span);
    }
  }
}

export function renderPaperTitle(node, title, terms) {
  const partsNode = node.appendChild(document.createTextNode(title));
  const parts = abstractParts(title);
  if (!parts.some(part => part.source !== undefined)) {
    if (terms?.length) {
      partsNode.remove();
      appendText(node, title, terms);
    }
    return;
  }
  function render(katex) {
    const fragment = document.createDocumentFragment();
    appendParts(fragment, parts, katex, terms);
    partsNode.replaceWith(fragment);
  }
  if (!containsFormula(parts)) {
    render();
    return;
  }
  Promise.all([import("/author-assets/katex.mjs"), waitForStyles()])
    .then(([{ default: katex }]) => render(katex)).catch(() => {});
}
