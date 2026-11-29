import katex from "./katex.mjs";

document.dispatchEvent(new CustomEvent("paperreading:katex-ready", { detail: katex }));
