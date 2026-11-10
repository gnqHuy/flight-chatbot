"""Phân loại (category) các trang đã crawl → biết trang nào là chính sách, dịch vụ, khuyến mãi, cẩm nang...

Không cần crawl lại: đọc crawler_logs/{HÃNG}_all.jsonl (url, title, h1, …). Chỉ dựa vào URL + tiêu đề.

    python -m app.services.data_pipeline.discovery.categorize VN VJ QH          # → lưu thẳng vào DB (crawler_urls)
    python -m app.services.data_pipeline.discovery.categorize VN --csv          # + xuất CSV để soát bằng Excel
    python -m app.services.data_pipeline.discovery.categorize VN --no-db --csv  # chỉ xuất CSV, không đụng DB
    (discovery/discover.py tự gọi bước này + lưu DB khi crawl xong.)

Loại trang (category) và cách dùng ở giai đoạn 2:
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
import unicodedata
from collections import Counter
from urllib.parse import unquote, urlparse

LOG_DIR = "crawler_logs"

# ── Luật theo đường dẫn: (category, regex) — duyệt theo thứ tự, khớp đầu tiên thắng ──────────────
# Đường dẫn đã bỏ host + tiền tố ngôn ngữ (/vn/vi/, /vi/), chữ thường, đã giải mã %xx, bỏ hậu tố -1234567890123.
DOC = r"\.(pdf|docx?|xlsx?|pptx?)$"
# Tài liệu (PDF/Word/Excel…) và kho tài nguyên AEM của VN (/content/dam/…): KHÔNG tải/trích riêng.
# Link tới chúng được giữ nguyên trong nội dung trang HTML chứa link (extractor) để chatbot đưa cho người dùng.
DOC_OR_ASSET = r"\.(pdf|docx?|xlsx?|pptx?)$|(^|/)content/dam/"
RULES: list[tuple[str, str]] = [
    # 1) Loại chắc chắn
    ("exclude", r"covid|chao-?gia|chào giá|moi-thau|đấu thầu|dau-thau|thu-moi"),
    ("exclude", r"^(vietnam-airlines/(press-room/(?!travel-advisory|news|press-release)|trach-nhiem-xa-hoi|procurement|about|"
                r"investor|careers?|tuyen-dung)|cargo/|bamboo-airways/(awards|about-us|press-release|our-fleet|"
                r"for-agency)|for-agency/|https?:)"),
    ("exclude", r"_msm_moved|/test-|/404$|(^|/)dashboard(/|$)|my-profile|my-account|(^|/)account(/|$)"),
    # trang biểu mẫu / đăng nhập (không có nội dung): đăng ký, quên/đặt lại mật khẩu, đăng nhập đối tác.
    # Bài HƯỚNG DẪN (how-to-reset-password-…, how-to-register-…) không khớp vì đoạn path không bắt đầu bằng các từ này.
    # lotusmiles/white-label/: bản nhúng trong app đối tác, trùng nội dung Lotusmiles chính, không có tiêu đề.
    ("exclude", r"(^|/)(login[^/]*|[^/]*-login|forgot-password[^/]*|reset-password[^/]*|change-password[^/]*|"
                r"enroll-(new|corporate|agent)|register-(vip|detail)[^/]*|login-vip[^/]*|[a-z-]*cobrand[a-z-]*-register)$|"
                r"(^|/)lotusmiles/white-label(/|$)"),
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
# VN: thông báo khai thác / chính sách mới đăng cả ở news-vna lẫn press-release (vd "bộ điều kiện hành lý mới")
NEWS = re.compile(r"(^|/)(vietnam-airlines/press-room/(news[^/]*|press-release)|bamboo-airways/news|bambooairways/news|"
                  r"news/tin-tuc|tin-tuc)(/|$)")
NEWS_NOTICE = re.compile(r"thong-bao|travel-notice|notice|announce[a-z]*|relocat[a-z]*|terminal|check-in|"
                         r"anh-huong|affected|typhoon|suong-mu|chuyen-doi|nha-ga|quay-(lam-)?thu-tuc|doi-quay|"
                         r"lich-bay|tam-ngung|dieu-chinh|thay-doi|schedule-change|vneid|can-cuoc|huy-chuyen|"
                         r"anh-huong-khai-thac|san-bay-moi|codeshare|lien-danh")
NEWS_POLICY = re.compile(r"dieu-kien|quy-dinh|chinh-sach|sua-doi|bo-sung|hanh-ly|baggage|fare|hoan-thue")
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

# Từ khoá dự phòng (path + tiêu đề) khi không luật nào ở trên khớp.
# Duyệt theo thứ tự, khớp đầu tiên thắng.
KEYWORD_FALLBACK: list[tuple[str, re.Pattern]] = [(t, re.compile(rf"{_B}({rx}){_E}")) for t, rx in [
    ("travel_tip", r"(huong-dan-)?(lam-)?thu-tuc|visa|nhap-canh|xuat-canh|ho-chieu"),
    ("loyalty", r"skyclub|hoi-vien|khach-hang-than-thiet|member[a-z-]*|familyaccount|enrol[a-z]*"),
    ("policy", r"thu-cung|pet|tre-em|children|kids|bay-mot-minh|hang-ghe|hang-pho-thong[a-z-]*|sinh-trac[a-z-]*|"
               r"dinh-danh"),
    ("promotion", r"uu-dai|khuyen-mai|giam-gia|flash-sale|deal|promo[a-z-]*|gia-re|san-ve|[a-z-]*-offers?|"
                  r"ve(-bay)?-0-dong|0-dong|loc-vang|happy-return|bay-truoc-tra-sau|mo-ban-som"),
    ("airport_guide", r"san-bay-[a-z-]+-dia-chi[a-z-]*"),
    ("service", r"booking|dat-ve|ticket[a-z-]*|ma-dat-cho|feed-?back|lien-he|contact|ngoai-te|doi-tien|travel-safe|"
                r"experience|request-support|call-center|flightschedule[0-9]*|tong-dai[a-z-]*|"
                r"trung-tam-phuc-vu[a-z-]*|phong-ban-ve|dai-ly-ban-ve|dat-cho-cho-doan|khach-hang-doanh-nghiep|"
                r"hang-mien-thue|e-sim|esim|tra-gop|san-bay-va-nha-ga[a-z-]*"),
    ("destination", r"cam-nang[a-z-]*|du-lich|kinh-nghiem|dia-diem|travel-info[a-z-]*|mua-nao-dep|co-gi-choi|"
                    r"an-gi|mon-an|dac-san|hai-san|canh-dep|nghi-duong|cho-dem|nha-hang|quan-ca-phe|di-tich|"
                    r"nha-tho|chua|thi-tran|phuot|tour|bai-bien|ban-cat-cat|mua-nuoc-noi"),
]]



def rel_path(url: str) -> str:
    p = unquote(urlparse(url.strip()).path).lower()
    p = re.sub(r"^/(vn/vi|vi|vi-vn)(/|$)", "/", p).strip("/")
    p = re.sub(r"-\d{10,}(?=/|$)", "", p)  # mã bài VJ
    return p


def _fold(s: str) -> str:
    """Tiêu đề → không dấu, nối "-" (để khớp cùng regex với path: "Thông báo" → "thong-bao")."""
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def category_of(url: str, title: str = "") -> str:
    p = rel_path(url)
    text = f"{p} {_fold(title)}"
    if re.search(DOC_OR_ASSET, p):
        return "exclude"                                  # tài liệu: chỉ giữ link trong trang
    category, from_news = _match(p, text, bool(re.search(DOC, p)))
    if category == "notice" or from_news:                 # thông báo / tin có năm trong URL, quá cũ → bỏ
        m = re.search(r"/(20\d\d)/", f"/{p}/")
        if m and CURRENT_YEAR - int(m.group(1)) > NOTICE_MAX_AGE_YEARS:
            return "exclude"
    return category


def _match(p: str, text: str, is_doc: bool) -> tuple[str, bool]:
    """→ (category, có phải mục tin tức không)."""
    for category, rx in RULES[:6]:                  # loại chắc chắn; thông báo khai thác, chặng bay, sân bay
        if re.search(rx, p):
            return category, False
    if NEWS.search(p):
        if NEWS_CORP.search(text):
            return "exclude", True                  # tin doanh nghiệp
        for category, rx in (("notice", NEWS_NOTICE), ("policy", NEWS_POLICY), ("promotion", NEWS_PROMO)):
            if rx.search(text):
                return category, True
        return "exclude", True
    if GUIDE.search(p):
        if AIRPORT_IN_GUIDE.search(text):
            return "airport_guide", False
        return ("travel_tip" if PROCEDURE.search(text) else "destination"), False
    for category, rx in RULES[6:]:
        if re.search(rx, p if category != "service" else text):
            return category, False
    if is_doc:
        return "review", False
    for category, rx in KEYWORD_FALLBACK:
        if rx.search(text):
            return category, False
    return "review", False


def load(code: str, path_jsonl: str | None = None) -> list[dict]:
    with open(path_jsonl or f"{LOG_DIR}/{code}_all.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def origin_of(it: dict) -> str:
    """Nguồn gốc 1 dòng trong {HÃNG}_all.jsonl (discovery/discover.py ghi 3 loại vào cùng file):
    opened   — trang đã MỞ và hợp lệ (có title/h1; trang 404/soft-404 đã bị loại, không có trong file)
    unopened — chỉ THẤY link (từ sitemap, link trong trang, Wayback/Common Crawl) nhưng CHƯA mở → chưa biết còn sống
    document — file PDF/Word… (không mở lúc discovery)"""
    if it.get("kind") == "document":
        return "document"
    return "opened" if ("title" in it or "h1" in it) else "unopened"


HOST_RANK = {"newweb.vietjetair.com": 2}   # bản thử nghiệm site mới của VJ → chỉ dùng khi không có bản www


def _keep_score(it: dict) -> tuple:
    """Trong các URL trùng nhau, bản nào được giữ (nhỏ hơn = tốt hơn):
    đã mở > tài liệu > chưa mở; host www. > không www > newweb.; không query; URL ngắn hơn."""
    u = urlparse(it["url"])
    host = u.netloc.lower()
    origin_rank = {"opened": 0, "document": 1, "unopened": 2}[origin_of(it)]
    host_rank = HOST_RANK.get(host, 0 if host.startswith("www.") else 1)
    return origin_rank, host_rank, bool(u.query), len(it["url"]), it["url"]


def category_rows(code: str, path_jsonl: str | None = None) -> list[dict]:
    """Phân loại toàn bộ URL đã crawl của 1 hãng (trong bộ nhớ, không ghi file).

    Bỏ trùng theo rel_path(): coi là MỘT trang khi chỉ khác host (www / không www / newweb.), tiền tố ngôn ngữ
    (/vn/vi, /vi, /vi-vn), chữ hoa-thường, query string (?…), #…, %-encode, hoặc mã số bài cuối URL của VJ.
    Mỗi nhóm trùng giữ 1 bản theo _keep_score (bản cũ giữ bản ĐẦU TIÊN trong file — file sắp theo chữ cái nên
    "https://newweb…" luôn thắng "https://www…" và link chưa mở có thể thắng trang đã mở)."""
    items = load(code, path_jsonl)
    best: dict[str, dict] = {}
    n_dupes = 0
    for it in items:
        if not (it.get("url") or "").strip():
            continue
        key = rel_path(it["url"])
        if key in best:
            n_dupes += 1
            if _keep_score(it) < _keep_score(best[key]):
                best[key] = it
        else:
            best[key] = it
    rows = []
    for it in sorted(best.values(), key=lambda x: x["url"]):
        title = it.get("title") or it.get("h1") or ""
        rows.append({"url": it["url"], "category": category_of(it["url"], title), "title": title,
                     "origin": origin_of(it)})
    __import__("logging").getLogger("kb").info(
        "[import] %s: %d dòng trong file → %d URL sau khi bỏ %d bản trùng", code, len(items), len(rows), n_dupes)
    return rows


ORDER = ["policy", "service", "travel_tip", "notice", "loyalty", "promotion", "airport_guide", "route",
         "destination", "exclude", "review"]


def summary_table(counts: dict[str, Counter]) -> str:
    codes = list(counts)
    lines = ["category".ljust(14) + "".join(c.rjust(7) for c in codes)]
    lines += [t.ljust(14) + "".join(str(counts[c][t]).rjust(7) for c in codes) for t in ORDER]
    return "\n".join(lines)


def export_csv(code: str, rows: list[dict]) -> str:
    os.makedirs(LOG_DIR, exist_ok=True)
    path = f"{LOG_DIR}/{code}_categories.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["category", "url", "title"], extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["category"], r["url"])))
    return path


def save_to_db(codes: list[str]) -> dict:
    """Phân loại + upsert vào crawler_urls (dùng importer của pipeline kb)."""
    from sqlmodel import Session

    from app.database.database import engine
    from app.services.data_pipeline.options import PipelineOptions
    from app.services.data_pipeline.steps.importer import import_categories
    with Session(engine) as s:
        return import_categories(s, PipelineOptions(airlines=codes))


def run(codes: list[str], csv_out: bool = True, **paths) -> dict[str, Counter]:
    """Phân loại (và xuất CSV nếu csv_out) — giữ cho test/soát tay; lưu DB dùng save_to_db()."""
    summary: dict[str, Counter] = {}
    for code in codes:
        rows = category_rows(code, paths.get(f"{code}_jsonl"))
        if csv_out:
            export_csv(code, rows)
        summary[code] = Counter(r["category"] for r in rows)
    return summary


if __name__ == "__main__":
    import argparse
    import logging
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="phân loại URL đã crawl → lưu DB (crawler_urls)")
    ap.add_argument("codes", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--csv", action="store_true", help="xuất thêm crawler_logs/{HÃNG}_categories.csv để soát")
    ap.add_argument("--no-db", action="store_true", help="không lưu DB")
    a = ap.parse_args()
    codes = [c.upper() for c in a.codes]
    counts = run(codes, csv_out=a.csv)
    print(summary_table(counts))
    if a.csv:
        print(f"→ CSV: {LOG_DIR}/{{HÃNG}}_categories.csv")
    if not a.no_db:
        print("→ DB crawler_urls:", save_to_db(codes))
