"""
Kiểm tra: từ RIÊNG trang https://www.vietnamairlines.com/vn/vi/monthly-offers, code lấy được những khuyến mãi nào.

Đối chiếu TỪNG THẺ hiển thị trên trang (mọi mục: Tổng hợp ưu đãi + các tab, Ưu đãi thanh toán, Đặt xe, Độc quyền,
lịch Ưu đãi hàng tuần) với kết quả của promo_lists.parse_links — hàm mà `run promo` dùng thật:
  • TRANG  : thẻ có link trang đích → URL đưa vào bước fetch
  • POPUP  : thẻ chỉ có popup "Xem chi tiết" → nội dung popup thành 1 "trang" riêng, URL .../monthly-offers#<slug>
  • BỎ     : kèm lý do (hết hạn, popup quá ngắn, link ngoài site…)

    python -m app.services.data_pipeline.tools.check_vn_offers                    # mở trang thật (trình duyệt)
    python -m app.services.data_pipeline.tools.check_vn_offers --show             # + in nội dung từng popup
    python -m app.services.data_pipeline.tools.check_vn_offers --db               # + đối chiếu với DB
    python -m app.services.data_pipeline.tools.check_vn_offers --html promo_list_VN_0.html   # từ HTML đã lưu

KHÔNG ghi DB.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from app.services.data_pipeline.discovery.promo_lists import (
    INLINE_MIN_CHARS, INLINE_WITH_CTA_MIN_CHARS, collect_raw, normalize_promo_url, parse_links, raw_from_html,
    slugify, vn_is_active, vn_promotion_items)
from app.services.data_pipeline.discovery.sites import SITES

PAGE = "https://www.vietnamairlines.com/vn/vi/monthly-offers"
W = 110


def _txt(html: str) -> str:
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)


def _section(card) -> str:
    """Tên mục chứa thẻ: tiêu đề khối + tên tab (Tổng hợp ưu đãi có 3 tab)."""
    title = ""
    p = card
    for _ in range(12):
        p = p.parent
        if p is None:
            break
        t = p.select_one(".cmp-title__text, .cmp-title")
        if t:
            title = t.get_text(" ", strip=True)
            break
    tab = card.find_parent(attrs={"role": "tabpanel"})
    if tab and tab.get("data-cmp-data-layer"):
        try:
            name = next(iter(json.loads(tab["data-cmp-data-layer"]).values())).get("dc:title")
            title = f"{title} › {name}" if name else title
        except (ValueError, StopIteration, AttributeError):
            pass
    return title or "?"


def page_cards(html: str) -> list[dict]:
    """Mọi thẻ khuyến mãi hiển thị trên trang (bỏ trùng: carousel lặp thẻ)."""
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for c in soup.select(".cmp-promotion-list__promotion-card"):
        title = re.sub(r"\s+", " ", c.get("data-title") or "").strip()
        sec = _section(c)
        if not title or (sec, title) in seen:
            continue
        seen.add((sec, title))
        desc = c.select_one(".cmp-promotion-list__shortDescription")
        out.append({"section": sec, "title": title, "dates": re.sub(r"\s+", " ", c.get("data-effective-date") or ""),
                    "cta": (c.get("data-cta-direct") or "").strip(), "popup_chars": len(_txt(str(desc))) if desc else 0})
    for c in soup.select(".promotion-calendar-card"):
        t = c.select_one(".promotion-calendar-card__title")
        a = c.select_one("a.promotion-calendar-card__cta")
        d = c.select_one(".promotion-calendar-card__desc")
        title = t.get_text(" ", strip=True) if t else (d.get_text(" ", strip=True)[:50] if d else "")
        key = ("ƯU ĐÃI HÀNG TUẦN", title, a.get("href") if a else None)
        if not title or key in seen:
            continue
        seen.add(key)
        out.append({"section": "ƯU ĐÃI HÀNG TUẦN (lịch)", "title": title, "dates": "",
                    "cta": (a.get("href") or "").strip() if a else "", "popup_chars": 0,
                    "desc": d.get_text(" ", strip=True) if d else ""})
    return out


def _verdict(card: dict, json_item: dict | None, pages: set[str], inline: dict[str, dict], now, cfg) -> list[str]:
    got = []
    cta = normalize_promo_url(card["cta"], PAGE, cfg) if card["cta"] else None
    if cta and cta in pages:
        got.append(f"TRANG  → {cta}")
    slug = f"{PAGE}#{slugify(card['title'])}"
    if slug in inline:
        got.append(f"POPUP  → {slug}  ({len(_txt(inline[slug]['html']))} ký tự)")
    if got:
        return got
    if json_item is not None and not vn_is_active(json_item, now):
        return [f"BỎ     · đã hết hạn / chưa tới ngày hiển thị ({json_item.get('effectiveEndDate')})"]
    if card["cta"] and not cta:
        return [f"BỎ     · link ngoài site hoặc không phải trang: {card['cta'][:70]}"]
    if not card["cta"] and card["section"].startswith("ƯU ĐÃI HÀNG TUẦN"):
        return ["BỎ     · ô trống trên lịch (chưa có ưu đãi, không có link)"]
    need = INLINE_WITH_CTA_MIN_CHARS if cta else INLINE_MIN_CHARS
    if card["popup_chars"] < need and not cta:
        return [f"BỎ     · không có link, popup chỉ {card['popup_chars']} ký tự (< {need})"]
    return ["BỎ     · ?? (không khớp — cần xem lại)"]


async def _live() -> dict:
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            return await collect_raw(browser, "VN", PAGE)
        finally:
            await browser.close()


def _db_status(urls: list[str]) -> dict[str, str]:
    from sqlmodel import Session, select

    import app.database.models  # noqa: F401
    from app.database.database import engine
    from app.database.models.crawler_staging import CrawlerStaging
    from app.database.models.crawler_url import CrawlerUrl
    from app.database.models.flight_promotion import FlightPromotion
    out = {}
    with Session(engine) as s:
        for u in s.exec(select(CrawlerUrl).where(CrawlerUrl.url.in_(urls))):
            st = s.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == u.id)).first()
            fp = s.exec(select(FlightPromotion).where(FlightPromotion.url_id == u.id)).first()
            out[u.url] = (f"DB: {u.category}/{u.kind}{'' if u.is_active else ' ĐÃ TẮT'} · "
                          f"{st.status if st else 'chưa có staging'} · {st.n_chunks if st else 0} chunk · "
                          f"flight_promotions {'✓' if fp else '✗'}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Code lấy được những khuyến mãi nào từ trang monthly-offers của VN")
    ap.add_argument("--html", help="đọc từ file HTML đã lưu thay vì mở trang thật")
    ap.add_argument("--show", action="store_true", help="in nội dung từng popup (đúng chữ bước extract nhận)")
    ap.add_argument("--db", action="store_true", help="đối chiếu với crawler_urls / staging / flight_promotions")
    a = ap.parse_args()

    raw = raw_from_html("VN", PAGE, open(a.html, encoding="utf-8").read()) if a.html else asyncio.run(_live())
    now = datetime.now(timezone.utc)
    cfg = SITES["VN"]
    found = parse_links("VN", PAGE, raw["cards"], raw["all_links"], raw["blobs"], now)
    pages = {x for x in found if isinstance(x, str)}
    inline = {x["url"]: x for x in found if isinstance(x, dict)}
    items = {}
    for blob in raw["blobs"]:
        try:
            for it in vn_promotion_items(json.loads(blob) if isinstance(blob, str) else blob):
                items.setdefault(re.sub(r"\s+", " ", it.get("title") or "").strip(), it)
        except ValueError:
            continue
    cards = page_cards(raw["html"])
    db = _db_status(sorted(pages | set(inline))) if a.db else {}

    print(f"{'═' * W}\nTRANG {PAGE}\n{len(cards)} thẻ trên trang · JSON có {len(items)} khuyến mãi "
          f"(gồm cả hết hạn) · code lấy được {len(pages)} TRANG + {len(inline)} POPUP\n{'═' * W}")
    covered: set[str] = set()
    sec = None
    n_ok = 0
    for c in cards:
        if c["section"] != sec:
            sec = c["section"]
            print(f"\n■ {sec}")
        v = _verdict(c, items.get(c["title"]), pages, inline, now, cfg)
        ok = not v[0].startswith("BỎ")
        n_ok += ok
        print(f"  {'✓' if ok else '✗'} {c['title'][:85]}" + (f"   [{c['dates']}]" if c["dates"] else ""))
        for line in v:
            url = line.split("→ ")[-1].split("  (")[0] if "→" in line else None
            covered.add(url or "")
            print(f"      {line}")
            if url and url in db:
                print(f"      {db[url]}")
            elif url and a.db:
                print("      DB: CHƯA CÓ")
            if a.show and url in inline:
                from app.services.data_pipeline.parsing import html_to_lines
                lines, _, _ = html_to_lines(inline[url]["html"], "VN", url)
                for ln in lines:
                    print(f"        │ {ln.text}")
    extra = sorted(x for x in pages | set(inline) if x not in covered)
    if extra:
        print(f"\n■ Lấy được nhưng KHÔNG ứng với thẻ nào đang hiển thị ({len(extra)}) — vd JSON có, giao diện ẩn")
        for x in extra:
            print(f"    {x}" + (f"   {db[x]}" if x in db else ""))
    print(f"\n{'═' * W}\nKẾT QUẢ: {n_ok}/{len(cards)} thẻ trên trang được lấy · "
          f"{len(cards) - n_ok} bỏ (lý do ở trên) · tổng {len(pages)} URL để fetch + {len(inline)} popup")


if __name__ == "__main__":
    main()
