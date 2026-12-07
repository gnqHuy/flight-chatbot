"""
Lọc link chết trong các file URL *_all.jsonl (kết quả bước discovery).

Mở thử từng URL và phân loại:
  DEAD     → sẽ xoá: trả 404/410, chuyển hướng tới trang lỗi (…/404, …/not-found…), hoặc trang hiện chữ
             "không tìm thấy trang" / "page not found" (soft 404 — site trả 200 nhưng nội dung là trang lỗi)
  SUSPECT  → KHÔNG xoá trừ khi thêm --include-suspect: chuyển hướng về trang chủ, trang gần như trống
  MOVED    → giữ, nhưng khi --apply: thay bằng địa chỉ mới (final_url); địa chỉ mới đã có trong file → bỏ dòng
             cũ (vd newweb.vietjetair.com chuyển sang www.vietjetair.com → hết trùng)
  UNKNOWN  → giữ: lỗi mạng, bị chặn (403/429/5xx) — chạy lại lần sau sẽ thử lại
  OK       → giữ

Cách dùng (chạy trong thư mục backend):
  1) Kiểm tra — KHÔNG sửa gì, ghi kết quả ra <file>.check.csv cạnh mỗi file jsonl:
       python scripts/knowledge_base/check_dead_urls.py crawler_logs/VN_all.jsonl crawler_logs/VJ_all.jsonl crawler_logs/QH_all.jsonl
     Bị ngắt giữa chừng → chạy lại đúng lệnh, URL đã kiểm tra được bỏ qua (thêm --recheck để kiểm tra lại hết).
  2) Mở .check.csv (Excel / VS Code) duyệt cột verdict + reason.
  3) Xem trước thay đổi:            python scripts/knowledge_base/check_dead_urls.py crawler_logs/VJ_all.jsonl --apply
     Sửa thật (bản gốc lưu ở .bak): python scripts/knowledge_base/check_dead_urls.py crawler_logs/VJ_all.jsonl --apply --yes
  4) Đồng bộ DB: chạy bước import của pipeline — URL không còn trong jsonl sẽ bị tắt (is_active = false)
     trong crawler_urls (riêng category promotion không bị đụng).

Vietjet (newweb./www.vietjetair.com) là web SPA: HTML tải về giống nhau cho mọi đường dẫn, nội dung do JavaScript
vẽ → phải mở bằng trình duyệt (Playwright) mới biết trang có tồn tại không. Hãng khác: tải HTML thường trước, chỉ
mở trình duyệt khi bị chặn hoặc HTML gần như rỗng.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import re
import shutil
import sys
from dataclasses import asdict, dataclass, fields
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

# ── cấu hình ──────────────────────────────────────────────────────────────────────────────────────────────────
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
STATIC_CONCURRENCY = 8          # số request HTML thường chạy song song (cả 3 hãng)
BROWSER_CONCURRENCY = 4         # số tab trình duyệt song song — mỗi tab tốn ~100–200 MB RAM
REQUEST_TIMEOUT_S = 25
BROWSER_TIMEOUT_MS = 45_000
SPA_RENDER_WAIT_MS = 4_000      # chờ thêm sau khi tải xong để JavaScript vẽ nội dung (Vietjet)
RETRIES = 2                     # thử lại khi lỗi mạng / 429 / 5xx
EMPTY_TEXT_CHARS = 150          # trang render xong mà ít chữ hơn mức này → nghi trống
JS_SHELL_TEXT_CHARS = 300       # HTML tải thường ít chữ hơn mức này → có thể là web dựng bằng JS, mở bằng trình duyệt
BATCH_SIZE = 200                # số URL mỗi lô; xong mỗi lô ghi kết quả ra CSV
SPA_HOSTS = {"newweb.vietjetair.com", "www.vietjetair.com", "vietjetair.com"}

# Đường dẫn của trang lỗi mà site hay chuyển hướng tới
ERROR_PATH = re.compile(r"/(?:404|error|errors|not-?found|page-?not-?found|loi|khong-tim-thay)(?:[/.?#_-]|$)", re.I)
# Đường dẫn trang chủ (bị chuyển về đây = trang cũ đã bị gỡ, nhưng không chắc → SUSPECT)
HOME_PATHS = {"", "/", "/vi", "/en", "/vn", "/vn/vi", "/vn/en", "/vi-vn", "/home", "/vn/vi/home", "/vi/home"}
# Chữ báo "không tìm thấy" — kiểm tra ở tiêu đề, H1 và phần đầu nội dung
NOT_FOUND_TEXT = re.compile(
    r"không tìm thấy (?:trang|nội dung|đường dẫn)|trang (?:bạn|này|không)[^.\n]{0,40}không (?:tồn tại|tìm thấy|có)"
    r"|page (?:not found|cannot be found|could not be found|does not exist)|we can(?:no|')t find"
    r"|đường dẫn không (?:tồn tại|hợp lệ)|nội dung không tồn tại", re.I)
# "404" đứng riêng chỉ tin khi nằm ở tiêu đề / H1 (trong thân bài có thể là con số bình thường, vd giá 404.000)
# Tham số theo dõi quảng cáo trong URL (không đổi nội dung trang) — bỏ đi để 1 trang chỉ còn 1 URL.
# Có URL bị mã hoá sai thành "amp;gclid" (từ "&amp;" trong HTML) → bỏ tiền tố "amp;" trước khi so.
TRACKING_PARAM = re.compile(r"^(?:utm_\w+|gclid|gbraid|wbraid|gad_\w+|fbclid|click_id|wm_id|webPushId|_gl|mc_\w+)$",
                            re.I)
# Trang ít giá trị cho chatbot (điểm đến, tìm kiếm, link rác) — chết thì không cần cảnh báo tìm bản thay thế
LOW_VALUE_PATH = re.compile(r"/(?:diem-den|destinations?|search|tim-kiem)(?:/|$)", re.I)
BARE_404 = re.compile(r"(?<![\d.,])404(?![\d.,])")

DELETE_VERDICTS = {"DEAD"}
CSV_SUFFIX = ".check.csv"


@dataclass
class CheckResult:
    url: str
    verdict: str = "UNKNOWN"     # OK | DEAD | SUSPECT | MOVED | UNKNOWN
    reason: str = ""
    status: int | None = None
    final_url: str = ""
    method: str = ""             # static | browser
    title: str = ""


@dataclass
class PageSnapshot:
    """Những gì cần biết về 1 trang sau khi mở (bằng HTML thường hoặc trình duyệt)."""
    status: int
    final_url: str
    title: str
    h1: str
    text: str                    # chữ hiển thị (đã bỏ script/style), dùng để dò "không tìm thấy" / trang trống


# ── chương trình chính ────────────────────────────────────────────────────────────────────────────────────────

def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")         # console Windows mặc định cp1252 → lỗi khi in tiếng Việt
    args = parse_args()
    for jsonl_path in args.files:
        if args.apply:
            apply_deletions(jsonl_path, include_suspect=args.include_suspect, confirmed=args.yes)
        else:
            asyncio.run(check_file(jsonl_path, recheck=args.recheck, limit=args.limit))
    return 0


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Lọc link chết trong file *_all.jsonl",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("files", nargs="+", help="file jsonl, vd crawler_logs/VJ_all.jsonl")
    ap.add_argument("--recheck", action="store_true", help="kiểm tra lại cả URL đã có kết quả trong .check.csv")
    ap.add_argument("--limit", type=int, help="chỉ kiểm tra N URL đầu (chạy thử)")
    ap.add_argument("--apply", action="store_true", help="sửa jsonl theo .check.csv: xoá DEAD, đổi MOVED sang địa chỉ mới, bỏ trùng")
    ap.add_argument("--include-suspect", action="store_true", help="(--apply) xoá cả SUSPECT")
    ap.add_argument("--yes", action="store_true", help="(--apply) xác nhận xoá; thiếu cờ này chỉ in danh sách")
    return ap.parse_args()


# ── bước 1: kiểm tra ──────────────────────────────────────────────────────────────────────────────────────────

async def check_file(jsonl_path: str, recheck: bool, limit: int | None) -> None:
    csv_path = jsonl_path + CSV_SUFFIX
    urls = unique_urls(read_jsonl(jsonl_path))
    done = {} if recheck else load_results(csv_path)
    todo = [u for u in urls if u not in done or done[u].verdict == "UNKNOWN"]
    if limit:
        todo = todo[:limit]
    print(f"\n{jsonl_path}: {len(urls)} URL · đã có kết quả {len(urls) - len(todo)} · cần kiểm tra {len(todo)}")

    results = dict(done)
    for start in range(0, len(todo), BATCH_SIZE):           # ghi CSV sau mỗi lô → bị ngắt vẫn giữ được kết quả
        batch = todo[start:start + BATCH_SIZE]
        print(f"  lô {start // BATCH_SIZE + 1}: URL {start + 1}–{start + len(batch)}/{len(todo)}")
        results.update({r.url: r for r in await check_batch(batch)})
        write_results(csv_path, [results[u] for u in urls if u in results])
    print_summary(csv_path, [results[u] for u in urls if u in results])


async def check_batch(urls: list[str]) -> list[CheckResult]:
    """Tải HTML thường trước; URL nào chưa kết luận được thì mở bằng trình duyệt."""
    async with httpx.AsyncClient(follow_redirects=True, timeout=REQUEST_TIMEOUT_S,
                                 headers={"User-Agent": USER_AGENT, "Accept-Language": "vi,en;q=0.8"}) as client:
        static_results = await run_limited([check_static(client, u) for u in urls], STATIC_CONCURRENCY,
                                           label="tải HTML")
    finished = [r for r in static_results if r.method != "browser-needed"]
    need_browser = [r.url for r in static_results if r.method == "browser-needed"]
    if need_browser:
        print(f"    mở bằng trình duyệt: {len(need_browser)} URL (web dựng bằng JS hoặc bị chặn khi tải thường)")
        finished += await check_with_browser(need_browser)
    return finished


async def check_static(client: httpx.AsyncClient, url: str) -> CheckResult:
    """Tải HTML thường. Trả method="browser-needed" nếu cần mở bằng trình duyệt mới kết luận được."""
    if urlparse(url).hostname in SPA_HOSTS:
        return CheckResult(url, method="browser-needed")
    response, error = await get_with_retries(client, url)
    if response is None:
        return CheckResult(url, "UNKNOWN", f"lỗi mạng: {error}", method="static")
    if response.status_code in (403, 429) or response.status_code >= 500:
        return CheckResult(url, method="browser-needed")       # bị chặn / lỗi server → thử bằng trình duyệt

    snapshot = snapshot_from_html(response.status_code, str(response.url), response.text)
    if snapshot.status == 200 and len(snapshot.text) < JS_SHELL_TEXT_CHARS:
        return CheckResult(url, method="browser-needed")       # HTML gần rỗng → có thể nội dung do JS vẽ
    return classify(url, snapshot, method="static")


async def get_with_retries(client: httpx.AsyncClient, url: str) -> tuple[httpx.Response | None, str]:
    last_error = ""
    for attempt in range(RETRIES + 1):
        try:
            response = await client.get(url)
            if response.status_code != 429 and response.status_code < 500:
                return response, ""
            last_error = f"HTTP {response.status_code}"
            if attempt == RETRIES:
                return response, ""
        except httpx.HTTPError as e:
            last_error = f"{e.__class__.__name__}: {e}"[:150]
        await asyncio.sleep(2 * (attempt + 1))
    return None, last_error


async def check_with_browser(urls: list[str]) -> list[CheckResult]:
    # import muộn: Playwright nặng và chỉ cần khi có URL phải mở bằng trình duyệt
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(user_agent=USER_AGENT, locale="vi-VN")
        await context.route("**/*", lambda route: route.abort()
                            if route.request.resource_type in ("image", "media", "font") else route.continue_())
        try:
            return await run_limited([open_in_browser(context, u) for u in urls], BROWSER_CONCURRENCY,
                                     label="trình duyệt")
        finally:
            await browser.close()


async def open_in_browser(context, url: str) -> CheckResult:
    page = await context.new_page()
    try:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_TIMEOUT_MS)
        await page.wait_for_timeout(SPA_RENDER_WAIT_MS)
        snapshot = PageSnapshot(
            status=response.status if response else 0,
            final_url=page.url,
            title=(await page.title()).strip(),
            h1=await first_text(page, "h1"),
            text=normalize_space(await page.evaluate("() => document.body ? document.body.innerText : ''")),
        )
        return classify(url, snapshot, method="browser")
    except Exception as e:  # noqa: BLE001 — mọi lỗi trình duyệt đều coi là "chưa biết", lần sau thử lại
        return CheckResult(url, "UNKNOWN", f"lỗi trình duyệt: {e.__class__.__name__}: {str(e)[:120]}",
                           method="browser")
    finally:
        await page.close()


async def first_text(page, selector: str) -> str:
    element = await page.query_selector(selector)
    return normalize_space(await element.inner_text()) if element else ""


def snapshot_from_html(status: int, final_url: str, html: str) -> PageSnapshot:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    h1 = soup.find("h1")
    return PageSnapshot(status=status, final_url=final_url,
                        title=normalize_space(soup.title.get_text() if soup.title else ""),
                        h1=normalize_space(h1.get_text(" ") if h1 else ""),
                        text=normalize_space(soup.body.get_text(" ") if soup.body else ""))


# ── phân loại ─────────────────────────────────────────────────────────────────────────────────────────────────

def classify(url: str, page: PageSnapshot, method: str) -> CheckResult:
    """Quyết định 1 URL sống hay chết từ trang đã mở. Thứ tự kiểm tra = độ chắc chắn giảm dần."""
    result = CheckResult(url, status=page.status, final_url=page.final_url, method=method, title=page.title[:120])
    redirected = same_page_key(url) != same_page_key(page.final_url)

    if page.status in (404, 410):
        return verdict(result, "DEAD", f"HTTP {page.status}" + (" sau khi chuyển hướng" if redirected else ""))
    if redirected and ERROR_PATH.search(urlparse(page.final_url).path):
        return verdict(result, "DEAD", "chuyển hướng tới trang lỗi")
    not_found = not_found_message(page)
    if not_found:
        return verdict(result, "DEAD", f"trang báo không tìm thấy: «{not_found}»")
    if page.status >= 400:
        return verdict(result, "UNKNOWN", f"HTTP {page.status}")
    if redirected and is_home(page.final_url) and not is_home(url):
        return verdict(result, "SUSPECT", "bị chuyển về trang chủ")
    if len(page.text) < EMPTY_TEXT_CHARS:
        return verdict(result, "SUSPECT", f"trang gần như trống ({len(page.text)} ký tự)")
    if redirected:
        return verdict(result, "MOVED", "chuyển hướng sang trang khác")
    return verdict(result, "OK", "")


def verdict(result: CheckResult, value: str, reason: str) -> CheckResult:
    result.verdict, result.reason = value, reason
    return result


def not_found_message(page: PageSnapshot) -> str:
    """Đoạn chữ báo "không tìm thấy" nếu có (soft 404), rỗng nếu không."""
    for text in (page.title, page.h1):
        match = NOT_FOUND_TEXT.search(text) or BARE_404.search(text)
        if match:
            return text[:80]
    match = NOT_FOUND_TEXT.search(page.text[:600])      # chỉ phần đầu: thân bài dài có thể nhắc tới "không tồn tại"
    return page.text[max(0, match.start() - 20): match.end() + 20] if match else ""


def same_page_key(url: str, ignore_host: bool = False) -> str:
    """Khoá so sánh 2 URL có cùng 1 trang không: bỏ www., query, dấu / cuối, không phân biệt hoa thường.
    ignore_host=True: chỉ so đường dẫn (vd newweb.vietjetair.com và www.vietjetair.com cùng đường dẫn)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").removeprefix("www.")
    path = parsed.path.rstrip("/").lower()
    return path.lstrip("/") if ignore_host else f"{host}{path}".lower()


