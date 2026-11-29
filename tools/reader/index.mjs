// Write the same badges as the dashboard and fetch each paper with a single indexed lookup.
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { paperRecognition } from "../../web/src/content/dashboard/paper-recognition.mjs";

const [snapshot, assets, output] = process.argv.slice(2);
const data = JSON.parse(fs.readFileSync(snapshot));
const m = data.iclr, rows = data.queries.papers.rows;
const announcement = JSON.parse(fs.readFileSync(new URL("../../web/src/content/dashboard/paper-recognition.json", import.meta.url)))[m.venue + "/" + m.year];
const groups = paperRecognition(rows, announcement, m.presentations);
const meta = Object.fromEntries(["venue","year","label","conference","revision","reviewFields","reviewPolicy","scoreScales","publisherAbstractNotices"].map(k => [k,m[k]]));
const index = new DatabaseSync(output);
index.exec("CREATE TABLE papers (id TEXT PRIMARY KEY, payload TEXT NOT NULL) WITHOUT ROWID; CREATE TABLE edition (metadata TEXT NOT NULL); BEGIN");
index.prepare("INSERT INTO edition VALUES (?)").run(JSON.stringify(meta));
if (rows.length) {
  const search = new DatabaseSync(path.join(assets, "_search.sqlite3"), {readOnly: true});
  const keywords = new Map(search.prepare("SELECT id, keywords FROM papers").all().map(r => [r.id, r.keywords]));
  try {
    const insert = index.prepare("INSERT INTO papers VALUES (?, ?)");
    const byChunk = Map.groupBy(rows, row => row.detail_chunk);
    for (const [chunk, papers] of byChunk) {
      const details = JSON.parse(fs.readFileSync(path.join(assets, chunk + ".json")));
      for (const paper of papers) {
        const detail = details[paper.id];
        if (!detail || !keywords.has(paper.id)) throw new Error("Missing detail for " + paper.id);
        const paperGroups = groups.filter(g => g.ids.has(paper.id));
        const labels = paperGroups.map(g => g.label);
        const labelSources = Object.fromEntries(paperGroups.filter(g => g.evidence?.[paper.id])
          .map(g => [g.label, g.evidence[paper.id]]));
        insert.run(paper.id, JSON.stringify({paper, detail, keywords: keywords.get(paper.id), labels,
          ...(Object.keys(labelSources).length ? {labelSources} : {})}));
      }
    }
  } finally { search.close(); }
}
index.exec("COMMIT"); index.close();
