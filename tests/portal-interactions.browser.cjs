// Requires a running PaperReading server and Playwright with Chromium installed.
// Run one flow with: node --test --test-name-pattern=directory tests/portal-interactions.browser.cjs
// On node02, the cached package also works without a project install:
// npm exec --offline --package=playwright@1.45.0 -c 'NODE_PATH="$(dirname "$(dirname "$(command -v playwright)")")" node --test tests/portal-interactions.browser.cjs'
const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const { after, before, test } = require("node:test");
const { chromium } = require("playwright");

let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

async function openPage(t, path) {
  const page = await browser.newPage({
    baseURL: process.env.PAPERREADING_URL || "http://127.0.0.1:8000",
    viewport: { width: 1440, height: 900 },
  });
  t.after(() => page.close());
  await page.goto(path);
  return page;
}

test("directory search and evidence follow the selected edition", async t => {
  const page = await openPage(t, "/");
  const query = page.locator("#venue-search");
  const links = page.locator("tbody .edition-link:visible");
  const notes = page.locator("#statistics-sources li:visible strong");
  let requests = 0;
  page.on("request", req => { if (new URL(req.url()).pathname === "/catalog.json") requests++; });

  await query.fill("CVPR 2025");
  assert.equal(await links.count(), 1);
  assert.equal(await links.first().getAttribute("href"), "/cvpr/2025/");
  await page.locator("#open-statistics").click();
  await notes.first().waitFor();
  assert.deepEqual(await notes.allTextContents(), ["CVPR 2025"]);
  await query.fill("ＮＩＰＳ／２０２６年");
  assert.deepEqual(await notes.allTextContents(), ["NeurIPS 2026"]);

  await page.locator("#library-year").selectOption("2025");
  assert.equal(await links.count(), 0);
  assert.equal(await notes.count(), 0);
  await page.locator("#use-search-year").click();
  assert.deepEqual(await notes.allTextContents(), ["NeurIPS 2026"]);
  await page.goBack();
  await page.locator("#year-conflict").waitFor();
  await query.fill("CVPR 2025–2027");
  assert.deepEqual(await notes.allTextContents(), ["CVPR 2025"]);
  await page.locator("#library-year").selectOption("all");
  assert.deepEqual(await page.locator("thead [data-year]:visible").allTextContents(), ["2027", "2026", "2025"]);
  assert.equal(requests, 1);
});

test("library search combines editions and carries expansion evidence across the filters", async t => {
  const page = await openPage(t, "/search/?q=Video+Restoration&year=2026&expand=1");
  const results = page.locator("#paper-search-results li");
  await results.first().waitFor();
  const totals = await page.locator("#paper-search-status").innerText();
  assert.match(totals, /^找到/);
  assert.equal(await page.locator("#paper-search-form select[name=year]").inputValue(), "2026");
  assert.ok((await results.allTextContents()).every(text => text.includes("2026")));
  await page.locator("#paper-search-form select[name=venue]").selectOption("cvpr");
  await page.getByRole("button", { name: "搜索", exact: true }).click();
  await page.waitForURL("**/*venue=cvpr*");
  await results.first().waitFor();
  assert.ok((await results.locator("a").evaluateAll(links => links.map(link => link.pathname)))
    .every(route => route === "/cvpr/2026/"));
  await page.goBack();
  assert.equal(await page.locator("#paper-search-form select[name=venue]").inputValue(), "");
});

test("statistics panel follows Back and Forward while preserving the library filter", async t => {
  const page = await openPage(t, "/");
  const query = page.locator("#venue-search");
  const guide = page.locator("#statistics-guide");
  const evidence = guide.locator("#statistics-sources li:visible strong");

  await query.fill("CVPR 2025");
  await page.locator("#open-statistics").click();
  await guide.locator("#statistics-sources li:visible").first().waitFor();
  assert.deepEqual(await evidence.allTextContents(), ["CVPR 2025"]);
  await page.goBack();
  await page.locator("#statistics-guide:not([open])").waitFor();
  assert.equal(new URL(page.url()).hash, "");
  assert.equal(await query.inputValue(), "CVPR 2025");
  await page.goForward();
  await page.locator("#statistics-guide[open]").waitFor();
  assert.deepEqual(await evidence.allTextContents(), ["CVPR 2025"]);

  await guide.locator("summary").press("Enter");
  await page.locator("#statistics-guide:not([open])").waitFor();
  assert.equal(new URL(page.url()).hash, "");
  await page.goBack();
  await page.locator("#statistics-guide[open]").waitFor();
  await page.goForward();
  await page.locator("#statistics-guide:not([open])").waitFor();

  await page.goto("/#statistics-guide");
  await page.locator("#statistics-guide[open]").waitFor();
});

