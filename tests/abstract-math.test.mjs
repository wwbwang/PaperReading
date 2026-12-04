import test from "node:test";
import assert from "node:assert/strict";
import { abstractParts, mathOptions, normalizeTex, reflowAbstractText, renderTex, unwrapLatexAbstract } from "../web/src/content/dashboard/abstract-math.mjs";
import katex from "../web/src/content/assets/katex/katex.mjs";

test("LaTeX abstract wrappers preserve all paragraphs and formulas", () => {
  const body = "A full paragraph with $x_1$.\n\nThe last paragraph.";
  for (const prefix of ["", "%% Abstract\r\n"]) {
    const wrapped = prefix + "\\begin{abstract}\n" + body + "\n\\end{abstract}";
    assert.equal(unwrapLatexAbstract(wrapped), body);
  }
  assert.equal(unwrapLatexAbstract("\\begin{abstract}\n" + body), body);
  assert.equal(abstractParts(unwrapLatexAbstract("\\begin{abstract}\n" + body))[1].tex, "x_1");
});

test("a full LaTeX manuscript displays its abstract without exposing the template", () => {
  const source = String.raw`\documentclass{article}
\usepackage{times}
\begin{document}
\title{Another title}
\begin{abstract}
A full abstract with $x\to y$.
\end{abstract}
\section{Introduction}
This is outside the abstract.
\end{document}`;
  assert.equal(unwrapLatexAbstract(source), String.raw`A full abstract with $x\to y$.`);
  for (const text of ["A literal \\begin{abstract} example.", "\\begin{abstract} body \\end{abstract} footer",
    source.replace("\\end{abstract}", "")]) {
    assert.equal(unwrapLatexAbstract(text), text);
  }
});

test("hard-wrapped abstracts flow across the card while paragraphs and lists keep their breaks", () => {
  const source = "Online reinforcement learning has established\r\nitself for flow-\nbased models.\n \nThe method:\n- First step\n- Second step";
  assert.equal(reflowAbstractText(source),
    "Online reinforcement learning has established itself for flow-based models.\n \nThe method:\n- First step\n- Second step");
});

test("real LFP abstract renders bold initials without changing the source", () => {
  const text = String.raw`We present $\textbf{L}$ight $\textbf{F}$ield $\textbf{P}$rimitives ($\textbf{LFP}$).`;
  const parts = abstractParts(text);
  assert.equal(parts.map(p => p.source ?? p.text).join(""), text);
  assert.equal(parts.filter(p => p.tex).length, 4);
  for (const part of parts.filter(p => p.tex)) {
    assert.match(katex.renderToString(part.tex), /class="mord textbf"/);
  }
});

test("OmniLV reviewer strengths use the same math rendering as abstracts", () => {
  const source = String.raw`$\textbf{Comprehensive scope and ambition.}$ The work systematically tackles over 100 sub-tasks.

$\textbf{Sound architectural reasoning.}$ The separation is well motivated.`;
  const parts = abstractParts(source);
  assert.equal(parts.filter(p => p.tex).length, 2);
  assert.equal(parts.map(p => p.source ?? p.text).join(""), source);
  for (const part of parts.filter(p => p.tex)) assert.match(katex.renderToString(part.tex), /class="mord textbf"/);
});

test("literal double-escaped review formatting renders without changing matrix row breaks", () => {
  const source = String.raw`$\\textbf{Comprehensive scope and ambition.}$`;
  const [part] = abstractParts(source);
  assert.match(katex.renderToString(normalizeTex(part.tex)), /class="mord textbf"/);
  assert.equal(part.source, source);
  const matrix = String.raw`\begin{matrix}a & b\\c & d\end{matrix}`;
  assert.equal(normalizeTex(matrix), matrix);
  const newlineThenCommand = String.raw`a\\\textbf{b}`;
  assert.equal(normalizeTex(newlineThenCommand), newlineThenCommand);
});

test("nested typewriter styles render without losing bold or italic", () => {
  for (const [tex, style] of [
    [String.raw`\texttt{\textbf{Honey}}`, "texttt textbf"],
    [String.raw`\textbf{\texttt{foo\_ bar}}`, "texttt textbf"],
    [String.raw`\texttt{\textit{italic \textbf{bold}}}`, "texttt textbf textit"],
  ]) {
    const source = "$" + tex + "$";
    const [part] = abstractParts(source);
    assert.equal(part.source, source);
    assert.ok(katex.renderToString(normalizeTex(part.tex), mathOptions(false)).includes(style));
  }
});

test("redundant inline delimiters and standard author commands render as math", () => {
  const [part] = abstractParts(String.raw`$\( O(n^3) \)$`);
  assert.equal(normalizeTex(part.tex).trim(), "O(n^3)");
  assert.match(katex.renderToString(normalizeTex(part.tex), mathOptions(false)), /<msup>/);
  const text = String.raw`\mbox{RadDiff}\,\textless\,\ensuremath{x_2}\,\textgreater`;
  const html = katex.renderToString(normalizeTex(text), mathOptions(false));
  assert.match(html, /<mtext>RadDiff<\/mtext>/);
  assert.match(html, /&lt;/);
  assert.match(html, /<msub>/);
  assert.match(html, /&gt;/);
});

