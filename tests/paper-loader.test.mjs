import test from "node:test";
import assert from "node:assert/strict";
import { loadPaperDetails, loadPaperPreviews, loadWordCloud, searchPapers } from "../web/src/content/dashboard/paper-loader.mjs";

const metadata = { year: 2027, revision: "test-snapshot" };

test("paper previews batch visible IDs and distinguish empty from missing abstracts", async t => {
  const result = { revision: metadata.revision, keywords: { a: "Vision", b: "" },
    abstracts: { a: "Original abstract.", b: "" } };
  t.mock.method(globalThis, "fetch", async url => {
    const request = new URL(url, "http://localhost");
    assert.equal(request.pathname, "/api/paper-previews");
    assert.equal(request.searchParams.get("ids"), "a,b");
    assert.equal(request.searchParams.get("conference"), "cvpr");
    return new Response(JSON.stringify(result));
  });
  assert.deepEqual(await loadPaperPreviews({ ...metadata, venue: "cvpr" }, ["a", "b"]), result);
  t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({ ...result, abstracts: { a: "Original abstract." } })));
  await assert.rejects(loadPaperPreviews(metadata, ["a", "b"]), /不一致/);
});

test("author queries combine with title and keyword queries", async t => {
  t.mock.method(globalThis, "fetch", async url => {
    const params = new URL(url, "http://localhost").searchParams;
    assert.equal(params.get("authors"), "Alice Zhang");
    assert.equal(params.get("q"), "image");
    assert.equal(params.get("keywords"), "diff");
    assert.equal(params.get("keyword_scope"), "title");
    return new Response(JSON.stringify({ revision: metadata.revision, ids: ["paper-a"] }));
  });
  assert.deepEqual([...await searchPapers(metadata, "image", undefined, "diff", "title", "  Alice Zhang  ")], ["paper-a"]);
});

test("missing author data is not presented as an empty search result", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response("{}", { status: 422 }));
  await assert.rejects(searchPapers(metadata, "", undefined, "", "both", "Alice"), /未提供作者信息/);
});

test("fuzzy search includes abstracts by default and respects explicit scope", async t => {
  const scopes = [];
  t.mock.method(globalThis, "fetch", async url => {
    const params = new URL(url, "http://localhost").searchParams;
    assert.equal(params.get("keywords"), "diff");
    scopes.push(params.get("keyword_scope"));
    return new Response(JSON.stringify({ revision: metadata.revision, ids: [] }));
  });
  await searchPapers(metadata, "", undefined, "diff");
  await searchPapers(metadata, "", undefined, "diff", "keywords");
  await searchPapers(metadata, "", undefined, "diff", "title");
  await searchPapers(metadata, "", undefined, "diff", "abstract");
  await searchPapers(metadata, "", undefined, "diff", "both");
  assert.deepEqual(scopes, ["all", "keywords", "title", "abstract", "both"]);
});

test("fuzzy exclusion uses the shared scope even without an inclusion query", async t => {
  t.mock.method(globalThis, "fetch", async url => {
    const params = new URL(url, "http://localhost").searchParams;
    assert.equal(params.get("exclude"), "diffusion");
    assert.equal(params.get("keyword_scope"), "abstract");
    assert.equal(params.has("keywords"), false);
    return new Response(JSON.stringify({ revision: metadata.revision, ids: ["paper-b"] }));
  });
  const ids = await searchPapers(metadata, "", undefined, "", "abstract", "", [], "all", " diffusion ");
  assert.deepEqual([...ids], ["paper-b"]);
});

test("malformed search responses are errors, not empty results", async t => {
  for (const ids of [undefined, null, "paper-a", {}, [12], [null], [""]]) {
    t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({ revision: metadata.revision, ids })));
    await assert.rejects(searchPapers(metadata, "image"), /格式异常/);
    t.mock.restoreAll();
  }
});

test("genuine empty results and paper IDs remain valid", async t => {
  for (const ids of [[], ["paper-a", "paper-b"]]) {
    t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({ revision: metadata.revision, ids })));
    assert.deepEqual([...await searchPapers(metadata, "image")], ids);
    t.mock.restoreAll();
  }
});

test("search rejects a different snapshot and preserves cancellation", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({ revision: "other", ids: [] })));
  await assert.rejects(searchPapers(metadata, "image"), /版本不一致/);
  t.mock.restoreAll();
  const controller = new AbortController();
  controller.abort();
  t.mock.method(globalThis, "fetch", async (url, { signal }) => {
    assert.equal(signal.reason, controller.signal.reason);
    signal.throwIfAborted();
  });
  await assert.rejects(searchPapers(metadata, "image", controller.signal), { name: "AbortError" });
});