test("author search and filters survive Back and Forward across author changes", async t => {
  const page = await openPage(t, "/authors/");
  const { authors } = await (await page.request.get("/authors.json")).json();
  const first = authors.find(author => author.verifiedCount > 0);
  const second = authors.find(author => author.id !== first.id);
  const paper = first.papers.find(paper => paper.identity === "verified");
  const query = page.locator("#author-query");
  const year = page.locator("#author-year");
  const venue = page.locator("#author-venue");
  const identity = page.locator("#identity-filter");
  const unread = page.locator("#unread-only");
  const paperLink = page.locator("#author-papers h3 a").getByText(paper.title, { exact: true });
  const selectAuthor = name => page.locator("#author-list").getByText(name, { exact: true }).click();

  assert.equal(await page.locator(".author-main").isVisible(), false);
  await selectAuthor(first.name);
  await query.fill(paper.title);
  await query.press("Enter");
  await paperLink.first().waitFor();
  await query.fill("no-matching-paper-987654321");
  await query.press("Tab");
  assert.equal(await page.locator("#author-papers article").count(), 0);
  await page.goBack();
  await paperLink.first().waitFor();
  assert.equal(await query.inputValue(), paper.title);
  await page.goForward();
  await page.locator("#author-papers .empty-state").waitFor();
  assert.equal(await query.inputValue(), "no-matching-paper-987654321");

  await page.goBack();
  await year.selectOption(String(paper.year));
  await venue.selectOption(paper.venue);
  await identity.selectOption("all");
  await unread.check();
  await selectAuthor(second.name);
  assert.equal(await query.inputValue(), "");
  assert.equal(await year.inputValue(), "all");
  assert.equal(await venue.inputValue(), "all");
  assert.equal(await identity.inputValue(), "verified");
  assert.equal(await unread.isChecked(), false);

  await page.goBack();
  await paperLink.first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get("author"), first.id);
  assert.equal(await query.inputValue(), paper.title);
  assert.equal(await year.inputValue(), String(paper.year));
  assert.equal(await venue.inputValue(), paper.venue);
  assert.equal(await identity.inputValue(), "all");
  assert.equal(await unread.isChecked(), true);
  await page.goBack();
  assert.equal(await unread.isChecked(), false);
  await page.goForward();
  assert.equal(await unread.isChecked(), true);
  await page.goForward();
  assert.equal(new URL(page.url()).searchParams.get("author"), second.id);
  assert.equal(await query.inputValue(), "");
});

test("Daily Papers returns to the expanded list and the paper that was opened", async t => {
  const page = await openPage(t, "/");
  const papers = Array.from({ length: 37 }, (_, index) => ({
    key: `cvpr/2025/daily-${index + 1}`, title: `Daily paper ${index + 1}`,
    venue: "cvpr", label: "CVPR", year: 2025, date_type: "published",
  }));
  await page.route("**/daily-papers/feed.json", route => route.fulfill({ json: {
    through: "2026-11-30", days: [{ date: "2026-11-30", papers }, { date: "2026-11-29", papers: papers.slice(0, 3) }],
  } }));
  const paperUrl = "/cvpr/2025/?paper=daily-31";
  await page.route(url => url.pathname + url.search === paperUrl,
    route => route.fulfill({ contentType: "text/html", body: "<h1>Daily paper 31</h1>" }));
  await page.goto("/daily-papers/");
  const date = page.locator("#daily-date");
  const rows = page.locator("#daily-list li");
  const paperLink = rows.nth(30).locator("h2 a");

  await page.locator("#daily-more").click();
  assert.equal(await rows.count(), 37);
  await date.selectOption("2026-11-29");
  assert.equal(await rows.count(), 3);
  await page.goBack();
  await paperLink.waitFor();
  assert.equal(await date.inputValue(), "2026-11-30");
  await paperLink.scrollIntoViewIfNeeded();
  const before = await paperLink.boundingBox();
  await paperLink.click();
  await page.getByRole("heading", { name: "Daily paper 31" }).waitFor();
  await page.goBack();
  await paperLink.waitFor();
  assert.equal(await rows.count(), 37);
  assert.equal(await page.locator("a:focus").getAttribute("href"), paperUrl);
  const after = await paperLink.boundingBox();
  assert.ok(Math.abs(after.y - before.y) < 10);
});

