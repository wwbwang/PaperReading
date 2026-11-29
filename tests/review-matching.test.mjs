import test from "node:test";
import assert from "node:assert/strict";
import { matchReviewNotes, notesForReviewer, reviewRatingDiffers } from "../web/src/content/dashboard/review-matching.mjs";
import { isOpenReviewPaper, loadReviewText, reviewForumUrl } from "../web/src/content/dashboard/paper-loader.mjs";

test("linked OpenReview forums match the actual paper and supported venue, even via PDF", () => {
  const link = { paper_url: "https://icml.cc/poster/10", pdf_url: "https://openreview.net/pdf?id=abcDef1234" };
  assert.ok(isOpenReviewPaper({ venue: "icml" }, link, "abcDef1234"));
  assert.ok(!isOpenReviewPaper({ venue: "icml" }, link, "other"));
  assert.ok(isOpenReviewPaper({ venue: "icml" }, { paper_url: "https://openreview.net/forum?id=cw7MYyDL33" }, "40123"));
  assert.ok(!isOpenReviewPaper({ venue: "cvpr" }, link, "abcDef1234"));
  assert.ok(isOpenReviewPaper({ venue: "neurips", year: 2025 }, { paper_url: "https://neurips.cc/virtual/2025/poster/136220" }, "Bi1udlTjMb"));
  assert.ok(!isOpenReviewPaper({ venue: "icml", year: 2025 }, { pdf_url: "https://openreview.net/pdf?id=46710" }, "46710"));
  const position = { paper_url: "https://proceedings.mlr.press/v306/swaminathan26a.html", program_type: "Position Paper" };
  assert.equal(reviewForumUrl({ venue: "icml", year: 2026 }, position, "02sR3qKGMd"), "https://openreview.net/forum?id=02sR3qKGMd");
  assert.equal(reviewForumUrl({ venue: "icml", year: 2026 }, { ...position, program_type: "Journal Presentation" }, "02sR3qKGMd"), "");
  const published = {
    paper_url: "https://proceedings.mlr.press/v267/forouzandeh25a.html",
    program_url: "https://icml.cc/virtual/2025/poster/46524",
  };
  assert.equal(reviewForumUrl({ venue: "icml", year: 2025 }, published, "3hYrORJndz"),
    "https://openreview.net/forum?id=3hYrORJndz");
  assert.equal(reviewForumUrl({ venue: "icml", year: 2026 }, published, "3hYrORJndz"), "");
  assert.equal(reviewForumUrl({ venue: "icml", year: 2025 }, published, "46524"), "");
  const creative = { paper_url: "https://proceedings.neurips.cc/paper/2025", review_forum_id: "YUoJWG0duI" };
  assert.equal(reviewForumUrl({ venue: "neurips", year: 2025 }, creative, "0a7420ed5f888b5fe4396289"), "https://openreview.net/forum?id=YUoJWG0duI");
  assert.equal(reviewForumUrl({ venue: "neurips", year: 2025 }, { ...creative, review_forum_id: "1234567890" }, "0a7420ed5f888b5fe4396289"), "");
});

test("manual refresh fetches a new result after an empty cached lookup", async t => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async input => {
    requests.push(new URL(input, "http://localhost/").searchParams);
    return Response.json({ status: "empty", paper_id: "abc", reviews: [] });
  });
  const m = { venue: "icml", year: 2025, revision: "a" };
  await Promise.all([loadReviewText(m, "abc"), loadReviewText(m, "abc")]);
  await loadReviewText(m, "abc", true);
  assert.equal(requests.length, 2);
  assert.equal(requests[1].get("refresh"), "1");
  assert.equal(requests[1].get("conference"), "icml");
});

test("review request errors report the current failure and leave a retry available", async t => {
  const responses = [
    new Response("<html>Old snapshot</html>", { status: 409 }),
    new Response("<html>Unknown paper</html>", { status: 404 }),
    new Response("<html>Gateway error</html>", { status: 502 }),
    Response.json({ status: "available", reviews: [{ id: "broken" }] }),
  ];
  t.mock.method(globalThis, "fetch", async () => {
    if (responses.length) return responses.shift();
    throw new Error("Connection reset");
  });
  const metadata = { venue: "iclr", year: 2027, revision: "a" };
  for (const pattern of [/刷新页面/, /找不到这篇论文/, /暂时无法读取/, /暂时无法读取/, /暂时无法连接/]) {
    await assert.rejects(loadReviewText(metadata, "abc"), pattern);
  }
});