test("detail requests time out while reading the body and can be retried", async t => {
  const deadlines = [];
  t.mock.method(AbortSignal, "timeout", ms => {
    assert.equal(ms, 30_000);
    const deadline = new AbortController();
    deadlines.push(deadline);
    return deadline.signal;
  });
  const { promise: bodyStarted, resolve: readingBody } = Promise.withResolvers();
  const detail = { id: "a", abstract: "Complete paper abstract." };
  t.mock.method(globalThis, "fetch", async (_, { signal }) => {
    if (deadlines.length > 1) return Response.json({ revision: metadata.revision, detail });
    return {
      ok: true,
      json: () => new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason), { once: true });
        readingBody();
      }),
    };
  });
  const edition = { ...metadata, detailBase: "/test-stalled-detail/" };
  const paper = { id: "a", detail_chunk: 1 };
  const pending = loadPaperDetails(edition, paper);
  await bodyStarted;
  deadlines[0].abort(new DOMException("Deadline exceeded", "TimeoutError"));
  await assert.rejects(pending, /请求超时/);
  assert.deepEqual(await loadPaperDetails(edition, paper), detail);
  assert.equal(deadlines.length, 2);
});

test("paper detail sends only the requested paper and preserves static and old-revision fallback", async t => {
  const edition = { ...metadata, venue: "cvpr", detailBase: "/test-detail-fallback/" };
  const paper = { id: "paper-1", detail_chunk: "09" };
  const detail = { id: paper.id, abstract: "Complete paper abstract." };
  t.mock.method(globalThis, "fetch", async url => {
    const request = new URL(url, "http://localhost");
    if (request.pathname === "/api/paper-detail") {
      assert.deepEqual(Object.fromEntries(request.searchParams), {
        conference: "cvpr", year: "2027", revision: edition.revision, paper_id: paper.id,
      });
      return new Response("", { status: 409 });
    }
    assert.equal(request.pathname, "/test-detail-fallback/09.json");
    return Response.json({ [paper.id]: detail });
  });
  assert.deepEqual(await loadPaperDetails(edition, paper), detail);
  t.mock.method(globalThis, "fetch", async () => Response.json({ revision: "other", detail }));
  await assert.rejects(loadPaperDetails(edition, paper), /不一致/);
});

test("topic selections travel with existing author, text and keyword queries", async t => {
  t.mock.method(globalThis, "fetch", async url => {
    const params = new URL(url, "http://localhost").searchParams;
    assert.deepEqual(JSON.parse(params.get("topics")), ["video super resolution", "diffusion"]);
    assert.equal(params.get("topic_mode"), "any");
    assert.equal(params.get("authors"), "Alice");
    return new Response(JSON.stringify({ revision: metadata.revision, ids: ["paper-a"] }));
  });
  assert.deepEqual([...await searchPapers(metadata, "image", undefined, "restor", "all", "Alice", ["video super resolution", "diffusion"], "any")], ["paper-a"]);
});

test("wordcloud requests include all filtered IDs and reject stale or malformed results", async t => {
  const result = { revision: metadata.revision, paper_count: 2, keyword_papers: 1, missing_keywords: 1, extracted_papers: 1, topic_count: 1,
    words: [{ key: "diffusion", label: "Diffusion", count: 1, percentage: 50 }] };
  t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "/api/wordcloud");
    assert.equal(options.method, "POST");
    assert.deepEqual(JSON.parse(options.body), { year: 2027, revision: metadata.revision, ids: ["a", "b"] });
    return new Response(JSON.stringify(result));
  });
  assert.deepEqual(await loadWordCloud(metadata, ["a", "b"]), result);
  for (const invalid of [{ ...result, revision: "other" }, { ...result, paper_count: 1 }, { ...result, extracted_papers: 2 },
    { ...result, words: [{ key: "diffusion", label: "Diffusion", count: 3, percentage: 150 }] }]) {
    t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify(invalid)));
    await assert.rejects(loadWordCloud(metadata, ["a", "b"]), /不一致/);
  }
});

test("keyword ranking requests and validates the requested page", async t => {
  const page = { offset: 2, limit: 2 };
  const result = { revision: metadata.revision, offset: 2, paper_count: 1, keyword_papers: 1,
    missing_keywords: 0, topic_count: 3, words: [{ key: "vision", label: "Vision", count: 1, percentage: 100 }] };
  t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.deepEqual(JSON.parse(options.body), { year: 2027, revision: metadata.revision, ids: ["a"], ...page });
    return new Response(JSON.stringify(result));
  });
  assert.deepEqual(await loadWordCloud(metadata, ["a"], undefined, page), result);
  t.mock.method(globalThis, "fetch", async () => new Response(JSON.stringify({ ...result, offset: 0 })));
  await assert.rejects(loadWordCloud(metadata, ["a"], undefined, page), /不一致/);
});

test("whole-snapshot wordcloud uses a short request and validates the paper count", async t => {
  const result = { revision: metadata.revision, paper_count: 2, keyword_papers: 2, missing_keywords: 0,
    topic_count: 1, words: [{ key: "vision", label: "Vision", count: 2, percentage: 100 }] };
  t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.deepEqual(JSON.parse(options.body), { year: 2027, revision: metadata.revision, ids: null });
    return new Response(JSON.stringify(result));
  });
  assert.deepEqual(await loadWordCloud(metadata, null, undefined, { paperCount: 2 }), result);
  await assert.rejects(loadWordCloud(metadata, null, undefined, { paperCount: 1 }), /不一致/);
});