test("a saved search applies its filters to Daily Papers and survives browser navigation", async t => {
  const page = await openPage(t, "/search/?q=Video+Restoration&venue=cvpr&year=2026&expand=1");
  const search = page.locator("#paper-search-form");
  await page.locator("#paper-search-results li").first().waitFor();
  await page.locator("#saved-topic-name").fill("视频复原");
  await page.locator("#save-topic").click();
  const id = await page.locator("#saved-topic").inputValue();
  assert.ok(id);
  await search.locator("[name=q]").fill("another query");
  await page.locator("#apply-topic").click();
  assert.equal(await search.locator("[name=q]").inputValue(), "Video Restoration");
  assert.equal(await search.locator("[name=venue]").inputValue(), "cvpr");
  assert.equal(await search.locator("[name=year]").inputValue(), "2026");
  assert.ok(await search.locator("[name=expand]").isChecked());
  const papers = [
    { key: "cvpr/2026/one", title: "Video Super-Resolution", venue: "cvpr", label: "CVPR", year: 2026, date_type: "published" },
    { key: "cvpr/2026/two", title: "Image Generation", venue: "cvpr", label: "CVPR", year: 2026, date_type: "published" },
  ];
  await page.route("**/daily-papers/feed.json", route => route.fulfill({ json: {
    through: "2026-12-10", days: [{ date: "2026-12-10", papers }, { date: "2026-12-09", papers: papers.slice(1) }],
  } }));
  await page.route("**/api/library-search?*", route => {
    const params = new URL(route.request().url()).searchParams;
    assert.equal(params.get("q"), "Video Restoration");
    assert.equal(params.get("venue"), "cvpr");
    assert.equal(params.get("year"), "2026");
    assert.equal(params.get("expand"), "1");
    return route.fulfill({ json: { keys: params.get("daily") === "2026-12-10" ? [papers[0].key] : [] } });
  });
  await page.goto("/daily-papers/");
  const filter = page.locator("#daily-topic");
  const rows = page.locator("#daily-list li");
  await rows.nth(1).waitFor();
  await filter.selectOption(id);
  await page.locator("#daily-count").getByText("1 篇").waitFor();
  assert.deepEqual(await rows.locator("h2 a").allTextContents(), [papers[0].title]);
  await page.locator("#daily-older").click();
  await page.getByText("这一天没有符合筛选条件的论文。").waitFor();
  await page.goBack();
  await page.locator("#daily-count").getByText("1 篇").waitFor();
  assert.equal(await filter.inputValue(), id);
  await page.goBack();
  await rows.nth(1).waitFor();
  assert.equal(await filter.inputValue(), "");
  await page.goForward();
  await page.locator("#daily-count").getByText("1 篇").waitFor();
  assert.equal(await filter.inputValue(), id);
});

test("queue export and import transfer papers, memberships and empty groups between browser contexts", async t => {
  const source = await openPage(t, "/reading-list/");
  await source.evaluate(async () => {
    const { paperReadingState, browserStorage } = await import("/author-assets/paper-reading-state.mjs");
    const reading = paperReadingState(browserStorage());
    const group = reading.createGroup("视频复原");
    reading.createGroup("空分组");
    reading.addPending("iclr/2027/backup", "Backup paper", "ICLR", 100, [group.id]);
  });
  const [download] = await Promise.all([
    source.waitForEvent("download"), source.locator("#export-reading").click(),
  ]);
  assert.equal(download.suggestedFilename(), "paperreading-reading-list.json");
  const buffer = await readFile(await download.path());
  const target = await openPage(t, "/reading-list/");
  const file = target.locator("#reading-backup-file");
  const upload = () => file.setInputFiles({ name: download.suggestedFilename(), mimeType: "application/json", buffer });
  await upload();
  await target.getByText("新增 1 篇待阅读及 2 个分组", { exact: false }).waitFor();
  const groups = target.locator("#reading-group");
  assert.deepEqual((await groups.locator("option").allTextContents()).slice(2), ["视频复原（1）", "空分组（0）"]);
  await groups.selectOption({ label: "视频复原（1）" });
  await target.getByRole("link", { name: "Backup paper" }).waitFor();
  await upload();
  await target.getByText("新增 0 篇待阅读及 0 个分组，合并 1 篇已有论文。").waitFor();
  assert.equal(await target.locator("#reading-list li").count(), 1);
});

