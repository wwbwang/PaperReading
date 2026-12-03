"""Read public review notes inside the existing browser, without exporting credentials."""

import asyncio
import json
from urllib.parse import urlsplit

from websockets.exceptions import WebSocketException

from scripts import browser_session
from scripts.openreview_tracks import REVIEW_VENUES, review_tracks


class BrowserReviewError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


async def fetch_page(target, year, paper_id, offset, venue="iclr"):
    return await fetch_public_page(target, year, {"forum": paper_id, "offset": offset, "limit": 1000}, paper_id, venue)


async def fetch_submission_page(target, year, offset, limit, venue="iclr", track="Conference"):
    return await fetch_public_page(target, year, {
        "invitation": f"{REVIEW_VENUES[venue]}/{year}/{track}/-/Submission", "details": "directReplies",
        "offset": offset, "limit": limit, "sort": "number:asc",
    }, venue=venue, track=track)


async def fetch_public_page(target, year, query, paper_id=None, venue="iclr", *, track=None):
    # Filter before data leaves Chrome, including field-level reader restrictions.
    expression = """(async () => {
      if (location.pathname === '/login') return {status: 'login_required'};
      const [domain, params, forum, tracks] = ARGS;
      try {
        const query = new URLSearchParams({...params, count: true});
        const response = await fetch('https://api2.openreview.net/notes?' + query, {
          credentials: 'include', headers: {Accept: 'application/json'}, signal: AbortSignal.timeout(25000)
        });
        if (response.status === 429) return {status: 'rate_limited'};
        if (response.status === 401) return {status: 'login_required'};
        if (response.status === 403) {
          if (!(response.headers.get('content-type') || '').includes('application/json'))
            return {status: 'verification_required'};
          const error = await response.json();
          return {status: ['ChallengeRequiredError', 'HumanVerificationRequiredError'].includes(error.name)
            ? 'verification_required' : 'access_denied'};
        }
        if (!response.ok) return {status: 'unavailable'};
        if (!(response.headers.get('content-type') || '').includes('application/json'))
          return {status: 'verification_required'};
        const data = await response.json();
        if (!Array.isArray(data.notes) || !Number.isInteger(data.count) || data.count < 0)
          return {status: 'invalid_response'};
        const publicNote = n => n.readers?.includes('everyone') && !n.nonreaders?.length;
        const publicField = v => !v?.nonreaders?.length && (!v?.readers || v.readers.includes('everyone'));
        const reviews = (items, id) => items.filter(n => n.forum === id && !n.ddate &&
          publicNote(n) && n.invitations?.some(i =>
            tracks.some(track => i.startsWith(domain + '/' + track + '/') &&
              /^(?:Paper|Submission)[0-9]+[/]-[/](?:Official_Review|Review)$/.test(i.slice((domain + '/' + track + '/').length)))))
          .map(n => ({id:n.id, forum:n.forum, readers:n.readers, invitations:n.invitations,
            signatures:n.signatures, mdate:n.mdate, content:Object.fromEntries(
              Object.entries(n.content || {}).filter(([, v]) => publicField(v)))}));
        if (forum) {
          const visible = data.notes.some(n => n.id === forum && !n.ddate && publicNote(n) &&
            n.invitations?.some(i => tracks.some(t => i.startsWith(domain + '/' + t + '/'))));
          return {status: 'ok', notes: reviews(data.notes, forum), visible, count: data.count, received: data.notes.length};
        }
        const submissions = data.notes.filter(n => !n.ddate && publicNote(n) &&
          n.invitations?.includes(params.invitation));
        if (submissions.some(n => !Array.isArray(n.details?.directReplies))) return {status:'invalid_response'};
        const papers = submissions.map(n => {
          const paper = {id:n.id, notes:reviews(n.details.directReplies, n.id)};
          for (const field of ['title', 'abstract']) {
            const item = n.content?.[field];
            if (typeof item?.value === 'string' && publicField(item))
              paper[field] = item.value;
          }
          return paper;
        });
        return {status:'ok', papers, count:data.count, received:data.notes.length};
      } catch { return {status: 'unavailable'}; }
    })()""".replace("ARGS", json.dumps([
        f"{REVIEW_VENUES[venue]}/{year}", query, paper_id,
        (track,) if track else review_tracks(venue, year),
    ]))
    result = await browser_session.command("Runtime.evaluate", {
        "expression": expression, "returnByValue": True, "awaitPromise": True,
    }, target)
    if result.get("exceptionDetails"):
        raise BrowserReviewError("unavailable", "浏览器未能读取公开评审接口。")
    return result.get("result", {}).get("value", {})


