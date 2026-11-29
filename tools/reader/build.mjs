import { build } from "esbuild";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
await build({
  entryPoints: [path.join(here, "../../web/portal/paper-reader.jsx")],
  outfile: path.join(process.argv[2], "reader.js"),
  nodePaths: [path.join(here, "node_modules")],
  bundle: true, format: "esm", minify: true, legalComments: "eof",
  define: { "process.env.NODE_ENV": '"production"' },
});