test("queue group menu closes when keyboard focus leaves the popup", async t => {
  const page = await openPage(t, "/reading-list/");
  await page.evaluate(async () => {
    const { paperReadingState, browserStorage } = await import("/author-assets/paper-reading-state.mjs");
    const reading = paperReadingState(browserStorage());
    reading.createGroup("待复现");
    reading.addPending("cvpr/2025/menu-test", "Menu paper", "CVPR");
  });
  await page.reload();
  const trigger = page.getByRole("button", { name: "分组", exact: true });
  const menu = page.getByRole("group", { name: "添加到待阅读分组" });

  await trigger.press("Enter");
  await menu.waitFor();
  assert.equal(await menu.locator(":focus").innerText(), "待复现");
  await page.keyboard.press("Tab");
  assert.equal(await menu.locator(":focus").innerText(), "＋ 新建分组并加入");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab");
  await menu.waitFor({ state: "detached" });

  await trigger.press("Enter");
  await menu.waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await trigger.evaluate(button => button === document.activeElement), true);
});

test("returning from a queued paper restores keyboard focus and the filter", async t => {
  const page = await openPage(t, "/reading-list/");
  const { days } = await (await page.request.get("/daily-papers/feed.json")).json();
  const paper = days.find(day => day.papers.length).papers[0];
  const group = await page.evaluate(async paper => {
    const { paperReadingState, browserStorage } = await import("/author-assets/paper-reading-state.mjs");
    const reading = paperReadingState(browserStorage());
    const group = reading.createGroup("返回测试分组");
    reading.addPending("cvpr/2025/queue-neighbor", "Queue neighbor", "CVPR", 1, [group.id]);
    reading.addPending(paper.key, "Queue return test", paper.label, 2, [group.id]);
    return group.id;
  }, paper);
  await page.reload();
  const filter = page.locator("#reading-group");
  const query = page.locator("#reading-query");
  const paperLink = page.getByRole("link", { name: "Queue return test", exact: true });
  const neighbor = page.getByRole("link", { name: "Queue neighbor", exact: true });
  await filter.selectOption(group);
  await query.fill("Queue");
  await paperLink.press("Enter");
  await page.locator(".reader h1").waitFor();
  await page.goBack();
  await paperLink.waitFor();
  assert.equal(await paperLink.evaluate(link => link === document.activeElement), true);
  assert.equal(await filter.inputValue(), group);
  assert.equal(await query.inputValue(), "Queue");

  await paperLink.press("Enter");
  await page.getByRole("button", { name: "标为已读", exact: true }).click();
  await page.goBack();
  await neighbor.waitFor();
  assert.equal(await paperLink.count(), 0);
  assert.equal(await neighbor.evaluate(link => link === document.activeElement), true);
  assert.equal(await filter.inputValue(), group);
});

test("queue undo stays in view and restores the paper's position and groups", async t => {
  const page = await openPage(t, "/reading-list/");
  const group = await page.evaluate(async () => {
    const { paperReadingState, browserStorage } = await import("/author-assets/paper-reading-state.mjs");
    const state = paperReadingState(browserStorage());
    const a = state.createGroup("待复现"), b = state.createGroup("视频超分");
    for (let i = 1; i <= 40; i++) {
      state.addPending("cvpr/2025/check-" + i, "Queue paper " + i, "CVPR", i, i === 1 ? [a.id, b.id] : []);
    }
    return a.id;
  });
  await page.reload();
  const rows = page.locator("#reading-list li");
  const lastPaper = page.locator('[data-paper-key="cvpr/2025/check-1"]');
  await lastPaper.locator('[data-reading-action="read"]').click();
  assert.equal(await rows.count(), 39);
  const box = await page.locator("#reading-feedback").boundingBox();
  assert.ok(await page.evaluate(() => scrollY > 0));
  assert.ok(box && box.y >= 0 && box.y + box.height <= page.viewportSize().height);
  await page.locator("#undo-reading").click();
  assert.equal(await rows.last().getAttribute("data-paper-key"), "cvpr/2025/check-1");
  await page.locator("#reading-group").selectOption(group);
  await lastPaper.locator('[data-reading-action="ungroup"]').click();
  assert.equal(await rows.count(), 0);
  await page.locator("#undo-reading").click();
  assert.equal(await rows.count(), 1);
  assert.equal(await lastPaper.locator(".reading-group-names").innerText(), "待复现 · 视频超分");
});

