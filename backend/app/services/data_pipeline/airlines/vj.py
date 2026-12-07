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
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString

from app.services.data_pipeline.airlines.base import AirlineAdapter, PromoItem, drop_widget_blocks, load_list_page

logger = logging.getLogger(__name__)

HOST = "newweb.vietjetair.com"
ALIAS_HOSTS = {"www.vietjetair.com", "vietjetair.com", HOST}
MAIN_SELECTORS = [".MuiGrid-container:has(h1)", "main", "#root"]
ICON_YES = re.compile(r"(greensuccess|tick|check(?!-?in)|icon-yes|success)", re.I)
ICON_NO = re.compile(r"(redclose|cross|icon-no|close|x-mark)", re.I)

# widget cuối bài (danh sách bài khác, ô tìm vé) — "Tin liên quan" lặp ở 109 trang (25/11/2026)
WIDGET_TITLES = ["Tin liên quan", "Tin nổi bật", "Bài viết liên quan", "Các chuyến bay phổ biến", "Tìm chuyến bay",
                 "Đặt vé"]

# dòng giao diện lặp ở 19 trang FAQ (cột bên: link hỗ trợ, mạng xã hội) — người dùng duyệt bỏ 26/11/2026 (chạy thử D1)
BOILERPLATE_LINES = [
    "Happy Return (tìm kiếm vật phẩm bỏ quên)",
    "##### Hoàn tiền/sử dụng tiền bảo lưu",
    "https://mp.weixin.qq.com/s/ZT86TBPWpaYqxrpHWGGU0w",
    "https://www.facebook.com/vietjetvietnam/",
    "https://www.instagram.com/vietjet/",
    "https://www.youtube.com/@VietjetOfficial",
    "Xác nhận thông tin hành trình bay",
]
# Chân trang chung SkyJoy (liên hệ, hỗ trợ, form, copyright) — 38 dòng, CHỈ bỏ trên host skyjoy: "1900 1886",
# "Email:", "## Liên hệ"… cũng là nội dung trang liên hệ của newweb. Thể lệ SkyJoy là PDF nhúng → trang chỉ còn chân
# trang (gold-plus, terms-conditions, skyjoy-passport). Người dùng duyệt 27/11/2026 (bước 0 trước D2a).
SKYJOY_HOST = "skyjoy.vietjetair.com"
SKYJOY_FOOTER = [
    '## Thông tin liên hệ',
    '###### Tên công ty: CÔNG TY CỔ PHẦN GALAXY JOY',
    'Địa chỉ:',
    '673 Đ. Nguyễn Hữu Thọ, Phước Kiển, Nhà Bè, TP. Hồ Chí Minh, Việt Nam.',
    '## Chương trình Hội viên',
    '- SkyJoy',
    '- Gold Plus',
    '- HDBank',
    'Trở thành đối tác',
    '## Công ty',
    '- GalaxyJoy',
    '## Kết nối với chúng tôi',
    '## Hỗ trợ',
    'Hotline:',
    '1900 638 380',
    'Email:',
    'care@skyjoy.vn',
    'Giờ làm việc:',
    'Thứ 2 - Thứ 6: 8:00 AM - 5:00 PM',
    '###### Tải ứng dụng SkyJoy:',
    '###### Copyright © GALAXY JOY., JSC. All rights reserved',
    '## Giới thiệu',
    '###### GalaxyJoy',
    '## Liên hệ',
    '###### Về vé máy bay Vietjet SkyJoy',
    'Tổng đài Vietjet:',
    '1900 1886',
    '19001886@vietjetair.com',
    '###### Về tài khoản hội viên và chương trình Vietjet SkyJoy',
    'Tổng đài Vietjet SkyJoy:',
    '## Tải ứng Dụng SkyJoy',
    '###### CÔNG TY CỔ PHẦN GALAXY JOY - GPĐKKD: 0317355509 cấp tại sở KH & ĐT TP.HCM. Địa chỉ văn phòng: Tòa nhà PV Gas Tower, 673 đường Nguyễn Hữu Thọ, Xã Nhà Bè, Thành phố Hồ Chí Minh, Việt Nam. Điện thoại: 028 38273795',
    'Your name',
    'Your email',
    'Subject',
    'Your message (optional)',
    'The great explorer of the truth, the master-builder of human happiness no one rejects dislikes avoids pleasure itself because it is pleasure but because know who do not those how to pursue pleasures rationally encounter consequences that are extremely painful desires to obtain.',
    'Read More',
]
# Trùng nội dung: giữ trang này thay vì luật chung (canonical_rank) — đoạn URL → lý do
DUPLICATE_PREFERRED = {"16208943794520": "faqs-travel-care: tiêu đề cụ thể; trang faq gốc hiện cùng nội dung"}
# Chữ đủ ý dù bị đếm ≥ 3 ảnh: 1 ảnh mã QR + 2 icon chia sẻ (social-facebook/twitter.svg) — người dùng duyệt 26/11/2026
IMAGE_ONLY_EXCEPTIONS = {
    "1784254716629": "khuyến cáo Cambodia: đủ chữ (khai báo nhập cảnh điện tử, link arrival.gov.kh); ảnh = mã QR + icon chia sẻ",
    "1784254337644": "khuyến cáo Kazakhstan: đủ chữ (khai báo nhập cảnh điện tử, link egov.kz); ảnh = mã QR + icon chia sẻ",
}
# Hướng dẫn nằm trong 2 ảnh, chữ chỉ có 2 tiêu đề mục (217 ký tự) — trước D1c là IMAGE_ONLY nhờ 2 icon chia sẻ bị
# đếm nhầm; người dùng duyệt ép IMAGE_ONLY 27/11/2026
IMAGE_ONLY_REQUIRED = {"1766026457213": "hướng dẫn mua ngoại tệ: các bước nằm trong ảnh, chữ chỉ có tiêu đề mục"}
# Khuyến cáo di chuyển: trang không ghi ngày đăng → lấy từ mã bài (thời điểm tạo) để chatbot biết tin mới / cũ
NOTICE_PATH = "/news/khuyen-cao-di-chuyen-"
VN_TZ = timezone(timedelta(hours=7))