def is_home(url: str) -> bool:
    return urlparse(url).path.rstrip("/").lower() in HOME_PATHS


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


# ── bước 2: xoá ───────────────────────────────────────────────────────────────────────────────────────────────

def apply_deletions(jsonl_path: str, include_suspect: bool, confirmed: bool) -> None:
    """Sửa file jsonl theo kết quả kiểm tra:
    - DEAD (+ SUSPECT nếu include_suspect): xoá dòng
    - MOVED: thay URL bằng địa chỉ mới (final_url); nếu địa chỉ mới đã có trong file → xoá dòng cũ (trùng)
    """
    csv_path = jsonl_path + CSV_SUFFIX
    results = load_results(csv_path)
    if not results:
        print(f"{jsonl_path}: chưa có {csv_path} — chạy kiểm tra trước (bỏ --apply)")
        return
    rows = read_jsonl(jsonl_path)
    delete_verdicts = DELETE_VERDICTS | ({"SUSPECT"} if include_suspect else set())
    plan = plan_changes(rows, results, delete_verdicts)

    print_plan(jsonl_path, csv_path, rows, plan, results, delete_verdicts)
    if not plan.deleted and not plan.renamed and not plan.duplicates:
        print("  → Không có gì cần sửa.")
        return
    if not confirmed:
        print("  → Chưa sửa file. Thêm --yes để sửa thật.")
        return

    backup_path = jsonl_path + ".bak"
    shutil.copyfile(jsonl_path, backup_path)
    with open(jsonl_path, "w", encoding="utf-8") as f:
        for row in plan.kept_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"  → Đã sửa ({len(rows)} → {len(plan.kept_rows)} dòng). Bản gốc: {backup_path}.")
    print("    Tiếp theo chạy bước import của pipeline: URL không còn trong file sẽ bị tắt trong DB, URL mới được thêm.")