test("stalled review bodies time out for all callers and leave a fresh retry available", async t => {
  const deadlines = [];
  t.mock.method(AbortSignal, "timeout", ms => {
    assert.equal(ms, 60_000);
    const deadline = new AbortController();
    deadlines.push(deadline);
    return deadline.signal;
  });
  const result = { status: "available", paper_id: "abc", reviews: [{ sections: [] }] };
  const { promise: started, resolve: readingBody } = Promise.withResolvers();
  t.mock.method(globalThis, "fetch", async (_, { signal }) => deadlines.length > 1
    ? Response.json(result)
    : { ok: true, json: () => new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      readingBody();
    }) });
  const metadata = { venue: "iclr", year: 2027, revision: "test-timeout" };
  const pending = loadReviewText(metadata, "abc");
  assert.equal(loadReviewText(metadata, "abc"), pending);
  await started;
  deadlines[0].abort(new DOMException("Deadline exceeded", "TimeoutError"));
  await assert.rejects(pending, /审稿请求超时/);
  assert.deepEqual(await loadReviewText(metadata, "abc"), result);
  assert.equal(deadlines.length, 2);
});

test("distinct notes from the same anonymous reviewer remain accessible", () => {
  const notes = [{ id: "first", reviewer: "qBAk", rating: 2 },
    { id: "other", reviewer: "4eR9", rating: 2 }, { id: "second", reviewer: "qBAk", rating: 3 }];
  assert.deepEqual(notesForReviewer(notes, "qBAk").map(note => note.id), ["first", "second"]);
  assert.equal(notes.length, 3);
});

test("rating differences compare the OpenReview score rather than its description", () => {
  assert.equal(reviewRatingDiffers("4: Weak accept", 4), false);
  assert.equal(reviewRatingDiffers(" 4.0 ", 4), false);
  assert.equal(reviewRatingDiffers("3: Borderline", 4), true);
  assert.equal(reviewRatingDiffers("Unscored", 4), true);
  assert.equal(reviewRatingDiffers(null, 4), false);
  assert.equal(reviewRatingDiffers("4: Weak accept", null), false);
});

test("missing and unmatched aliases never borrow another review", () => {
  const notes = [{ id: "a", reviewer: null }, { id: "b", reviewer: "A" }];
  for (const alias of [null, undefined, "", "B"]) assert.deepEqual(notesForReviewer(notes, alias), []);
});

test("original scores and unmatched notes retain their own identities and ratings", () => {
  const scores = [{ reviewer: "A" }, { note_id: "official", reviewer: "B" }];
  const notes = [{ id: "alias", reviewer: "A", rating: 2 }, { id: "official", reviewer: "A", rating: 4 },
    { id: "unmatched", reviewer: "B", rating: 0 }, { id: "anonymous", reviewer: null, rating: 3 }];
  assert.deepEqual(matchReviewNotes(scores, notes), { byScore: [[notes[0]], [notes[1]]], unmatched: notes.slice(2) });
  assert.deepEqual(matchReviewNotes([], notes), { byScore: [], unmatched: notes });
});

test("shared aliases cannot attach one note to several snapshot scores", () => {
  const notes = [{ id: "alias", reviewer: "A" }];
  assert.deepEqual(matchReviewNotes([{ reviewer: "A" }, { reviewer: "A" }], notes),
    { byScore: [[], []], unmatched: notes });
});

test("archived scores use the public note ID even without reviewer aliases", () => {
  const notes = [{ id: "second", reviewer: null }, { id: "first", reviewer: "R" }, { id: "third", reviewer: "R" }];
  assert.deepEqual(notesForReviewer(notes, null, "second"), [notes[0]]);
  assert.deepEqual(notesForReviewer(notes, "R", "third"), [notes[2]]);
  assert.deepEqual(notesForReviewer(notes, "R", "missing"), []);
  assert.deepEqual(matchReviewNotes([{ note_id: "first" }, { note_id: "third" }], notes).unmatched, [notes[0]]);
  assert.deepEqual(matchReviewNotes([{ note_id: "first", reviewer: "R" }], notes).unmatched, [notes[0], notes[2]]);
});
