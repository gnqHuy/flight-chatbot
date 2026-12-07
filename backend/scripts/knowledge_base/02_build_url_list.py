"""
scripts/knowledge_base/02_build_url_list.py — chốt danh sách URL cho lượt crawl mới (giai đoạn C, bước 3).

    python -m scripts.knowledge_base.02_build_url_list

Gộp 3 nguồn (cột source):
  discover  trang "ok" trong data/kb/crawl/discovered_{VN,VJ,SKYJOY}.jsonl
  old       URL cũ còn sống nhưng không trang nào dẫn tới — data/kb/crawl/old_alive_{VN,VJ}.jsonl
  manual    ngoại lệ ghi tay ở MANUAL
Bỏ / để chờ theo luật bên dưới; mọi URL bị bỏ hoặc chờ đều kèm lý do (cột note).
Đọc: các file trên. Ghi: data/kb/crawl/final_urls_{VN,VJ}.jsonl, pending_urls_VJ.jsonl (chờ người dùng chọn),
dropped_urls.jsonl (đã mở được nhưng không lấy). Không mạng, không DB.
"""
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone

from app.services.data_pipeline.config import CATEGORY_PRIORITY
from scripts.knowledge_base import url_discovery_rules as rules
from scripts.knowledge_base import paths

VJ = "https://newweb.vietjetair.com/vi"
NEWS_PIN = f"{VJ}/news/tin-tuc-1697697327504/quy-dinh-an-toan-voi-pin-sac-du-phong-khi-bay-cung-vietjet-1784606319161"
# trang thêm tay: url → (category, ghi chú)
MANUAL = {
    "VJ": {
        NEWS_PIN: ("policy", "ngoại lệ: pin sạc dự phòng nằm ở mục tin tức (denylist)"),
        f"{VJ}/pages/quy-tac-bao-hiem-1753753281965": ("service", "đang index nhưng discover thấy vùng chính rỗng — fetch thử lại"),
    },
    # D1c thêm DOT/baggage-allowance, DOT/excess-baggage (link của HUB DOT/general-info) rồi gỡ 27/11/2026: chỉ chuyển
    # hướng về travel-information/baggage/baggage-allowance-checked-baggage và …/excess-baggage (đã có trong danh sách)
    "VN": {},
}
# luật phân loại theo slug bỏ sót / nhầm → category ghi tay (khoá = mã bài hoặc đường dẫn)
CATEGORY_FIX = {
    "1754889016113": "travel_tip", "1666806805461": "travel_tip", "1711354510070": "service", "1659327017227": "service",
    "1709708449988": "loyalty", "1601128297667": "service", "1600932601668": "service", "1665998414382": "service",
    "currency-exchange": "service",
    "1667031170611": "travel_tip", "1667029810332": "travel_tip",          # thất lạc / thủ tục check-in (có chữ "sân bay")
}
# tiêu đề trang cẩm nang sân bay được giữ: sân bay Việt Nam và bài thủ tục
DOMESTIC_AIRPORT = re.compile(
    r"nội bài|tân sơn nhất|phù cát|buôn ma thuột|chu lai|cát bi|liên khương|cam ranh|phú bài|phú quốc|pleiku|thọ xuân|"
    r"trà nóc|tuy hòa|vinh, nghệ an|vân đồn|điện biên|đà nẵng|đồng hới|ở việt nam|côn đảo", re.I)
