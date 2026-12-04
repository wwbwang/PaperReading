#!/usr/bin/env node
import { readFileSync, readdirSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { paperRecognition } from "../web/src/content/dashboard/paper-recognition.mjs";

const root = new URL("../", import.meta.url);
const read = path => JSON.parse(readFileSync(new URL(path, root), "utf8"));
const titleKey = value => value.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

function verify(edition, labels) {
  const records = readdirSync(new URL("library/presentations/", root))
    .filter(name => name.endsWith(".json"))
    .map(name => read(`library/presentations/${name}`)[edition])
    .filter(Boolean);
  if (records.length !== 1) throw new Error(`${edition}: expected one checked-in presentation audit`);
  const [audit] = records;
  const directory = `web/dist/${edition}/`;
  const { snapshot } = read(directory + "data-app-build.json");
  if (!/^snapshot\.[a-f0-9]{64}\.json$/.test(snapshot.path)) throw new Error("Invalid snapshot path");
  const built = read(directory + snapshot.path);
  const deployed = built.iclr.presentations;
  const { rows } = built.queries.papers;
  const announcement = read("web/src/content/dashboard/paper-recognition.json")[edition];
  const actual = new Map(paperRecognition(rows, announcement, deployed).map(group => [group.label, group.ids]));

  const byId = new Set(rows.map(row => row.id));
  const titles = new Map();
  for (const row of rows) {
    const key = titleKey(row.title);
    titles.set(key, titles.has(key) ? null : row.id);
  }
  for (const label of labels) {
    const group = `${edition} ${label}`;
    const fields = ["groups", "groupIds", "groupEvidence", "groupSources", "officialCounts"];
    if (!fields.slice(0, 3).some(field => Object.hasOwn(audit[field] ?? {}, label))) {
      throw new Error(`${group}: no saved roster or evidence`);
    }
    for (const field of fields) {
      if (!isDeepStrictEqual(audit[field]?.[label], deployed?.[field]?.[label])) {
        throw new Error(`${group}: built ${field} differs from the saved audit; rebuild this edition`);
      }
    }
    const expected = new Set(audit.groupIds?.[label] ?? []);
    for (const id of Object.keys(audit.groupEvidence?.[label] ?? {})) expected.add(id);
    for (const title of audit.groups?.[label] ?? []) {
      const id = titles.get(titleKey(title));
      if (!id) throw new Error(`${group}: no unique match for ${title}`);
      expected.add(id);
    }
    for (const id of expected) {
      if (!byId.has(id)) throw new Error(`${group}: unknown paper ID ${id}`);
    }
    const official = audit.officialCounts?.[label];
    if (official !== undefined && expected.size !== official) {
      throw new Error(`${group}: ${expected.size} unique matches for ${official} official records`);
    }
    const displayed = actual.get(label) ?? new Set();
    if (!isDeepStrictEqual(displayed, expected)) {
      const missing = [...expected].filter(id => !displayed.has(id));
      const extra = [...displayed].filter(id => !expected.has(id));
      throw new Error(`${group}: displayed membership differs (missing: ${missing.join(", ")}; extra: ${extra.join(", ")})`);
    }
    const count = official === undefined ? `${expected.size} saved matches; no official total recorded`
      : `${expected.size}/${official} official records matched`;
    console.log(`${group}: ${count}; ${displayed.size} in the built dashboard`);
  }
}

const [edition, ...labels] = process.argv.slice(2);
if (!edition || !/^[a-z][a-z0-9-]*\/20\d{2}$/.test(edition) || !labels.length) {
  console.error("Usage: node scripts/verify_presentations.mjs iccv/2025 Oral [Highlight ...]");
  process.exitCode = 2;
} else {
  try {
    verify(edition, labels);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
