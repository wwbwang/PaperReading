import { abstractParts, normalizeTex } from "/author-assets/abstract-math.mjs";

function appendParts(node, parts, katex) {
  for (const part of parts) {
    if (part.tag) {
      const inline = document.createElement(part.tag === "a" ? "span" : part.tag);
      if (part.style) Object.assign(inline.style, part.style);
      appendParts(inline, part.children, katex);
      node.append(inline);
    } else if (part.tex === undefined) {
      node.append(part.text);
    } else {
      const span = document.createElement("span");
      try { katex.render(normalizeTex(part.tex), span, { trust: false, throwOnError: true, strict: "ignore", maxExpand: 1000, maxSize: 20 }); }
      catch { span.textContent = part.source; }
      node.append(span);
    }
  }
}

export function renderPaperTitle(node, title) {
  node.append(document.createTextNode(title));
  const parts = abstractParts(title);
  if (!parts.some(part => part.source !== undefined)) return;
  const partsNode = node.firstChild;
  import("/author-assets/katex.mjs").then(({ default: katex }) => {
    if (!document.querySelector('link[href="/author-assets/katex.css"]')) {
      const css = document.createElement("link");
      css.rel = "stylesheet"; css.href = "/author-assets/katex.css"; document.head.append(css);
    }
    const fragment = document.createDocumentFragment();
    appendParts(fragment, parts, katex);
    partsNode.replaceWith(fragment);
  }).catch(() => {});
}
