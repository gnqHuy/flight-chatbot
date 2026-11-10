"""
Cấu hình tìm URL cho từng hãng. Muốn đổi phạm vi crawl → chỉ sửa file này.
"""
from __future__ import annotations

from dataclasses import dataclass

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"}
LOG_DIR = "crawler_logs"          # kết quả: {HÃNG}_all.jsonl, {HÃNG}_invalid.txt

PAGE_TIMEOUT_S = 60               # 1 trang (kể cả cuộn / bấm "Xem thêm") không quá mức này
MAX_LOAD_MORE = 10                # số lần bấm "Xem thêm" tối đa trên 1 trang (chỉ khi mở bằng trình duyệt)
SITEMAP_MAX_FILES = 2000          # đọc tối đa N file sitemap (sitemap index có thể lồng rất nhiều tầng)


@dataclass(frozen=True)
class SiteConfig:
    code: str
    hosts: frozenset[str]          # tên miền chấp nhận
    canonical_host: str            # "x.com" được đổi về host này ("www.x.com") → không lưu 2 lần
    path_prefix: str               # chỉ lấy trang tiếng Việt
    seeds: tuple[str, ...]         # trang bắt đầu crawl
    alias_hosts: frozenset[str] = frozenset()   # host khác cũng đổi về canonical_host (vd newweb của VJ)
    render: str = "http"           # "http": tải HTML tĩnh (nhanh) | "browser": mở bằng Playwright (SPA)
    root_selector: str | None = None   # (browser) chờ phần tử này xuất hiện = trang đã render
    skip_path: str | None = None   # regex path: bỏ cả một mục không cần (không crawl, không lưu)
    # sitemap chỉ liệt kê bản tiếng Anh không tiền tố (QH: /explore/offers/x) → thử bản tiền tố + path
    sitemap_locale_prefix: str | None = None
    max_pages: int = 3000          # số trang tối đa được mở
    max_depth: int = 6             # độ sâu tối đa tính từ seed
    concurrency: int = 4           # số trang mở song song
    delay_s: float = 0.3           # nghỉ giữa 2 trang của 1 worker (lịch sự với server)


SITES: dict[str, SiteConfig] = {
    "VN": SiteConfig(
        code="VN",
        hosts=frozenset({"www.vietnamairlines.com", "vietnamairlines.com"}),
        canonical_host="www.vietnamairlines.com",
        path_prefix="/vn/vi/",
        seeds=("https://www.vietnamairlines.com/vn/vi",
               "https://www.vietnamairlines.com/vn/vi/sitemap",
               "https://www.vietnamairlines.com/vn/vi/plan-book/travel/travel-guide"),
        # tin doanh nghiệp / giới thiệu công ty → bỏ, trừ tin khuyến mãi
        skip_path=r"^/vn/vi/vietnam-airlines/(?!.*(khuyen-mai|uu-dai|promotion|offer|deal|sale))",
        concurrency=3, delay_s=0.8,      # site có tường lửa: mở dồn dập sẽ bị chặn
    ),
    "QH": SiteConfig(
        code="QH",
        hosts=frozenset({"www.bambooairways.com", "bambooairways.com"}),
        canonical_host="www.bambooairways.com",
        path_prefix="/vn/vi/",
        seeds=("https://www.bambooairways.com/vn/vi",
               "https://www.bambooairways.com/vn/vi/sitemap"),
        sitemap_locale_prefix="/vn/vi",
    ),
    "VJ": SiteConfig(
        code="VJ",
        # newweb.vietjetair.com: site thử nghiệm, chỉ trả khung trang không có nội dung; www cùng đường dẫn có đủ
        # nội dung (kiểm tra 11/2026) → link newweb (rất nhiều trong danh sách cũ) được đổi về www.
        hosts=frozenset({"www.vietjetair.com", "vietjetair.com", "newweb.vietjetair.com"}),
        canonical_host="www.vietjetair.com",
        alias_hosts=frozenset({"newweb.vietjetair.com"}),
        path_prefix="/vi/",
        seeds=("https://www.vietjetair.com/vi",),
        render="browser", root_selector="#root",   # SPA: không có HTML tĩnh
        concurrency=3,
    ),
}