test("author filters, expanded results and reading position survive a round trip to a paper", async t => {
  const page = await openPage(t, "/authors/");
  await page.locator("#author-content").waitFor();
  assert.ok(!await page.locator(".author-main").isVisible());
  await page.locator("#author-list button").filter({ hasText: "王鑫涛" }).click();
  const rows = page.locator("#author-papers article");
  const query = page.locator("#author-query");
  await query.fill("video");
  await page.locator("#author-year").selectOption("2025");
  await page.goBack();
  assert.equal(await query.inputValue(), "video");
  assert.equal(await page.locator("#author-year").inputValue(), "all");
  await page.reload();
  await rows.first().waitFor();
  assert.equal(await query.inputValue(), "video");
  await query.fill("");
  await page.locator("#identity-filter").selectOption("all");
  await page.locator("#load-more").click();
  const count = await rows.count();
  const card = rows.nth(30);
  const key = await card.getAttribute("data-paper-key");
  const link = card.locator("h3 a");
  assert.equal(await link.getAttribute("target"), null);
  await link.scrollIntoViewIfNeeded();
  const before = await card.boundingBox();
  await link.click();
  await page.waitForURL("**/?paper=*");
  await page.goBack();
  await card.waitFor();
  assert.equal(await rows.count(), count);
  assert.equal(await page.locator("#identity-filter").inputValue(), "all");
  assert.equal(await card.getAttribute("data-paper-key"), key);
  assert.ok(Math.abs((await card.boundingBox()).y - before.y) < 16);
});

test("author bulk read explains the scope and preserves queued papers on cancel", async t => {
  const page = await openPage(t, "/authors/?author=xintao-wang");
  const rows = page.locator("#author-papers article");
  const pending = rows.first().locator('[data-reading-action="pending"]');
  await pending.click();
  const bulk = page.locator("#mark-visible-read");
  const total = Number((await bulk.innerText()).match(/\d+/)[0]);
  const beyondPage = total - await rows.count();
  let question;
  page.once("dialog", dialog => { question = dialog.message(); return dialog.dismiss(); });
  await bulk.click();
  assert.ok(question.includes(`当前筛选的 ${total} 条`));
  assert.ok(question.includes(`${beyondPage} 条尚未展开`));
  assert.ok(question.includes("1 条也会从待阅读"));
  assert.equal(await pending.getAttribute("aria-pressed"), "true");
  const query = page.locator("#author-query");
  await query.fill("diffusion");
  await page.locator("#unread-only").check();
  const matching = await rows.count();
  assert.ok(matching > 1 && matching < total);
  page.once("dialog", dialog => dialog.accept());
  await bulk.click();
  assert.equal(await rows.count(), 0);
  await query.fill("");
  assert.match(await bulk.innerText(), new RegExp(`将 ${total - matching} 条`));
});

test("author bylines expand to all names and stay open after a reading action", async t => {
  const page = await openPage(t, "/authors/?author=radu-timofte");
  const card = page.locator("#author-papers article").filter({ has: page.locator(".author-byline") }).first();
  const summary = card.locator("summary");
  const line = card.locator(".paper-authors");
  const count = Number((await summary.innerText()).match(/\d+/)[0]);
  assert.ok(count > 20);
  assert.equal(await line.isVisible(), false);
  await summary.click();
  assert.equal((await line.innerText()).split(" · ").length, count);
  assert.equal(await line.locator("strong").innerText(), "Radu Timofte");
  await card.locator('[data-reading-action="pending"]').click();
  assert.ok(await line.isVisible());
});