@dataclass
class ChangePlan:
    kept_rows: list[dict]
    deleted: list[str]                       # URL bị xoá (DEAD / SUSPECT)
    renamed: list[tuple[str, str]]           # (URL cũ, URL mới) — MOVED, địa chỉ mới chưa có trong file
    duplicates: list[tuple[str, str]]        # (URL bị bỏ, URL được giữ) — cùng 1 trang
    replacements: dict[str, list[str]]       # trang chết → URL còn sống có cùng tên trang (khác mã số / host)
    dead_without_replacement: list[str]      # trang chết không tìm được bản thay thế
    untracked: int = 0                       # số URL đã bỏ tham số theo dõi (?utm_…, ?gclid…)


def plan_changes(rows: list[dict], results: dict[str, CheckResult], delete_verdicts: set[str]) -> ChangePlan:
    plan = ChangePlan([], [], [], [], {}, [])
    kept_by_key: dict[str, str] = {}         # khoá trang → URL đã giữ
    # Dòng không đổi xếp trước dòng MOVED → địa chỉ mới của MOVED trùng 1 dòng OK thì dòng OK được giữ
    ordered = sorted(rows, key=lambda row: results.get(row.get("url"), CheckResult("")).verdict == "MOVED")
    for row in ordered:
        url = row.get("url", "")
        result = results.get(url)
        if result and result.verdict in delete_verdicts:
            plan.deleted.append(url)
            continue
        if result and result.verdict == "MOVED":
            row = {**row, "url": result.final_url, "moved_from": url}
        clean_url = strip_tracking(row["url"])
        if clean_url != row["url"]:
            row = {**row, "url": clean_url}
            plan.untracked += 1
        key = same_page_key(row["url"])
        if key in kept_by_key:
            plan.duplicates.append((url, kept_by_key[key]))
            continue
        if result and result.verdict == "MOVED":
            plan.renamed.append((url, row["url"]))
        kept_by_key[key] = row["url"]
        plan.kept_rows.append(row)

    original_order = {row.get("url"): i for i, row in enumerate(rows)}
    plan.kept_rows.sort(key=lambda row: original_order.get(row.get("moved_from", row["url"]), 0))
    find_replacements(plan)
    return plan