AIRPORT_PROCEDURE = re.compile(r"thất lạc|thủ tục|hoàn thuế|cửa hàng miễn thuế là gì|phòng chờ|kiểm tra an ninh", re.I)
# trang mở được nhưng không phải nội dung cần: mã bài / đường dẫn → lý do
DROP = {
    "VJ": {
        "": "trang chủ", "1675678490022": "điểm đến", "1740569202716": "tin đường bay mới", "1652290272265": "khuyến mãi",
        "1722303993445": "điểm đến", "1785297706639": "lịch bay căn cứ (dữ liệu khai thác, không phải chính sách)",
        "e-sim": "trang rỗng", "1665998414382": "bảng giá vé không phải tiếng Việt",
    },
    "VN": {"sitemap": "sơ đồ website", "plan-book/travel/travel-guide": "trang danh sách",
           "travel-information": "trang danh sách",
           # người dùng duyệt bỏ 26/11/2026: quy định ADM/ACM dành cho đại lý bán vé, không phải hành khách
           "travel-information/dot/adm-tong-hop": "chính sách cho đại lý", "travel-information/dot/adm-2": "chính sách cho đại lý",
           "lotusmiles/enews-homepage": "chỉ banner + audio bản tin (duyệt bỏ 27/11/2026)",
           # URL "từ các điểm khác – PTĐB" nhưng H1 ghi "Nội địa" và chỉ có mục giá Thương gia; giống fare-DOM-buz 8%,
           # fare-DOM-pre 10% (so dòng, D1d 27/11/2026) → không phải bản trùng, bỏ (người dùng duyệt)
           "buy-tickets-other-products/fare-conditions/fare-types/fare-others-pre": "nội dung mâu thuẫn với URL",
           # URL "VN đi các nước khác – PTĐB", H1 ghi "Việt Nam đi Châu Âu/Úc", giống fare-VN-EU-AU-pre 22% (so dòng);
           # fare-types-IBE chỉ dẫn link "các nước khác" cho Thương gia / Phổ thông, không trang nào dẫn tới (27/11/2026)
           "buy-tickets-other-products/fare-conditions/fare-types/fare-vn-others-pre": "mâu thuẫn, không rõ phạm vi"},
    "SKYJOY": {"": "trang chủ", "membership-pass-2": "trùng membership-pass",
               "skyjoy-passport": "chiến dịch khuyến mãi, chỉ có banner"},      # duyệt bỏ 27/11/2026
}
DROP_TITLE = re.compile(r"bàu trắng|tàu cao tốc đài loan|đi côn đảo giá tốt|vé máy bay tết từ đài loan|mùa dịch|"
                        r"tặng 20kg hành lý", re.I)      # cẩm nang lọt luật "thủ tục" theo từ khoá trong slug
# Khuyến cáo di chuyển: người dùng chọn 25/11/2026 — lấy bài đăng / sửa từ 2025, trừ các bài dưới (tin đã qua, bài cũ)
NOTICE_DROP = {"tin đã qua": ("f1", "tro bụi", "ogoh"), "bài trước 2025": ("bali", "lưu ý khi nhập cảnh vào hàn quốc", "perth",
                                                                          "chuyến bay đi úc")}
NOTICE_INDEX = "1662615365620"                           # trang mục lục khuyến cáo
# bản cũ của trang đang có bản mới — nạp cả hai thì 2 nguồn mâu thuẫn nhau (người dùng duyệt bỏ 25/11/2026)
OUTDATED = {
    "1602733485474": "nghi bản cũ của Điều lệ vận chuyển (bản menu dẫn tới: 1618221808366)",
    "1578325078563": "nghi bản cũ của Chính sách quyền riêng tư (bản menu: 1702461524009)",
    "1578484411205": "nghi bản cũ của Tổng đài phục vụ khách hàng (bản khác: 1706613211269)",
    "1682582823208": "thông báo chuyển SkyClub → SkyJoy (2023)", "1609390831232": "Vietjet SkyClub (chương trình đã thay bằng SkyJoy)",
}
OLD_DESTINATION = re.compile(r"bac-dao-phu-quoc|dia-diem-du-lich-nha-trang|pho-co-ha-noi|du-lich-da-lat")
IBE_POPUP = re.compile(r"fare-types-ibe/.*-popup$")
# SkyJoy: thể lệ là PDF nhúng (pdf.js), vùng chữ của trang chỉ có chân trang / danh sách phiên bản
SKYJOY_PDF = {"chuong-trinh-khach-hanh-than-thiet", "terms-conditions", "dieu-khoan-va-dieu-kien",
              "dieu-khoan-va-dieu-kien/dieu-khoan-va-dieu-kien-2", "dieu-khoan-va-dieu-kien-su-dung-vi-skypay",
              "chinh-sach-bao-mat-va-chia-se-thong-tin"}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    final: dict[str, dict[str, dict]] = {"VN": {}, "VJ": {}}
    pending, dropped = [], []
    for code in ("VN", "VJ", "SKYJOY"):
        for row in _candidates(code):
            verdict, reason = decide(code, row)
            row["note"] = "; ".join(part for part in (row.get("note", ""), reason) if part)
            airline = rules.AIRLINE[code]
            if verdict == "keep":
                final[airline].setdefault(rules.article_key(code, row["url"]), row)
            else:
                (pending if verdict == "pending" else dropped).append({"airline": airline, **row})
    for airline, rows in final.items():
        _write(paths.CRAWL_DIR / f"final_urls_{airline}.jsonl", list(rows.values()))
    _write(paths.CRAWL_DIR / "pending_urls_VJ.jsonl", pending)
    _write(paths.CRAWL_DIR / "dropped_urls.jsonl", dropped)
    _report(final, pending, dropped)
    return 0


