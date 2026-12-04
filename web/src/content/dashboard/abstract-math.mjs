// Delimited formulas go to KaTeX. Text-mode commands use an allowlist of inline elements.
const delimiters = [["$$", "$$", true], ["\\[", "\\]", true], ["\\(", "\\)", false], ["$", "$", false]];
const displayEnvironment = /\\begin\{((?:align|equation)\*?)\}/y;
const dashCommand = /\\(textemdash|textendash)\b(?:\{\})?/y;
const dashes = { textemdash: "—", textendash: "–" };
const unicodeDashes = { 2013: dashes.textendash, 2014: dashes.textemdash };
const mathEntities = { gt: ">", lt: "<", sim: "\\sim{}" };
const textTags = new Map(Object.entries({
  textbf: "strong", textit: "em", emph: "em", underline: "u", texttt: "code",
  textsuperscript: "sup", textsubscript: "sub", textsc: "span", textsf: "span",
  textnormal: "span", textup: "span", mbox: "span", textcolor: "span", href: "a", url: "a",
}));
const textSymbols = new Map(Object.entries({
  LaTeX: "LaTeX", TeX: "TeX", textdegree: "°", texttimes: "×", textgreater: ">", textasciicircum: "^",
}));
const styles = {
  textsc: { fontVariant: "small-caps" }, textsf: { fontFamily: "sans-serif" },
  textnormal: { fontWeight: "normal", fontStyle: "normal" }, textup: { fontStyle: "normal" },
};
const colors = new Set(["red", "blue", "green", "cyan", "magenta", "yellow", "orange", "purple", "brown", "gray"]);
const textCommand = /\\{1,2}([A-Za-z]+)[ \t]*\{/y;

export function unwrapLatexAbstract(text = "") {
  const source = text.trim();
  const opening = /^(?:%[^\r\n]*\r?\n[ \t]*)*\\begin\{abstract\}/.exec(source);
  if (opening) {
    const body = source.slice(opening[0].length);
    const closing = "\\end{abstract}";
    const end = body.indexOf(closing);
    if (end === -1) return body.trim();
    if (!body.slice(end + closing.length).trim()) return body.slice(0, end).trim();
  }
  if (source.startsWith("\\documentclass") && source.endsWith("\\end{document}")) {
    const body = /\\begin\{document\}[\s\S]*?^[ \t]*\\begin\{abstract\}([\s\S]*?)^[ \t]*\\end\{abstract\}/m.exec(source);
    if (body) return body[1].trim();
  }
  return text;
}

export function reflowAbstractText(text) {
  return text.replace(/\r\n?/g, "\n").replace(/[ \t]*\n(?:[ \t]*\n)*[ \t]*/g, (gap, offset, source) => {
    const rest = source.slice(offset + gap.length);
    if (gap.indexOf("\n") !== gap.lastIndexOf("\n") || /^(?:[-*•]|\(?\d+[.)])[ \t]/.test(rest)) return gap;
    return source[offset - 1] === "-" && /^\p{L}/u.test(rest) ? "" : " ";
  });
}

// Some public reviews contain a literal extra escape before text/formatting
// commands. Repair those commands for display without decoding TeX row breaks.
export function normalizeTex(tex) {
  const wrapped = /^\\\(([\s\S]*?)\\\)$/.exec(tex.trim());
  if (wrapped && !/\\[()]/.test(wrapped[1])) tex = wrapped[1];
  if (!tex.includes("\\begin{")) {
    tex = tex.replace(/(?<!\\)\\\\(?=(?:textbf|textit|textnormal|textrm|textsf|texttt|mathbf|mathrm|mathit|mathcal|mathbb|boldsymbol|operatorname|frac|dfrac|tfrac|sqrt)\b)/g, "\\");
    // On a single line KaTeX can accept this as a row break followed by a
    // comment. Preserve the numeric percentage before the first parse.
    if (!/[\r\n]/.test(tex)) {
      tex = tex.replace(/(?<=\d)\\\\%/g, "\\%");
      // Published formulas also spell trailing percentages without an escape.
      tex = tex.replace(/(?<=\d)%(?=[ \t}\])]*$)/g, "\\%");
    }
  }
  return tex.replace(/(?<!\\)\\(textemdash|textendash)\b(?:\{\})?/g, (_, name) => `\\text{${dashes[name]}}`);
}

