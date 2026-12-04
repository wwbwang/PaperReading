// The dashboard compiler disallows dynamic imports in authored JSX.
{
  const script = document.currentScript;
  const module = new URL("./katex.mjs", script.src);
  module.search = new URL(script.src).search;
  script.katex = import(module.href).then(exports => exports.default);
}