def decide(code: str, row: dict) -> tuple[str, str]:
    """→ ("keep" | "pending" | "drop", lý do)."""
    key = rules.article_key(code, row["url"])
    path = rules.rel_path(code, row["url"])
    title = row.get("h1") or row.get("title") or ""
    if row["source"] == "manual":
        return "keep", ""
    if key in DROP.get(code, {}):
        return "drop", DROP[code][key]
    if code == "VN" and row["source"] == "old" and IBE_POPUP.search(path):
        return "drop", "popup giá vé IBE"
    if code == "VJ":
        return _decide_vj(row, key, path, title)
    if code == "SKYJOY" and path in SKYJOY_PDF:
        return "keep", "nội dung là PDF nhúng — cần đọc PDF"
    return "keep", ""


def _decide_vj(row: dict, key: str, path: str, title: str) -> tuple[str, str]:
    if row["category"] == "notice":
        return _decide_notice(key, title)
    if key in OUTDATED:
        return "drop", OUTDATED[key]
    if row["source"] == "old" and OLD_DESTINATION.search(path):
        return "drop", "điểm đến lọt luật phân loại cũ"
    if row["category"] == "airport_guide":
        if not (DOMESTIC_AIRPORT.search(title) or AIRPORT_PROCEDURE.search(title)):
            return "drop", "cẩm nang sân bay nước ngoài"
        return "keep", ""
    if DROP_TITLE.search(title):
        return "drop", "không phải cẩm nang thủ tục"
    return "keep", ""


def _decide_notice(key: str, title: str) -> tuple[str, str]:
    if key == NOTICE_INDEX:
        return "drop", "trang mục lục khuyến cáo"
    for reason, words in NOTICE_DROP.items():
        if any(word in title.lower() for word in words):
            return "drop", f"khuyến cáo: {reason}"
    return "keep", ""


def _candidates(code: str) -> list[dict]:
    """Dòng ứng viên đã bổ sung category, tier, orphan, source; mỗi trang 1 dòng (chuyển hướng → trang đích)."""
    rows = []
    for row in _read(paths.discovered(code)):
        if row["status"] == "ok":
            # chuyển hướng → lấy trang đích
            rows.append(_enrich(code, {**row, "url": row["canonical_url"], "requested_url": row["url"]}, "discover",
                                row["found_via"] == "sitemap"))
    if code != "SKYJOY":
        rows += [_enrich(code, row, "old", True) for row in _read(paths.CRAWL_DIR / f"old_alive_{code}.jsonl")]
    if code in MANUAL:
        opened = {row["url"]: row for row in _read(paths.discovered(code))}
        for url, (category, note) in MANUAL[code].items():
            base = opened.get(url, {"url": url, "canonical_url": url, "found_via": "manual", "parent": "", "depth": None})
            rows.append(_enrich(code, {**base, "category_guess": category, "note": note}, "manual", False))
    return rows


def _enrich(code: str, row: dict, source: str, orphan: bool) -> dict:
    key = rules.article_key(code, row["url"])
    category = CATEGORY_FIX.get(key) or row.get("category_guess") or rules.category_and_tier(code, row["url"])[0]
    return {**row, "group": rules.group_of(code, row["url"]), "category": category, "tier": CATEGORY_PRIORITY.get(category, 9),
            "orphan": orphan, "source": source}


def posted_at(url: str) -> str:
    """Ngày đăng bài VJ = mã bài (mili giây, 13 chữ số đầu)."""
    match = rules.ARTICLE_ID.search(url)
    if not match:
        return ""
    return datetime.fromtimestamp(int(match.group(1)[:13]) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


# ── đọc / ghi / báo cáo ───────────────────────────────────────────────────────────────────────────────────────

def _read(path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write(path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _report(final: dict, pending: list[dict], dropped: list[dict]) -> None:
    for airline, rows in final.items():
        table = Counter((row["group"], row["tier"], row["category"], row["orphan"]) for row in rows.values())
        print(f"== {airline}: {len(rows)} URL; nguồn {dict(Counter(row['source'] for row in rows.values()))}; "
              f"orphan {sum(row['orphan'] for row in rows.values())}")
        for (group, tier, category, orphan), count in sorted(table.items()):
            print(f"{airline} | {group} | {tier} {category} | {'orphan' if orphan else ''} | {count}")
    print("== chờ:", dict(Counter(row["note"] for row in pending)))
    print("== bỏ:", dict(Counter((row["airline"], row["note"]) for row in dropped)))


if __name__ == "__main__":
    sys.exit(main())