def find_replacements(plan: ChangePlan) -> None:
    """Trang chết có bản còn sống trong file không? Vietjet hay đổi mã số cuối đường dẫn
    (quy-dinh-hanh-ly-1578483259803 → quy-dinh-hanh-ly-17xxxxxxxxxxx) → so theo tên trang đã bỏ mã số."""
    alive_by_slug: dict[str, list[str]] = {}
    for row in plan.kept_rows:
        alive_by_slug.setdefault(page_slug(row["url"]), []).append(row["url"])
    for url in plan.deleted:
        candidates = alive_by_slug.get(page_slug(url), [])
        if candidates:
            plan.replacements[url] = candidates[:3]
        elif not LOW_VALUE_PATH.search(urlparse(url).path):
            plan.dead_without_replacement.append(url)


def strip_tracking(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.query:
        return url
    params = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
              if not TRACKING_PARAM.match(k.removeprefix("amp;"))]
    return urlunparse(parsed._replace(query=urlencode(params)))


def page_slug(url: str) -> str:
    """Phần cuối đường dẫn, bỏ mã số Vietjet (-1578483259803) — để nhận ra cùng 1 trang dù đổi mã / đổi host."""
    last = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1].lower()
    return re.sub(r"-\d{10,}$", "", last)


def print_plan(jsonl_path: str, csv_path: str, rows: list[dict], plan: ChangePlan,
               results: dict[str, CheckResult], delete_verdicts: set[str]) -> None:
    print(f"\n{jsonl_path}: {len(rows)} dòng → còn {len(plan.kept_rows)}")
    print(f"  xoá ({', '.join(sorted(delete_verdicts))}): {len(plan.deleted)}")
    for url in plan.deleted[:40]:
        print(f"    - [{results[url].verdict}] {url}  ({results[url].reason[:60]})")
    print(f"  đổi sang địa chỉ mới (MOVED): {len(plan.renamed)}")
    for old, new in plan.renamed[:8]:
        print(f"    ~ {old}\n      → {new}")
    print(f"  bỏ tham số theo dõi (?utm_…, ?gclid…, ?click_id…) khỏi URL: {plan.untracked}")
    print(f"  bỏ vì trùng trang (khác host / chỉ khác tham số theo dõi): {len(plan.duplicates)}")
    for dropped, kept in plan.duplicates[:8]:
        print(f"    = {shorten(dropped)}\n      giữ: {shorten(kept)}")
    if plan.replacements:
        print(f"  ✓ trang chết đã có bản còn sống trong file ({len(plan.replacements)}):")
        for url, candidates in plan.replacements.items():
            print(f"    {url}\n      → {candidates[0]}" + (f"  (+{len(candidates) - 1})" if len(candidates) > 1 else ""))
    if plan.dead_without_replacement:
        print(f"  ⚠ trang chết KHÔNG tìm được bản thay thế ({len(plan.dead_without_replacement)}; đã bỏ qua trang điểm"
              f" đến / tìm kiếm) — nếu quan trọng, tìm địa chỉ mới trên web hãng và thêm tay vào jsonl:")
        for url in plan.dead_without_replacement:
            print(f"    ! {url}")
    print(f"  (danh sách đầy đủ: {csv_path})")