test("author paper cards show published keywords only when available", async t => {
  const page = await openPage(t, "/authors/");
  const response = await page.request.get("/authors.json");
  const { authors } = await response.json();
  const author = authors.find(item => {
    const papers = item.papers.filter(p => p.identity === "verified").slice(0, 30);
    return papers.some(p => p.keywords?.length) && papers.some(p => !p.keywords?.length);
  });
  assert.ok(author);
  const papers = author.papers.filter(p => p.identity === "verified").slice(0, 30);
  const withKeywords = papers.find(p => p.keywords?.length);
  const withoutKeywords = papers.find(p => !p.keywords?.length);
  await page.goto(`/authors/?author=${encodeURIComponent(author.id)}`);
  const card = paper => page.locator(`#author-papers [data-paper-key="${paper.key}"]`);
  const tags = card(withKeywords).getByRole("group", { name: "论文关键词" });
  await tags.waitFor();
  assert.deepEqual(await tags.locator("span").allTextContents(), withKeywords.keywords);
  await card(withoutKeywords).waitFor();
  assert.equal(await card(withoutKeywords).getByRole("group", { name: "论文关键词" }).count(), 0);
});

test("paper reader shows source-labelled IEEE affiliations, citations and open text", async t => {
  const page = await openPage(t, "/tcsvt/2026/?paper=00014656160787d14cb4ded8");
  await page.getByText("IEEE Xplore 论文引用", { exact: true }).waitFor();
  assert.match(await page.getByText("IEEE Xplore 论文引用", { exact: true }).locator("..").innerText(), /\d{4}-\d{2}-\d{2} 快照/);
  await page.getByText("作者单位与 ORCID", { exact: true }).click();
  await page.getByText(/Nagoya University/).first().waitFor();
  assert.equal(await page.getByRole("link", { name: "ORCID 0009-0005-0654-4281 ↗" }).getAttribute("href"),
    "https://orcid.org/0009-0005-0654-4281");
  assert.equal(await page.getByRole("link", { name: "IEEE 开放全文入口 ↗" }).getAttribute("href"),
    "https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=11187310");
});

test("official program topics are visible without inventing author keywords", async t => {
  const page = await openPage(t, "/neurips/2026/?paper=swVrjlNX4Q");
  const topics = page.getByText("官方日程主题", { exact: true }).locator("..");
  await topics.waitFor();
  assert.match(await topics.innerText(), /General Machine Learning › Representation Learning/);
  assert.equal(await topics.getByRole("link", { name: "来源 ↗" }).getAttribute("href"),
    "https://neurips.cc/virtual/2026/poster/149098");
  assert.equal(await page.locator(".iclr-keywords").count(), 0);
});

test("author cards show official topics separately and link to the library detail", async t => {
  const page = await openPage(t, "/authors/?author=jian-sun-xjtu");
  const card = page.locator('#author-papers [data-paper-key="neurips/2026/swVrjlNX4Q"]');
  const topics = card.locator(".author-program-topics");
  await topics.waitFor();
  assert.match(await topics.innerText(), /官方日程主题 · General Machine Learning › Representation Learning/);
  assert.equal(await topics.getByRole("link", { name: "来源 ↗" }).getAttribute("href"),
    "https://neurips.cc/virtual/2026/poster/149098");
  assert.equal(await card.getByRole("group", { name: "论文关键词" }).count(), 0);
  await card.getByRole("link", { name: "站内详情" }).click();
  await page.waitForURL("**/neurips/2026/?paper=swVrjlNX4Q");
  await page.getByText("官方日程主题", { exact: true }).waitFor();
});

test("Crossref citations keep their source and references load with in-library DOI links", async t => {
  const page = await openPage(t, "/pr/2025/?paper=01b73df1868d02419a139b85");
  await page.getByText("Crossref 引用", { exact: true }).waitFor();
  await page.getByText("Crossref 作者单位与 ORCID", { exact: true }).click();
  await page.getByRole("link", { name: /^ORCID / }).first().waitFor();
  await page.getByText("基金信息 · Crossref", { exact: true }).click();
  const references = page.locator("details").filter({ hasText: "参考文献 · Crossref 已登记" });
  await references.locator("summary").click();
  const link = references.getByRole("link", { name: "站内详情" }).first();
  await link.waitFor();
  assert.equal(await link.getAttribute("href"), "/pr/2025/?paper=95bcb472d21de934017bdd1b");
  assert.match(await references.innerText(), /可能不是完整书目/);
});

