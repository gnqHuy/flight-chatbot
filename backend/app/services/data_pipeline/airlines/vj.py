"""
Vietjet Air — newweb.vietjetair.com (React + MUI, KHÔNG có HTML tĩnh → luôn mở bằng trình duyệt).

Host chuẩn = newweb: www.vietjetair.com chỉ còn JS-redirect sang newweb cùng đường dẫn (kiểm tra 12/11/2026,
trước đó newweb chỉ trả khung trang rỗng) → URL www / không www đều đổi về newweb.

Nội dung bài nằm trong lưới MUI có <h1> (.MuiGrid-container:has(h1)); class jss123 sinh ngẫu nhiên → không dùng.
Trang không có <h1> trong lưới → main / #root. (Chọn .MuiGrid-grid-xs-12 thay thế: mất chữ ở 90/211 trang đã lưu —
FAQ dạng tab, bài /kinh-nghiem/ không có lưới xs-12 — đo 11/2026 → giữ cách này.)
Icon ✓ / ✗ trong bảng so sánh hạng vé (ảnh greenSuccess / redClose) → "[Bao gồm]" / "[Không bao gồm]".

Khuyến mãi: trang danh sách gọi API {cms}/api/v1/post?slug=<mục khuyến mãi>&page=N&limit=10 → list[].slug đã gồm
mục ("khuyen-mai-1697696806643/<bài>-<mã>") → URL bài = {host}/vi/news/{slug}. Bắt response đầu tiên trên trang rồi
gọi tiếp các trang sau (tối đa MAX_PROMOS bài); bỏ bài cũ hơn PROMO_MAX_AGE_DAYS.
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString

from app.services.data_pipeline.airlines.base import AirlineAdapter, PromoItem, load_list_page

logger = logging.getLogger(__name__)

HOST = "newweb.vietjetair.com"
ALIAS_HOSTS = {"www.vietjetair.com", "vietjetair.com", HOST}
MAIN_SELECTORS = [".MuiGrid-container:has(h1)", "main", "#root"]
ICON_YES = re.compile(r"(greensuccess|tick|check(?!-?in)|icon-yes|success)", re.I)
ICON_NO = re.compile(r"(redclose|cross|icon-no|close|x-mark)", re.I)

PROMO_LIST = f"https://{HOST}/vi/news/khuyen-mai-1697696806643"
POST_API = "/api/v1/post?"
MAX_PROMOS = 60                    # đủ phủ khuyến mãi còn chạy (API trả bài mới nhất trước, ~10 bài / tháng)
PROMO_MAX_AGE_DAYS = 365
SLUG_TIMESTAMP = re.compile(r"-(\d{13})$")       # mã bài = thời điểm tạo (ms) cuối slug: …-1793957967874


class Vietjet(AirlineAdapter):
    code = "VJ"
    host = HOST
    promo_list_pages = [PROMO_LIST]
    main_selectors = MAIN_SELECTORS

    def canonical_host(self, host: str) -> str:
        return HOST if host in ALIAS_HOSTS else host

    def is_vietnamese_url(self, url: str) -> bool:
        return (urlsplit(url).path.lower() + "/").startswith("/vi/")

    def needs_browser(self, url: str) -> bool:
        return True

    def clean(self, soup: BeautifulSoup) -> None:
        for img in soup.find_all("img"):
            src = (img.get("src") or "") + " " + " ".join(img.get("class") or [])
            if ICON_YES.search(src):
                img.replace_with(NavigableString(" [Bao gồm] "))
            elif ICON_NO.search(src):
                img.replace_with(NavigableString(" [Không bao gồm] "))

    # ── khuyến mãi ──
    async def list_promos(self, page, list_url: str) -> list[PromoItem]:
        first: dict = {}

        async def on_response(response):
            if POST_API in response.url and "isFeature" not in response.url and "url" not in first:
                try:
                    first.update(url=response.url, data=await response.json())
                except Exception:  # noqa: BLE001 — response không phải JSON
                    pass

        page.on("response", on_response)
        await load_list_page(page, list_url)
        if "data" not in first:
            logger.warning("[promo] VJ: không bắt được API %s trên %s", POST_API, list_url)
            return []
        posts = await _all_posts(page, first["url"], first["data"])
        if posts:
            logger.debug("[promo] VJ: 1 bài trong API: %s", json.dumps(posts[0], ensure_ascii=False)[:800])
        return posts_to_promos(posts, datetime.now(timezone.utc))


async def _all_posts(page, api_url: str, first_page: dict) -> list[dict]:
    """Trang 1 (đã bắt) + gọi tiếp trang 2, 3… tới khi đủ MAX_PROMOS bài hoặc hết trang."""
    posts = list(first_page.get("list") or [])
    total_pages = int(first_page.get("pages") or 1)
    number = int(first_page.get("page") or 1)
    while len(posts) < MAX_PROMOS and number < total_pages:
        number += 1
        response = await page.request.get(_with_page(api_url, number))
        if not response.ok:
            break
        posts += (await response.json()).get("list") or []
    return posts[:MAX_PROMOS]


def _with_page(api_url: str, number: int) -> str:
    parts = urlsplit(api_url)
    query = dict(parse_qsl(parts.query))
    query["page"] = str(number)
    return urlunsplit(parts._replace(query=urlencode(query)))


def posts_to_promos(posts: list[dict], now: datetime) -> list[PromoItem]:
    """Hàm thuần: bài trong API → PromoItem (bỏ bài không có slug, bài cũ hơn PROMO_MAX_AGE_DAYS)."""
    items = []
    for post in posts:
        slug = (post.get("slug") or "").strip("/")
        if not slug:
            continue
        published = post_date(post, slug)
        if published and now - published > timedelta(days=PROMO_MAX_AGE_DAYS):
            continue
        items.append(PromoItem(url=f"https://{HOST}/vi/news/{slug}", title=(post.get("title") or "").strip(),
                               published_at=published, source="api"))
    return items


def post_date(post: dict, slug: str) -> datetime | None:
    """Ngày đăng: startDate / createdAt trong JSON; không có → mã thời điểm (ms) cuối slug."""
    for key in ("startDate", "createdAt"):
        try:
            if post.get(key):
                return datetime.fromisoformat(str(post[key]).replace("Z", "+00:00"))
        except ValueError:
            continue
    match = SLUG_TIMESTAMP.search(slug)
    return datetime.fromtimestamp(int(match.group(1)) / 1000, tz=timezone.utc) if match else None