def shorten(url: str, limit: int = 140) -> str:
    return url if len(url) <= limit else url[:limit] + "…"


# ── đọc / ghi file ────────────────────────────────────────────────────────────────────────────────────────────

def read_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def unique_urls(rows: list[dict]) -> list[str]:
    return list(dict.fromkeys(row["url"] for row in rows if row.get("url")))


def load_results(csv_path: str) -> dict[str, CheckResult]:
    if not os.path.exists(csv_path):
        return {}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    return {row["url"]: CheckResult(url=row["url"], verdict=row["verdict"], reason=row["reason"],
                                    status=int(row["status"]) if row["status"] else None,
                                    final_url=row["final_url"], method=row["method"], title=row["title"])
            for row in rows}


def write_results(csv_path: str, results: list[CheckResult]) -> None:
    # utf-8-sig: Excel trên Windows mới đọc đúng tiếng Việt
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[field.name for field in fields(CheckResult)])
        writer.writeheader()
        writer.writerows(asdict(r) for r in results)


def print_summary(csv_path: str, results: list[CheckResult]) -> None:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.verdict] = counts.get(r.verdict, 0) + 1
    print(f"  kết quả: {counts}  →  {csv_path}")
    for r in [r for r in results if r.verdict in ("DEAD", "SUSPECT")][:15]:
        print(f"    [{r.verdict}] {r.url}  ({r.reason})")


async def run_limited(coroutines: list, limit: int, label: str) -> list:
    """Chạy các coroutine, tối đa `limit` cái cùng lúc, in tiến độ mỗi 50 URL."""
    semaphore = asyncio.Semaphore(limit)
    finished = 0

    async def run_one(coroutine):
        nonlocal finished
        async with semaphore:
            result = await coroutine
        finished += 1
        if finished % 50 == 0 or finished == len(coroutines):
            print(f"    [{label}] {finished}/{len(coroutines)}", flush=True)
        return result

    return await asyncio.gather(*(run_one(c) for c in coroutines))


if __name__ == "__main__":
    sys.exit(main())