test("ECCV publication details and ICASSP session themes retain their official sources", async t => {
  const page = await openPage(t, "/eccv/2026/?paper=00a5b37f72feef6ab729c387");
  const publication = page.getByText("正式出版", { exact: true }).locator("..");
  await publication.waitFor();
  assert.match(await publication.innerText(), /2026-09-11 · LNCS 第 17060 卷/);
  await page.getByText("作者单位与 ORCID", { exact: true }).click();
  await page.getByText(/MPI for Informatics/).first().waitFor();
  await page.goto("/icassp/2026/?paper=6e9e4baa7163b7a90f10a184");
  const topics = page.getByText("官方日程主题", { exact: true }).locator("..");
  await topics.waitFor();
  assert.match(await topics.innerText(), /Anomaly Signal Identification with Foundation Models/);
  assert.equal(await topics.getByRole("link", { name: "来源 ↗" }).getAttribute("href"),
    "https://www.cmsworkshops.com/ICASSP2026/view_session.php?SessionID=1423");
});

test("edition list, topic union and score selection use the same history", async t => {
  const page = await openPage(t, "/iclr/2027/");
  const tabs = page.getByRole("navigation", { name: "论文视图" });
  await page.locator(".iclr-paper-item").first().waitFor();
  assert.equal(await page.locator(".iclr-topic-card").count(), 0);
  assert.equal(await page.getByText("Ask ChatGPT", { exact: true }).count(), 0);
  await tabs.getByText("主题分析").click();
  await page.selectOption("[name=topic-mode]", "any");
  const lookup = page.getByRole("searchbox", { name: "搜索候选主题" });
  const count = tabs.locator("span");
  const add = async query => {
    await lookup.fill(query);
    const top = page.locator(".iclr-topic-card .iclr-topic-filters button").first();
    await top.waitFor();
    await top.click();
    await page.waitForFunction(() => /\d/.test(document.querySelector(".edition-tabs span").textContent));
    return Number((await count.textContent()).replaceAll(",", ""));
  };
  const initial = await add("Video Restoration");
  assert.ok(initial > 0);
  const union = await add("视频超分");
  assert.ok(union > initial);
  await page.selectOption("[name=topic-mode]", "all");
  await page.waitForFunction(n => Number(document.querySelector(".edition-tabs span").textContent) < n, initial);
  await page.goBack();
  await page.waitForFunction(n => Number(document.querySelector(".edition-tabs span").textContent) === n, union);
  await tabs.getByText("评分分布").click();
  await page.locator(".iclr-bin:not([title*='· 0 篇'])").first().click();
  await page.locator(".iclr-paper-item").first().waitFor();
  await page.goBack();
  await page.locator(".iclr-histogram").waitFor();
  await tabs.getByText("收录统计").click();
  await page.locator(".iclr-metrics").waitFor();
});

test("global result cards combine facets, preserve groups and hide read across all pages", async t => {
  const page = await openPage(t, "/search/?area=video-restoration&method=diffusion&presentation=Oral,Highlight");
  const first = page.locator("#paper-search-results li").first();
  await first.locator(".search-abstract").waitFor();
  const total = async () => Number((await page.locator("#paper-search-status").innerText()).replace(/\D/g, ""));
  const before = await total();
  const key = await first.getAttribute("data-paper-key");
  assert.match(await first.locator(".paper-meta").innerText(), /Highlight|Oral/);
  assert.match(await first.locator(".search-details").innerText(), /规则匹配/);
  await page.locator("#save-topic").click();
  await page.locator("#clear-search").click();
  await page.locator("#apply-topic").click();
  assert.equal(await page.locator("[name=method]").inputValue(), "diffusion");
  await first.getByText("分组", { exact: true }).click();
  page.once("dialog", dialog => dialog.accept("待复现"));
  await page.getByText("＋ 新建分组并加入").click();
  await first.getByText("✓ 待阅读").waitFor();
  await first.getByText("标为已读").click();
  await page.locator("#hide-read").check();
  await first.waitFor();
  assert.equal(await total(), before - 1);
  assert.equal(await page.locator(`[data-paper-key="${key}"]`).count(), 0);
  await page.locator("#hide-read").uncheck();
  await first.getByText("✓ 已阅读").click();
  await first.getByText("分组", { exact: true }).click();
  await page.getByText("✓ 待复现").waitFor();
});