test("custom definitions stay local to the formula that declares them", () => {
  const options = mathOptions(false);
  katex.renderToString(String.raw`\gdef\paperLocal{x}\paperLocal`, options);
  assert.throws(() => katex.renderToString(String.raw`\paperLocal`, mathOptions(false)), /Undefined control sequence/);
});

test("repairs escaped superscripts, code markers and commands in real abstracts", () => {
  for (const [tex, mathml] of [
    [String.raw`f^{\*}=h\circ g`, /<msup>.*<mo[^>]*>∗<\/mo>/],
    [String.raw`\texttt{\<MASK\>}`, /<mtext[^>]*>&lt;MASK&gt;<\/mtext>/],
    [String.raw`p_\\mu=g_\\#p`, /<msub>.*μ.*<msub>.*#/],
    [String.raw`\max\left\\\{x,y\right\\\}`, /<mo[^>]*>\{<\/mo>.*<mo[^>]*>\}<\/mo>/],
  ]) {
    const source = "$" + tex + "$";
    const [part] = abstractParts(source);
    assert.equal(part.source, source);
    assert.match(renderTex(katex, part), mathml);
  }
});

test("recovery leaves ambiguous macros and valid row breaks alone", () => {
  const tex = String.raw`\begin{gather}a\\frac+1\end{gather}`;
  assert.equal(normalizeTex(tex), tex);
  assert.equal((renderTex(katex, { tex, display: true }).match(/<mtr>/g) || []).length, 2);
  for (const ambiguous of [String.raw`a\*b`, String.raw`\customTerm`,
    String.raw`\begin{aligned}x&=z^\\ast\\ y&=2\end{aligned}`]) {
    assert.throws(() => renderTex(katex, { tex: ambiguous, display: true }), /KaTeX parse error/);
  }
});

test("literal percent signs, colors and published character escapes render correctly", () => {
  for (const [source, expected] of [
    ["99.7%", String.raw`99.7\%`],
    [String.raw`\mathbf{45.8%}`, String.raw`\mathbf{45.8\%}`],
    [String.raw`12\\%+5`, String.raw`12\%+5`],
    [String.raw`\mathbf{7.27\\%}`, String.raw`\mathbf{7.27\%}`],
    [String.raw`\textbf{80\\% less}`, String.raw`\textbf{80\% less}`],
    [String.raw`\\textcolor{#148e6f}{\\textbf{GLM-4.7-Flash}}`, String.raw`\textcolor{#148e6f}{\textbf{GLM-4.7-Flash}}`],
    [String.raw`\textdegree{}`, String.raw`\text{°}`],
    [String.raw`\unicode{x2013}`, String.raw`\text{–}`],
    ["p&gt;0", "p>0"],
    ["&sim;11", String.raw`\sim{}11`],
  ]) {
    assert.equal(renderTex(katex, { tex: source, display: false }), katex.renderToString(expected, mathOptions(false)));
  }
  const rows = String.raw`\begin{gather}a\\% explain the first row
  b\end{gather}`;
  assert.equal(renderTex(katex, { tex: rows, display: true }), katex.renderToString(rows, mathOptions(true)));
  assert.equal(normalizeTex("x=2% explanatory comment"), "x=2% explanatory comment");
  assert.throws(() => renderTex(katex, { tex: String.raw`\unicode{x0041}` }), /Undefined control sequence/);
});

test("Springer vector formatting renders inside existing mathematical markup", () => {
  const [part] = abstractParts(String.raw`\({{{\underline{\varvec{I}}}}}\)`);
  const expected = katex.renderToString(String.raw`{{{\underline{\boldsymbol{I}}}}}`, mathOptions(false));
  assert.equal(renderTex(katex, part), expected);
  const ownDefinition = String.raw`\newcommand{\varvec}[1]{\mathrm{#1}}\varvec{I}`;
  assert.equal(renderTex(katex, { tex: ownDefinition, display: false }), katex.renderToString(ownDefinition, mathOptions(false)));
});

test("inline and display math, escaped delimiters, braces, and paragraphs", () => {
  const parts = abstractParts(String.raw`A $x_1$; \(y^2\).

$$\frac{a}{b}$$ \[\sum_i x_i\] $\text{cost $5}$ and \$10.`);
  assert.deepEqual(parts.filter(p => p.tex).map(p => [p.tex, p.display]), [
    ["x_1", false], ["y^2", false], [String.raw`\frac{a}{b}`, true],
    [String.raw`\sum_i x_i`, true], [String.raw`\text{cost $5}`, false],
  ]);
  assert.ok(parts.some(p => p.text?.includes("\n\n")));
});

test("ordinary prices, unpaired delimiters and code remain literal", () => {
  for (const text of ["Costs $10 and $20.", "unmatched $x", "$$x$", "`$x$`", "```\n$$x$$\n```", "$ spaced $", "\\$x\\$"]) {
    assert.deepEqual(abstractParts(text), [{ text }]);
  }
});

test("standalone display environments render while incomplete or quoted examples stay literal", () => {
  const align = String.raw`\begin{align*} P(W) &= W^{1/2-1/p}A \\ y &= Ax \end{align*}`;
  const equation = String.raw`\begin{equation*}\begin{aligned}A_M(\Delta)&=M\Delta\end{aligned}\end{equation*}`;
  const source = `The projection\n${align}\nwhere ${equation}.`;
  const parts = abstractParts(source);
  assert.deepEqual(parts.filter(p => p.tex).map(p => [p.tex, p.display]), [[align, true], [equation, true]]);
  assert.equal(parts.map(p => p.source ?? p.text).join(""), source);
  for (const tex of [align, equation]) assert.match(katex.renderToString(tex, { displayMode: true }), /katex-display/);
  for (const text of [String.raw`\begin{align*} x=1`, "`" + align + "`"]) {
    assert.deepEqual(abstractParts(text), [{ text }]);
  }
});

test("LaTeX dashes work in prose and inside math", () => {
  const source = String.raw`Reasoning$\textemdash{}$a prerequisite. The range \textendash two values.`;
  const parts = abstractParts(source);
  assert.equal(parts.map(p => p.source ?? p.text).join(""), source);
  assert.ok(parts.some(p => p.text === "–"));
  assert.match(katex.renderToString(normalizeTex(parts.find(p => p.tex).tex)), /—/);
});

test("text-mode commands handle nested emphasis from ACCV and preserve adjacent words", () => {
  const source = String.raw`A training-free \textbf{\textit{s}}table approach with \textbf{Weave Mamba Fusion (WMF)}, \texttt{foo\_bar}, and 6.0\%.`;
  const parts = abstractParts(source);
  assert.equal(parts.map(part => part.source ?? part.text).join(""), source);
  const [initial, name, code] = parts.filter(part => part.tag);
  assert.equal(initial.tag, "strong");
  assert.equal(initial.children[0].tag, "em");
  assert.deepEqual(initial.children[0].children, [{ text: "s" }]);
  assert.deepEqual(parts[2], { text: "table approach with " });
  assert.deepEqual(name.children, [{ text: "Weave Mamba Fusion (WMF)" }]);
  assert.equal(code.tag, "code");
  assert.equal(code.children.map(part => part.text).join(""), "foo_bar");
  assert.equal(parts.at(-2).text, "%");
});

test("text-mode notes can contain math, scripts and double-escaped formatting", () => {
  const source = String.raw`\\emph{Scores $x_1$} LaSOT\textsubscript{ext}\textsuperscript{2} in \LaTeX{}.`;
  const parts = abstractParts(source);
  const [emphasis, subscript, superscript] = parts.filter(part => part.tag);
  assert.equal(emphasis.tag, "em");
  assert.equal(emphasis.children.find(part => part.tex).tex, "x_1");
  assert.deepEqual([subscript.tag, superscript.tag], ["sub", "sup"]);
  assert.ok(parts.some(part => part.text === "LaTeX"));
  assert.equal(parts.map(part => part.source ?? part.text).join(""), source);
  for (const text of ["`\\textbf{literal}`", "\\textbf{unclosed", "\\unknown{value}", String.raw`\\\textit{line break}`]) {
    assert.deepEqual(abstractParts(text), [{ text }]);
  }
});

test("text-mode URLs and link labels allow only absolute HTTP or HTTPS destinations", () => {
  const source = String.raw`\href{https://example.org/code?a=1&b=2}{\textcolor{blue}{\textit{Project page}}} \url{http://example.org/}`;
  const [project, , address] = abstractParts(source);
  assert.equal(project.href, "https://example.org/code?a=1&b=2");
  assert.equal(project.children[0].children[0].tag, "em");
  assert.equal(address.href, "http://example.org/");
  for (const url of ["javascript:alert(1)", "data:text/html,<img>", "//example.org/", "https://user:pass@example.org/", "https:///path with spaces"]) {
    const [part] = abstractParts(`\\href{${url}}{<img>}`);
    assert.equal(part.tag, "span");
    assert.equal(part.href, undefined);
    assert.deepEqual(part.children, [{ text: "<img>" }]);
  }
});

test("renderer escapes HTML and rejects malformed math without trusting TeX", () => {
  const options = { trust: false, throwOnError: true, maxExpand: 1000, maxSize: 20 };
  assert.throws(() => katex.renderToString(String.raw`\frac{a`, options));
  const html = katex.renderToString(String.raw`\text{<img src=x onerror=alert(1)>}`, options);
  assert.ok(!html.includes("<img"));
  const link = katex.renderToString(String.raw`\href{javascript:alert(1)}{click}`, options);
  assert.ok(!link.includes("href="));
});
