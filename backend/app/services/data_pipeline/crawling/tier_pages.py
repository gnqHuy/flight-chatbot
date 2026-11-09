"""Phân tầng các trang đã crawl → biết trang nào là chính sách, dịch vụ, khuyến mãi, cẩm nang...

Không cần crawl lại: đọc crawler_logs/{HÃNG}_all.jsonl (url, title, h1, description, category)
— hoặc file {HÃNG}_urls.txt nếu chưa có jsonl.

    python -m app.services.data_pipeline.crawling.tier_pages VN VJ QH          # → lưu thẳng vào DB (crawler_urls)
    python -m app.services.data_pipeline.crawling.tier_pages VN --csv          # + xuất CSV để soát bằng Excel
    python -m app.services.data_pipeline.crawling.tier_pages VN --no-db --csv  # chỉ xuất CSV, không đụng DB
    (url_discovery tự gọi bước này + lưu DB khi crawl xong.)

Tầng (tier) và cách dùng ở giai đoạn 2:
  policy        Chính sách, quy định (hành lý, điều kiện vé, check-in, giấy tờ, điều lệ...) → RAG chính
  service       Dịch vụ, sản phẩm, hướng dẫn, FAQ, liên hệ                                → RAG chính
  notice        Thông báo khai thác (đổi lịch, thời tiết, khuyến cáo đi lại) — có hạn       → RAG, lọc theo ngày
  promotion     Khuyến mãi — có hạn, cần trích ngày hết hạn                                 → index riêng
  loyalty       Chương trình hội viên (Lotusmiles, Bamboo Club...)                         → RAG chính
  travel_tip    Cẩm nang dạng THỦ TỤC BAY (sạc dự phòng, chất lỏng, trẻ em, visa...)         → RAG chính
  airport_guide Hướng dẫn sân bay                                                           → bảng airport_facts
  route         Trang chặng bay (domestic-journeys...)                                      → bảng route_facts
  destination   Cẩm nang điểm đến (ăn gì, chơi đâu, mùa đẹp)                                → index "gợi ý chuyến đi"
  exclude       Doanh nghiệp, báo chí, đấu thầu, cargo, COVID cũ, rác                       → bỏ
  review        Luật không chắc → xem tay / để LLM đọc nội dung lúc nạp
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from urllib.parse import unquote, urlparse

LOG_DIR = "crawler_logs"

# ── Luật theo đường dẫn: (tier, regex) — duyệt theo thứ tự, khớp đầu tiên thắng ──────────────
# Đường dẫn đã bỏ host + tiền tố ngôn ngữ (/vn/vi/, /vi/), chữ thường, đã giải mã %xx, bỏ hậu tố -1234567890123.
DOC = r"\.(pdf|docx?|xlsx?|pptx?)$"
RULES: list[tuple[str, str]] = [
    # 1) Loại chắc chắn
    ("exclude", r"covid|chao-?gia|chào giá|moi-thau|đấu thầu|dau-thau|thu-moi"),
    ("exclude", r"^(vietnam-airlines/(press-room/(?!travel-advisory|news)|trach-nhiem-xa-hoi|procurement|about|"
                r"investor|careers?|tuyen-dung)|cargo/|bamboo-airways/(awards|about-us|press-release|our-fleet|"
                r"for-agency)|for-agency/|news/tin-tuc|https?:)"),
    ("exclude", r"_msm_moved|/test-|/404$|(^|/)dashboard(/|$)|my-profile|my-account|(^|/)account(/|$)"),
    # 2) Thông báo khai thác (có hạn)
    ("notice", r"press-room/travel-advisory|travel-alert|khuyen-cao-di-chuyen|thong-bao-(tam-ngung|thay-doi|"
               r"dieu-chinh|lich-bay)"),
    # 3) Trang chặng bay / sân bay
    ("route", r"(^|/)(domestic-journeys|international-journeys|flight-tickets)/|/from-[^/]+-to-|"
              r"(^|/)ve-may-bay-[^/]+-di-[^/]+$|ve-may-bay-(tu|di|den)-"),
    ("airport_guide", r"travel-guide/san-bay-|/san-bay-quoc-te-|airports?-info|airport-map|cac-san-bay|"
                      r"airports-and-network/airports"),
    # 4) Hội viên & khuyến mãi  (VJ: /ve-may-bay/<tên-chương-trình> còn lại sau route/san-bay là khuyến mãi)
    ("promotion", r"^ve-may-bay/"),
    ("promotion", r"(^|/)(explore/offers|news/khuyen-mai|khuyen-mai|lotusmiles/news-and-promotion|"
                  r"bamboo-club/news-and-offers|offers?|promotions?)(/|$)"),
    ("loyalty", r"(^|/)(lotusmiles|lotusociety|bamboo-club|bbc|skyjoy)(/|$)|point-?(exchange|caculator|calculator)|"
                r"top-up-point|tich-diem|doi-diem"),
    # 5) Chính sách
    ("policy", r"(^|/)(legal|travel-information/(baggage|check-in|special-services|dot|travel-advice|"
               r"airports-transit)|buy-tickets-other-products/fare-conditions|travel-info/|"
               r"(book|booking)/booking-information|quy-dinh-chinh-sach|support/(customer-service-plan|"
               r"special-assistance))"),
    ("policy", r"quy-dinh|dieu-kien|dieu-le|chinh-sach|conditions?-of|fare-rules?|fare-conditions|"
               r"baggage|hanh-ly|phi-va-le-phi|giay-to|necessary-documents|refund|hoan-ve|doi-hoan|huy-ve|"
               r"boi-thuong|quyen-loi|special-services|dich-vu-dac-biet|unaccompanied|pregnan|disabled"),
    # 6) Dịch vụ / hướng dẫn / hỗ trợ
    ("service", r"(^|/)(additional-services|ancillary|book/additional-services|book/bamboo-(and-more|experience)|"
                r"experience/|special-services/|pages/dich-vu-|faq|help-desk|support|contact-us|"
                r"buy-tickets-other-products/|quan-ly-dat-cho|plan-book/(flight-package|lotusociety)|"
                r"everything-you-need-to-fly|explore/flight-schedule)"),
    ("service", r"dich-vu|service|bao-hiem|insurance|suat-an|meal|seat|cho-ngoi|phong-cho|lounge|"
                r"thanh-toan|payment|hoa-don|invoice|huong-dan-dat|check-?in|noi-chuyen|transit|codeshare|"
                r"skyboss|business|deluxe|hang-ve|gift|voucher|taxi|xe-buyt"),
]
# Cẩm nang: tách "thủ tục bay" (hữu ích cho chính sách) với "điểm đến" (gợi ý du lịch)
GUIDE = re.compile(r"(^|/)(plan-book/travel|travel-guide|cam-nang-du-lich|diem-den|explore/destinations?)(/|$)")
_PROC_WORDS = (
    r"hanh-ly|vali|xach-tay|ky-gui|check-?in-(san-bay|online|truc-tuyen|tai-san-bay|tai-quay|kiosk|ve)|"
    r"cach-check-?in|lam-thu-tuc|thu-tuc|giay-to|visa|nhap-canh|xuat-canh|ho-chieu|sac-du-phong|pin-du-phong|"
    r"chat-long|tre-em|em-be|mang-thai|ba-bau|bau|tro-cot|thu-cung|vat-nuoi|noi-chuyen|quy-dinh|can-mang|"
    r"mang-gi|duoc-mang|huong-dan-dat-ve|cach-dat-ve|trang-web-dat-ve|truoc-bao-lau|hoan-ve|doi-ve|boarding|"
    r"the-len-may-bay|lan-dau-di-may-bay|di-may-bay|say-may-bay|u-tai|nguoi-cao-tuoi|khuyet-tat|vneid|"
    r"can-cuoc|cccd|xac-nhan-nhan-than")
# ranh giới: không khớp chuỗi con (vd "shopping" chứa "pin", "dia-diem-check-in" là điểm chụp ảnh)
PROCEDURE = re.compile(rf"(?<![a-z0-9])({_PROC_WORDS})(?![a-z0-9])")
AIRPORT_IN_GUIDE = re.compile(r"(?<![a-z0-9])(san-bay|phong-cho|nha-ga)(?![a-z0-9])")
# Tin tức: giữ thông báo khai thác / thay đổi chính sách / khuyến mãi — còn lại bỏ
NEWS = re.compile(r"(^|/)(vietnam-airlines/press-room/news[^/]*|bamboo-airways/news|bambooairways/news|"
                  r"news/tin-tuc|tin-tuc)(/|$)")
NEWS_NOTICE = re.compile(r"thong-bao|travel-notice|notice|chuyen-doi-nha-ga|nha-ga|quay-(lam-)?thu-tuc|"
                         r"lich-bay|tam-ngung|dieu-chinh|thay-doi|schedule-change|vneid|can-cuoc")
NEWS_POLICY = re.compile(r"dieu-kien|quy-dinh|chinh-sach|sua-doi|bo-sung|hanh-ly|baggage|fare")
# khớp theo ranh giới từ: "giam" đứng riêng từng khớp nhầm "tong-giam-doc", "tang-" khớp "tang-truong"
_B, _E = r"(?<![a-z0-9])", r"(?![a-z0-9])"
NEWS_PROMO = re.compile(rf"{_B}(uu-dai|khuyen-mai|giam-gia|giam-\d+|sale|flash-sale|deal|offers?|tang-(ve|qua|them)|"
                        rf"qua-tang|mien-phi|0-?dong|voucher|combo|ma-giam){_E}")
# tin doanh nghiệp: loại trước khi xét thông báo/chính sách/khuyến mãi
NEWS_CORP = re.compile(rf"{_B}(bo-nhiem|tong-giam-doc|pho-tong-giam-doc|hoi-dong-quan-tri|dai-hoi-co-dong|co-dong|"
                       rf"bao-cao-tai-chinh|loi-nhuan|doanh-thu|tang-truong|ky-ket|hop-tac-chien-luoc|mou|"
                       rf"giai-thuong|vinh-danh|trao-tang|tu-thien|thien-nguyen|ho-tro-dong-bao|cuu-tro|tuyen-dung|nhan-su){_E}")
NOTICE_MAX_AGE_YEARS = 1   # thông báo có năm trong URL cũ hơn mức này → bỏ (vd quy định nhập cảnh COVID 2021)
CURRENT_YEAR = __import__("datetime").date.today().year

# Nhãn phân loại lúc crawl → tầng dự phòng khi không luật nào khớp
CATEGORY_FALLBACK = {
    "baggage": "policy", "fare_conditions": "policy", "legal": "policy", "check_in": "policy",
    "special_services": "policy", "additional": "service", "experience": "service", "airport": "service",
    "booking": "service", "support": "service", "promotion": "promotion", "loyalty": "loyalty",
    "general": "exclude",
}


def rel_path(url: str) -> str:
    p = unquote(urlparse(url.strip()).path).lower()
    p = re.sub(r"^/(vn/vi|vi|vi-vn)(/|$)", "/", p).strip("/")
    p = re.sub(r"-\d{10,}(?=/|$)", "", p)  # mã bài VJ
    return p


def tier_of(url: str, title: str = "", category: str = "") -> tuple[str, str]:
    p = rel_path(url)
    text = f"{p} {re.sub(r'[^a-z0-9à-ỹđ]+', '-', (title or '').lower())}"
    is_doc = bool(re.search(DOC, p))
    tier, rule = _tier_rules(p, text, is_doc, category)
    if tier == "notice" or rule.startswith("tin:"):  # thông báo / tin có năm trong URL, quá cũ → bỏ
        m = re.search(r"/(20\d\d)/", f"/{p}/")
        if m and CURRENT_YEAR - int(m.group(1)) > NOTICE_MAX_AGE_YEARS:
            return "exclude", f"tin/thông báo cũ ({m.group(1)})"
    return tier, rule


def _tier_rules(p: str, text: str, is_doc: bool, category: str) -> tuple[str, str]:
    for tier, rx in RULES[:3]:                      # loại chắc chắn trước
        if re.search(rx, p):
            return tier, f"url:{tier}"
    for tier, rx in RULES[3:5]:                     # thông báo khai thác, chặng bay, sân bay
        if re.search(rx, p):
            return tier, f"url:{tier}"
    if NEWS.search(p):
        if NEWS_CORP.search(text):
            return "exclude", "tin doanh nghiệp"
        if NEWS_NOTICE.search(text):
            return "notice", "tin:thông báo"
        if NEWS_POLICY.search(text):
            return "policy", "tin:chính sách"
        if NEWS_PROMO.search(text):
            return "promotion", "tin:khuyến mãi"
        return "exclude", "tin doanh nghiệp"
    if GUIDE.search(p):
        if AIRPORT_IN_GUIDE.search(text):
            return "airport_guide", "cẩm nang:sân bay"
        return ("travel_tip", "cẩm nang+thủ tục") if PROCEDURE.search(text) else ("destination", "cẩm nang")
    for tier, rx in RULES[5:]:
        if re.search(rx, p if tier != "service" else text):
            return tier, f"url:{tier}"
    if category in CATEGORY_FALLBACK:
        return CATEGORY_FALLBACK[category], f"crawl:{category}"
    if category == "travel_info":
        return ("travel_tip", "crawl+thủ tục") if PROCEDURE.search(text) else ("destination", "crawl:travel_info")
    return ("review", "tài liệu?") if is_doc else ("review", "không khớp luật")


def load(code: str, path_jsonl: str | None = None, path_txt: str | None = None) -> list[dict]:
    path_jsonl = path_jsonl or f"{LOG_DIR}/{code}_all.jsonl"
    path_txt = path_txt or f"{LOG_DIR}/{code}_urls.txt"
    if os.path.exists(path_jsonl):
        with open(path_jsonl, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    items, cat = [], None
    with open(path_txt, encoding="utf-8") as f:   # định dạng ===== category (n) =====
        for line in f:
            m = re.match(r"=+\s*(.+?)\s*\(\d+\)\s*=+", line.strip())
            if m:
                cat = m.group(1)
                continue
            if line.startswith("http") and cat and not cat.startswith(("INVALID", "CHƯA CRAWL")):
                items.append({"url": line.strip(), "category": "general" if cat.startswith("LOẠI BỞI") else cat})
    return items


def tier_rows(code: str, path_jsonl: str | None = None, path_txt: str | None = None) -> list[dict]:
    """Phân tầng toàn bộ URL đã crawl của 1 hãng (trong bộ nhớ, không ghi file)."""
    seen, rows = set(), []
    for it in load(code, path_jsonl, path_txt):
        key = rel_path(it["url"])
        if key in seen:            # bambooairways.com ≡ www. ; bài VJ ở nhiều đường dẫn
            continue
        seen.add(key)
        title = it.get("title") or it.get("h1") or ""
        tier, rule = tier_of(it["url"], title, it.get("category", ""))
        rows.append({"url": it["url"], "tier": tier, "rule": rule, "title": title,
                     "crawl_category": it.get("category", "")})
    return rows


ORDER = ["policy", "service", "travel_tip", "notice", "loyalty", "promotion", "airport_guide", "route",
         "destination", "exclude", "review"]


def summary_table(counts: dict[str, Counter]) -> str:
    codes = list(counts)
    lines = ["tier".ljust(14) + "".join(c.rjust(7) for c in codes)]
    lines += [t.ljust(14) + "".join(str(counts[c][t]).rjust(7) for c in codes) for t in ORDER]
    return "\n".join(lines)


def export_csv(code: str, rows: list[dict]) -> str:
    os.makedirs(LOG_DIR, exist_ok=True)
    path = f"{LOG_DIR}/{code}_tiers.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["tier", "url", "title", "rule", "crawl_category"])
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["tier"], r["url"])))
    return path


def save_to_db(codes: list[str]) -> dict:
    """Phân tầng + upsert vào crawler_urls (dùng importer của pipeline kb)."""
    from sqlmodel import Session

    from app.database.database import engine
    from app.services.data_pipeline.kb.importer import import_tiers
    with Session(engine) as s:
        return import_tiers(s, codes)


def run(codes: list[str], csv_out: bool = True, **paths) -> dict[str, Counter]:
    """Phân tầng (và xuất CSV nếu csv_out) — giữ cho test/soát tay; lưu DB dùng save_to_db()."""
    summary: dict[str, Counter] = {}
    for code in codes:
        rows = tier_rows(code, paths.get(f"{code}_jsonl"), paths.get(f"{code}_txt"))
        if csv_out:
            export_csv(code, rows)
        summary[code] = Counter(r["tier"] for r in rows)
    return summary


if __name__ == "__main__":
    import argparse
    import logging
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="Phân tầng URL đã crawl → lưu DB (crawler_urls)")
    ap.add_argument("codes", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--csv", action="store_true", help="xuất thêm crawler_logs/{HÃNG}_tiers.csv để soát")
    ap.add_argument("--no-db", action="store_true", help="không lưu DB")
    a = ap.parse_args()
    codes = [c.upper() for c in a.codes]
    counts = run(codes, csv_out=a.csv)
    print(summary_table(counts))
    if a.csv:
        print(f"→ CSV: {LOG_DIR}/{{HÃNG}}_tiers.csv")
    if not a.no_db:
        print("→ DB crawler_urls:", save_to_db(codes))