async def task_target(year, paper_id=None, venue="iclr"):
    state = browser_session.read_state()
    if not browser_session.alive(state) or state.get("phase") != "ready":
        raise BrowserReviewError("browser_unavailable", "当前机器的持久浏览器未运行，请先启动浏览器。")
    targets = (await browser_session.command("Target.getTargets"))["targetInfos"]
    # Never inspect or navigate the user's login tab. Reuse a task forum/challenge tab.
    target = next((t["targetId"] for t in targets if t["type"] == "page"
                   and urlsplit(t["url"]).hostname == "openreview.net"
                   and (urlsplit(t["url"]).path in ("/forum", "/challenge")
                        or t["url"] == f"https://openreview.net/group?id={REVIEW_VENUES[venue]}/{year}/Conference")), None)
    if target is None:
        target = (await browser_session.command("Target.createTarget", {
            "url": (f"https://openreview.net/forum?id={paper_id}" if paper_id
                    else f"https://openreview.net/group?id={REVIEW_VENUES[venue]}/{year}/Conference"),
        }))["targetId"]
        # Let normal navigation settle; never click or automate a verification challenge.
        await asyncio.sleep(2)
    return target


def check_status(page):
    status = page.get("status", "invalid_response")
    if status == "verification_required":
        raise BrowserReviewError(status, "OpenReview 仍要求浏览器验证。如果验证成功后又回到 Verify，无需反复点击，可稍后再试。")
    if status == "login_required":
        raise BrowserReviewError(status, "OpenReview 要求登录。请在本机私有浏览器登录后重试。")
    if status == "rate_limited":
        raise BrowserReviewError(status, "OpenReview 正在限流，请稍后重试。")
    if status == "access_denied":
        raise BrowserReviewError(status, "OpenReview 拒绝读取公开评审，当前未取得正文。")
    if status != "ok":
        raise BrowserReviewError(status, "浏览器暂时无法读取 OpenReview 的公开评审接口。")


async def collect(year, paper_id, venue="iclr"):
    target = await task_target(year, paper_id, venue)
    pages, offset, count, seen = [], 0, None, set()
    for _ in range(100):
        page = await fetch_page(target, year, paper_id, offset, venue)
        check_status(page)
        ids = {note["id"] for note in page["notes"] if isinstance(note.get("id"), str) and note["id"]}
        if ((count is not None and page["count"] != count) or offset + page["received"] > page["count"]
                or len(ids) != len(page["notes"]) or seen.intersection(ids)):
            break
        count = page["count"]
        seen.update(ids)
        pages.append(page)
        offset += page["received"]
        if offset == count:
            if not any(p.get("visible") or p["notes"] for p in pages):
                raise BrowserReviewError("unavailable", "尚未核实此论文的公开论坛记录。")
            return pages
        if not page["received"]:
            break
    raise BrowserReviewError("invalid_response", "OpenReview 评审分页未完整返回，未缓存部分结果。")


def retrieve_pages(year, paper_id, venue="iclr"):
    return run(collect(year, paper_id, venue))


def retrieve_submission_page(year, offset, limit=50, venue="iclr", track="Conference"):
    async def read():
        target = await task_target(year, venue=venue)
        page = await fetch_submission_page(target, year, offset, limit, venue, track)
        check_status(page)
        return page
    return run(read())


def run(operation):
    try:
        return asyncio.run(operation)
    except BrowserReviewError:
        raise
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError, KeyError, WebSocketException) as error:
        raise BrowserReviewError("browser_unavailable", "无法连接当前机器的持久浏览器，请检查浏览器服务后重试。") from error