test("author discovery and aggregate feed filter verified papers without duplicate coauthors", async t => {
  const page = await openPage(t, "/authors/");
  await page.fill("#author-find", "Chao Dong");
  assert.equal(await page.locator("#author-list button").count(), 1);
  await page.fill("#author-find", "");
  await page.selectOption("#author-group", "affiliation");
  assert.ok(await page.locator("#author-list .directory-group").count() > 1);
  await page.click("#author-feed");
  const authors = (await (await page.request.get("/authors.json")).json()).authors;
  const keys = new Set(authors.flatMap(a => a.papers.filter(p => p.identity === "verified").map(p => p.key)));
  assert.equal(parseInt(await page.innerText("#paper-count")), keys.size);
  await page.selectOption("#author-recognition", "Oral");
  const cards = page.locator("#author-papers article");
  assert.ok(await cards.count() > 0);
  assert.ok((await cards.locator(".paper-meta").allTextContents()).every(text => text.includes("Oral")));
  await page.goBack();
  assert.equal(await page.inputValue("#author-recognition"), "all");
});

test("global search primary evidence, history, favorites and backup restore", async t => {
  const page = await openPage(t, "/search/?area=video-restoration");
  const status = page.locator("#paper-search-status");
  await status.filter({ hasText: "找到" }).waitFor();
  const count = await status.innerText();
  await page.selectOption("[name=evidence]", "primary");
  await page.selectOption("[name=sort]", "venue");
  await status.filter({ hasText: "找到" }).waitFor();
  assert.notEqual(await status.innerText(), count);
  const row = page.locator("#paper-search-results li").first();
  const key = await row.getAttribute("data-paper-key");
  await row.locator("[data-reading-action=favorite]").click();
  await row.locator("[data-reading-action=read]").click();
  await page.goto("/history/");
  assert.equal(await page.locator("#history-papers li").first().getAttribute("data-paper-key"), key);
  await page.locator(".personal-backup summary").click();
  const [download] = await Promise.all([page.waitForEvent("download"), page.click("#backup-save")]);
  const buffer = await readFile(await download.path());
  await page.getByText("撤销已读").click();
  assert.equal(await page.locator("#history-papers li").count(), 0);
  await page.click("#history-favorites");
  await page.locator("#history-papers li").first().waitFor();
  assert.equal(await page.locator("#history-papers li").count(), 1);
  page.once("dialog", dialog => dialog.accept());
  await page.setInputFiles("#backup-file", { name: "restore.json", mimeType: "application/json", buffer });
  await page.locator("#backup-status").filter({ hasText: "已恢复" }).waitFor();
  await page.click("#history-read");
  await page.locator("#history-papers li").first().waitFor();
  assert.equal(await page.locator("#history-papers li").count(), 1);
});

test("Daily Papers date range and followed author filter keep their URL state", async t => {
  const page = await openPage(t, "/");
  const make = key => ({ key, venue: "cvpr", year: 2026, label: "CVPR", title: key, date_type: "issued" });
  const a = make("cvpr/2026/a"), b = make("cvpr/2026/b");
  await page.route("**/authors.json", r => r.fulfill({ json: { authors: [{ id: "x", papers: [{ ...a, identity: "verified" }] }] } }));
  await page.route("**/daily-papers/feed.json", r => r.fulfill({ json: {
    through: "2026-12-10", days: [{ date: "2026-12-10", papers: [b] }, { date: "2026-12-05", papers: [a] }],
    added: [{ date: "2026-12-10", papers: [{ ...a, date_type: "added" }] }],
  } }));
  await page.goto("/daily-papers/");
  await page.selectOption("#daily-range", "7");
  assert.equal(await page.locator("#daily-list li").count(), 2);
  await page.check("#daily-followed");
  assert.equal(await page.locator("#daily-list li").count(), 1);
  await page.selectOption("#daily-basis", "added");
  await page.locator("#daily-list").getByText(/首次入库/).waitFor();
  await page.goBack();
  assert.equal(await page.inputValue("#daily-basis"), "");
  assert.equal(await page.isChecked("#daily-followed"), true);
  await page.selectOption("#daily-range", "custom");
  await page.fill("#daily-from", "2026-12-06");
  assert.equal(await page.locator("#daily-list li").count(), 0);
});
