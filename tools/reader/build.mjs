import { build } from "esbuild";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
await build({
  entryPoints: {
    reader: path.join(here, "../../web/portal/paper-reader.jsx"),
    edition: path.join(here, "../../web/portal/edition.jsx"),
  },
  outdir: process.argv[2],
  nodePaths: [path.join(here, "node_modules")],
  bundle: true, format: "esm", minify: true, legalComments: "eof",
  define: { "process.env.NODE_ENV": '"production"' },
});