PROMO_LIST = f"https://{HOST}/vi/news/khuyen-mai-1697696806643"
POST_API = "/api/v1/post?"
MAX_PROMOS = 60                    # đủ phủ khuyến mãi còn chạy (API trả bài mới nhất trước, ~10 bài / tháng)
PROMO_MAX_AGE_DAYS = 365
SLUG_TIMESTAMP = re.compile(r"-(\d{13})$")       # mã bài = thời điểm tạo (ms) cuối slug: …-1793957967874


class Vietjet(AirlineAdapter):
    """Adapter website Vietjet (React / MUI, luôn mở bằng trình duyệt)."""
    code = "VJ"
    host = HOST
    promo_list_pages = [PROMO_LIST]
    main_selectors = MAIN_SELECTORS
    boilerplate_lines = BOILERPLATE_LINES
    image_only_exceptions = IMAGE_ONLY_EXCEPTIONS
    image_only_required = IMAGE_ONLY_REQUIRED
    duplicate_preferred = DUPLICATE_PREFERRED

    def canonical_host(self, host: str) -> str:
        """Đưa các host bí danh về newweb.vietjetair.com."""
        return HOST if host in ALIAS_HOSTS else host

    def is_vietnamese_url(self, url: str) -> bool:
        """Đường dẫn bắt đầu bằng /vi/."""
        return (urlsplit(url).path.lower() + "/").startswith("/vi/")

    def needs_browser(self, url: str) -> bool:
        """Website VJ dựng nội dung bằng JS nên luôn cần trình duyệt."""
        return True

    def boilerplate_for(self, url: str) -> list[str]:
        """Dòng giao diện cần bỏ, thêm chân trang SkyJoy cho host skyjoy."""
        if urlsplit(url).netloc.lower() == SKYJOY_HOST:
            return self.boilerplate_lines + SKYJOY_FOOTER
        return self.boilerplate_lines

    def page_notes(self, url: str) -> list[str]:
        """Thêm dòng "Ngày đăng" cho bài khuyến cáo di chuyển."""
        if NOTICE_PATH not in urlsplit(url).path:
            return []
        posted = article_date(url)
        return [f"Ngày đăng: {posted:%d/%m/%Y}"] if posted else []

    def clean(self, soup: BeautifulSoup) -> None:
        """Bỏ widget cuối bài, đổi icon có / không thành chữ [Bao gồm] / [Không bao gồm]."""
        drop_widget_blocks(soup, WIDGET_TITLES)
        for img in soup.find_all("img"):
            src = (img.get("src") or "") + " " + " ".join(img.get("class") or [])
            if ICON_YES.search(src):
                img.replace_with(NavigableString(" [Bao gồm] "))
            elif ICON_NO.search(src):
                img.replace_with(NavigableString(" [Không bao gồm] "))

    # ── khuyến mãi ──
    async def list_promos(self, page, list_url: str) -> list[PromoItem]:
        """Danh sách bài khuyến mãi lấy từ API bài viết mà trang danh sách gọi."""
        first: dict = {}

        async def on_response(response):
            """Giữ response đầu tiên của API bài viết khuyến mãi."""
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
    """URL API với số trang khác."""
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


def article_date(url: str) -> datetime | None:
    """Ngày tạo bài theo giờ Việt Nam = mã thời điểm (ms) cuối đường dẫn; không có mã → None."""
    match = SLUG_TIMESTAMP.search(urlsplit(url).path.rstrip("/"))
    if not match:
        return None
    return datetime.fromtimestamp(int(match.group(1)) / 1000, tz=VN_TZ)