export function mathOptions(displayMode) {
  return {
    displayMode, output: "htmlAndMathml", trust: false,
    throwOnError: true, strict: "ignore", maxExpand: 1000, maxSize: 20,
    // KaTeX extends the supplied object with macros defined by the source.
    // Give each formula its own object so definitions cannot leak between papers.
    macros: {
      "\\mbox": "\\text{#1}",
      "\\ensuremath": "\\text{\\(#1\\)}",
      "\\textless": "\\text{<}",
      "\\textgreater": "\\text{>}",
    },
  };
}

function repairTex(tex) {
  const repaired = tex
    .replace(/(?<!\\)(\^(?:\{\s*)?)\\\*/g, "$1\\ast")
    .replace(/(?<!\\)\\texttt\{\\<([\w:/.-]+)\\>\}/g, "\\texttt{<$1>}")
    .replace(/(?<!\\)(\\(?:left|middle|right))\\{2,3}(?=[{}|])/g, "$1\\")
    .replace(/(?<!\\)\\textdegree\b(?:\{\})?/g, "\\text{°}")
    .replace(/(?<!\\)\\unicode\{x(201[34])\}/g, (_, code) => `\\text{${unicodeDashes[code]}}`)
    .replace(/(?<!\\)\\varvec(?=[ \t]*\{)/g, "\\boldsymbol")
    .replace(/&(gt|lt|sim);/g, (_, name) => mathEntities[name]);

  // A double backslash can be a deliberate row break inside an environment.
  if (repaired.includes("\\begin{")) return repaired;
  return repaired.replace(/(?<!\\)\\\\(?=(?:ast|circ|epsilon|frac|ge|in|infty|le|mathbb|mathcal|mathrm|mu|sim|sqrt|tau|text|textcolor|times|top)\b|[%#$|])/g, "\\");
}

export function renderTex(katex, part) {
  const tex = normalizeTex(part.tex);
  try {
    return katex.renderToString(tex, mathOptions(part.display));
  } catch (error) {
    const repaired = repairTex(tex);
    if (repaired === tex) throw error;
    return katex.renderToString(repaired, mathOptions(part.display));
  }
}

function escaped(text, index) {
  let slashes = 0;
  while (index > 0 && text[--index] === "\\") slashes++;
  return slashes % 2 === 1;
}

function readArgument(text, start) {
  if (text[start] !== "{") return null;
  let depth = 1;
  for (let i = start + 1; i < text.length; i++) {
    if (escaped(text, i)) continue;
    if (text[i] === "{" && ++depth > 16) return null;
    if (text[i] === "}" && --depth === 0) return { value: text.slice(start + 1, i), end: i + 1 };
  }
  return null;
}

function httpLink(value) {
  const candidate = value.trim();
  if (!/^https?:\/\/[^\s\\{}<>]+$/i.test(candidate)) return undefined;
  try {
    const url = new URL(candidate);
    if (url.hostname && !url.username && !url.password) return url.href;
  } catch { /* Leave malformed destinations as text. */ }
}

function textPart(text, start, level) {
  if (text[start] !== "\\" || text[start - 1] === "\\" || level >= 16) return null;
  textCommand.lastIndex = start;
  const name = textCommand.exec(text)?.[1];
  if (!textTags.has(name) && !textSymbols.has(name)) return null;
  const argument = readArgument(text, textCommand.lastIndex - 1);
  if (!argument) return null;
  if (textSymbols.has(name)) {
    return argument.value ? null : { part: { text: textSymbols.get(name), source: text.slice(start, argument.end) }, end: argument.end };
  }

  let { value, end } = argument;
  let tag = textTags.get(name), href, style = styles[name];
  if (name === "href" || name === "textcolor") {
    const next = readArgument(text, end + /^[ \t]*/.exec(text.slice(end))[0].length);
    if (!next) return null;
    if (name === "href") href = httpLink(value);
    else if (colors.has(value)) style = { color: `color-mix(in srgb, ${value} 55%, currentColor)` };
    ({ value, end } = next);
  } else if (name === "url") {
    href = httpLink(value);
  }
  if (tag === "a" && !href) tag = "span";
  const children = name === "url" ? [{ text: value }] : parseParts(value, level + 1);
  return { part: { tag, href, style, children, source: text.slice(start, end) }, end };
}

function parseParts(text, level) {
  const parts = [];
  let plain = 0;
  for (let i = 0; i < text.length; i++) {
    if (escaped(text, i)) continue;
    // Examples/code must remain literal, even when they contain dollars.
    if (text[i] === "`") {
      const marker = /^`+/.exec(text.slice(i))[0];
      const end = text.indexOf(marker, i + marker.length);
      if (end >= 0) { i = end + marker.length - 1; continue; }
    }
    if (text[i] === "\\") {
      dashCommand.lastIndex = i;
      const dash = dashCommand.exec(text);
      if (dash) {
        if (i > plain) parts.push({ text: text.slice(plain, i) });
        parts.push({ text: dashes[dash[1]], source: dash[0] });
        plain = i + dash[0].length;
        i = plain - 1;
        continue;
      }
      displayEnvironment.lastIndex = i;
      const environment = displayEnvironment.exec(text);
      if (environment) {
        const close = `\\end{${environment[1]}}`;
        const end = text.indexOf(close, displayEnvironment.lastIndex);
        if (end >= 0 && !escaped(text, end)) {
          if (i > plain) parts.push({ text: text.slice(plain, i) });
          plain = end + close.length;
          const tex = text.slice(i, plain);
          parts.push({ tex, source: tex, display: true });
          i = plain - 1;
          continue;
        }
      }
    }
    const prose = textPart(text, i, level);
    if (prose) {
      if (i > plain) parts.push({ text: text.slice(plain, i) });
      parts.push(prose.part);
      plain = prose.end;
      i = plain - 1;
      continue;
    }
    if (text[i] === "\\" && (level ? /^[%&_#$\{\}]/ : /^[%&_]/).test(text.slice(i + 1, i + 2))) {
      if (i > plain) parts.push({ text: text.slice(plain, i) });
      parts.push({ text: text[i + 1], source: text.slice(i, i + 2) });
      plain = ++i + 1;
      continue;
    }
    const delimiter = delimiters.find(([open]) => text.startsWith(open, i));
    if (!delimiter) continue;
    const [open, close, display] = delimiter;
    const start = i + open.length;
    if (open === "$" && /\s/.test(text[start] ?? " ")) continue;
    let depth = 0;
    let end = -1;
    for (let j = start; j < text.length; j++) {
      if (escaped(text, j)) continue;
      if (!display && text.startsWith("\n\n", j)) break;
      if (!depth && text.startsWith(close, j)) {
        // Avoid treating ordinary prices such as "$10 and $20" as math.
        if (open === "$" && (/\s/.test(text[j - 1] ?? " ") || /\d/.test(text[j + 1] ?? ""))) break;
        end = j; break;
      }
      if (text[j] === "{") depth++;
      else if (text[j] === "}") depth = Math.max(0, depth - 1);
    }
    if (end < 0 || end === start) { i += open.length - 1; continue; }
    if (i > plain) parts.push({ text: text.slice(plain, i) });
    parts.push({ tex: text.slice(start, end), source: text.slice(i, end + close.length), display });
    i = end + close.length - 1;
    plain = i + 1;
  }
  if (plain < text.length) parts.push({ text: text.slice(plain) });
  return parts;
}

export function abstractParts(source) {
  return parseParts(String(source ?? ""), 0);
}
