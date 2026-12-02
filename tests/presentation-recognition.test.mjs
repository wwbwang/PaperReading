import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { paperRecognition } from "../web/src/content/dashboard/paper-recognition.mjs";

test("official presentation lists support overlapping groups, independent awards and per-group sources", () => {
  const rows = [
    { id: "a", title: "One Paper!", status: "Poster" },
    { id: "b", title: "Other Paper", status: "Spotlight" },
  ];
  const result = paperRecognition(rows,
    { source: "awards", groups: { "Best Paper": ["One paper"] } },
    { groups: { Oral: ["One paper"], Spotlight: ["One paper"] }, authoritative: ["Spotlight"],
      groupSources: { Oral: "talks", Spotlight: "posters" } });
  assert.deepEqual(result.map(g => [g.label, [...g.ids], g.source]), [
    ["Best Paper", ["a"], "awards"], ["Oral", ["a"], "talks"], ["Spotlight", ["a"], "posters"],
  ]);
});

test("partial official lists preserve existing labels and never assign an ambiguous title", () => {
  const rows = [
    { id: "1", title: "A-B", status: "Oral" }, { id: "2", title: "AB", status: "Poster" },
    { id: "3", title: "Third", status: "Poster" },
  ];
  const [oral] = paperRecognition(rows, null, { groups: { Oral: ["ab", "Third"] } });
  assert.deepEqual([...oral.ids], ["1", "3"]);
  const [verified] = paperRecognition(rows, null, { groups: { Oral: ["Third"] }, groupIds: { Oral: ["2", "foreign"] } });
  assert.deepEqual([...verified.ids].sort(), ["1", "2", "3"]);
});

test("Poster requires an explicit presentation list rather than an acceptance status", () => {
  const rows = [
    { id: "accepted", title: "Accepted", status: "Poster" },
    { id: "scheduled", title: "Scheduled", status: "Published" },
  ];
  assert.deepEqual(paperRecognition(rows), []);
  const [poster] = paperRecognition(rows, null, {
    groupIds: { Poster: ["scheduled", "other-edition"] }, groupSources: { Poster: "official program" },
  });
  assert.equal(poster.label, "Poster");
  assert.deepEqual([...poster.ids], ["scheduled"]);
  assert.equal(poster.source, "official program");
});

const library = new URL("../library/", import.meta.url);
function papersPath(edition) {
  const iclr = /^iclr\/(2026|2027)$/.exec(edition);
  return new URL(iclr ? `../iclr${iclr[1]}/papers.jsonl` : edition + "/papers.jsonl", library);
}

function readPapers(papers) {
  return fs.readFileSync(papers, "utf8").trim().split("\n").map(line => {
    const { id, title } = JSON.parse(line);
    return { id, title };
  });
}

const announcements = JSON.parse(fs.readFileSync(new URL("../web/src/content/dashboard/paper-recognition.json", import.meta.url)));
for (const [edition, announcement] of Object.entries(announcements)) {
  const papers = papersPath(edition);
  test(edition + " published awards match distinct local papers", { skip: !fs.existsSync(papers) }, () => {
    const matched = paperRecognition(readPapers(papers), announcement);
    for (const [label, titles] of Object.entries(announcement.groups)) {
      const group = matched.find(group => group.label === label);
      assert.equal(group?.ids.size, titles.length, label);
      assert.match(group.source, /^https?:\/\//);
    }
  });
}

for (const file of fs.readdirSync(new URL("presentations/", library)).filter(name => name.endsWith(".json"))) {
  const audits = JSON.parse(fs.readFileSync(new URL("presentations/" + file, library)));
  for (const [edition, audit] of Object.entries(audits)) {
    const labels = new Set([...Object.keys(audit.groups ?? {}), ...Object.keys(audit.groupIds ?? {}),
      ...Object.keys(audit.groupEvidence ?? {}), ...Object.keys(audit.officialCounts ?? {})]);
    if (!labels.size) continue;
    const papers = papersPath(edition);
    test(edition + " official titles match distinct local papers", { skip: !fs.existsSync(papers) }, () => {
      const rows = readPapers(papers);
      const matched = paperRecognition(rows, null, audit);
      const titleGroups = paperRecognition(rows, null, { groups: audit.groups });
      for (const label of labels) {
        const titles = audit.groups?.[label] ?? [];
        const titleIds = titleGroups.find(g => g.label === label)?.ids ?? new Set();
        assert.equal(titleIds.size, titles.length, label);
        const forumIds = audit.groupIds?.[label] ?? [];
        assert.equal(new Set(forumIds).size, forumIds.length, label);
        const evidence = audit.groupEvidence?.[label] ?? {};
        const group = matched.find(g => g.label === label);
        assert.deepEqual(group?.ids, new Set([...titleIds, ...forumIds, ...Object.keys(evidence)]), label);
        if (audit.officialCounts?.[label] !== undefined) {
          assert.equal(group.ids.size, audit.officialCounts[label], `${label} official count`);
        }
        for (const [id, url] of Object.entries(evidence)) {
          assert.equal(group?.evidence?.[id], url);
          if (url.startsWith("/")) {
            assert.ok(url.startsWith(`/${edition}/program.html#event-`));
            assert.match(url, /#event-\d+$/);
          } else {
            assert.match(url, /^https:\/\//);
          }
        }
        assert.match(audit.groupSources[label], /^https?:\/\//);
      }
    });
  }
}
