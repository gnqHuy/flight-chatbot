"""
Soát luồng khuyến mãi (chỉ đọc).

promo_status      — mỗi khuyến mãi trong DB đi tới bước nào + dòng flight_promotions.
    Khuyến mãi có chunk nhưng KHÔNG có dòng flight_promotions = LLM trả promo = null (không nhận ra là 1 chương
    trình cụ thể, vd trang tổng hợp) → chatbot vẫn tìm được qua Qdrant, nhưng không tự gợi ý khi tìm chuyến bay.

vn_offer_coverage — từ RIÊNG trang https://www.vietnamairlines.com/vn/vi/monthly-offers, code lấy được khuyến mãi nào.
    Đối chiếu TỪNG THẺ hiển thị trên trang (mọi mục: Tổng hợp ưu đãi + các tab, Ưu đãi thanh toán, Đặt xe, Độc quyền,
    lịch Ưu đãi hàng tuần) với kết quả của promo_lists.parse_links — hàm mà `run promo` dùng thật:
      • TRANG  : thẻ có link trang đích → URL đưa vào bước fetch
      • POPUP  : thẻ chỉ có popup "Xem chi tiết" → nội dung popup thành 1 "trang" riêng, URL .../monthly-offers#<slug>
      • BỎ     : kèm lý do (hết hạn, popup quá ngắn, link ngoài site…)
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from bs4 import BeautifulSoup
from sqlmodel import Session, func, select

import app.database.models  # noqa: F401
from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.discovery.promo_lists import (
    INLINE_MIN_CHARS, INLINE_WITH_CTA_MIN_CHARS, collect_raw, normalize_promo_url, parse_links, slugify, vn_is_active,
    vn_promotion_items)
from app.services.data_pipeline.discovery.sites import SITES
from app.services.data_pipeline.parsing import html_to_lines

VN_OFFERS_PAGE = "https://www.vietnamairlines.com/vn/vi/monthly-offers"


# ── trạng thái khuyến mãi trong DB ────────────────────────────────────────────────────────────────────────────

@dataclass
class PromoStatus:
    url: str
    kind: str
    is_active: bool
    title: str | None
    state: str                       # INDEXED | SKIPPED (EXPIRED) | ERROR (format: …) | CHƯA TẢI …
    n_chunks: int
    promotion: dict | None           # dòng flight_promotions (model_dump), None = không có


@dataclass
class AirlinePromos:
    code: str
    include_off: bool
    promos: list[PromoStatus]
    n_promotions: int                # số dòng flight_promotions của các URL trên
    states: dict[str, int]           # đếm theo từ đầu của state


def promo_status(s: Session, airlines: list[str], url_part: str | None = None,
                 include_off: bool = False) -> list[AirlinePromos]:
    out = []
    for code in [c.upper() for c in airlines]:
        airline = s.exec(select(Airline).where(Airline.code == code)).first()
        if not airline:
            continue
        q = (select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)
             .where(CrawlerUrl.category == "promotion").order_by(CrawlerUrl.kind, CrawlerUrl.url))
        if not include_off:
            q = q.where(CrawlerUrl.is_active == True)  # noqa: E712
        if url_part:
            q = q.where(CrawlerUrl.url.contains(url_part))
        urls = s.exec(q).all()
        ids = [u.id for u in urls]
        n_chunks = dict(s.exec(select(KbChunk.url_id, func.count()).where(KbChunk.url_id.in_(ids))
                               .group_by(KbChunk.url_id)).all()) if urls else {}
        promos = {p.url_id: p for p in s.exec(select(FlightPromotion).where(FlightPromotion.url_id.in_(ids)))} \
            if urls else {}
        states: Counter = Counter()
        rows = []
        for u in urls:
            st = s.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == u.id)).first()
            state = st.status if st else "CHƯA TẢI"
            if st and st.status == "SKIPPED":
                state += f" ({st.skip_reason})"
            elif st and st.status == "ERROR":
                state += f" ({st.error_stage}: {(st.error_message or '')[:60]})"
            states[state.split(" ")[0]] += 1
            p = promos.get(u.id)
            rows.append(PromoStatus(url=u.url, kind=u.kind, is_active=u.is_active, title=u.title, state=state,
                                    n_chunks=n_chunks.get(u.id, 0), promotion=p.model_dump() if p else None))
        out.append(AirlinePromos(code=code, include_off=include_off, promos=rows, n_promotions=len(promos),
                                 states=dict(states)))
    return out


# ── đối chiếu trang monthly-offers của VN ─────────────────────────────────────────────────────────────────────

@dataclass
class OfferCard:
    section: str
    title: str
    dates: str
    cta: str
    popup_chars: int
    desc: str = ""


@dataclass
class CardVerdict:
    card: OfferCard
    lines: list[str]                 # "TRANG  → url" / "POPUP  → url  (n ký tự)" / "BỎ     · lý do"

    @property
    def ok(self) -> bool:
        return not self.lines[0].startswith("BỎ")


@dataclass
class OfferCoverage:
    page: str
    n_json_items: int                # số khuyến mãi trong JSON data-promotion (gồm cả hết hạn)
    pages: set[str]                  # URL trang đích code lấy được
    inline: dict[str, dict]          # URL popup → {"url", "title", "html"}
    cards: list[CardVerdict]
    extra: list[str]                 # lấy được nhưng không ứng với thẻ nào đang hiển thị
    popup_lines: dict[str, list[str]] = field(default_factory=dict)   # URL popup → dòng chữ bước extract nhận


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


def vn_offer_cards(html: str) -> list[OfferCard]:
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
        out.append(OfferCard(section=sec, title=title, dates=re.sub(r"\s+", " ", c.get("data-effective-date") or ""),
                             cta=(c.get("data-cta-direct") or "").strip(),
                             popup_chars=len(_txt(str(desc))) if desc else 0))
    for c in soup.select(".promotion-calendar-card"):
        t = c.select_one(".promotion-calendar-card__title")
        a = c.select_one("a.promotion-calendar-card__cta")
        d = c.select_one(".promotion-calendar-card__desc")
        title = t.get_text(" ", strip=True) if t else (d.get_text(" ", strip=True)[:50] if d else "")
        key = ("ƯU ĐÃI HÀNG TUẦN", title, a.get("href") if a else None)
        if not title or key in seen:
            continue
        seen.add(key)
        out.append(OfferCard(section="ƯU ĐÃI HÀNG TUẦN (lịch)", title=title, dates="",
                             cta=(a.get("href") or "").strip() if a else "", popup_chars=0,
                             desc=d.get_text(" ", strip=True) if d else ""))
    return out


def _verdict(card: OfferCard, json_item: dict | None, pages: set[str], inline: dict[str, dict], now,
             cfg) -> list[str]:
    got = []
    cta = normalize_promo_url(card.cta, VN_OFFERS_PAGE, cfg) if card.cta else None
    if cta and cta in pages:
        got.append(f"TRANG  → {cta}")
    slug = f"{VN_OFFERS_PAGE}#{slugify(card.title)}"
    if slug in inline:
        got.append(f"POPUP  → {slug}  ({len(_txt(inline[slug]['html']))} ký tự)")
    if got:
        return got
    if json_item is not None and not vn_is_active(json_item, now):
        return [f"BỎ     · đã hết hạn / chưa tới ngày hiển thị ({json_item.get('effectiveEndDate')})"]
    if card.cta and not cta:
        return [f"BỎ     · link ngoài site hoặc không phải trang: {card.cta[:70]}"]
    if not card.cta and card.section.startswith("ƯU ĐÃI HÀNG TUẦN"):
        return ["BỎ     · ô trống trên lịch (chưa có ưu đãi, không có link)"]
    need = INLINE_WITH_CTA_MIN_CHARS if cta else INLINE_MIN_CHARS
    if card.popup_chars < need and not cta:
        return [f"BỎ     · không có link, popup chỉ {card.popup_chars} ký tự (< {need})"]
    return ["BỎ     · ?? (không khớp — cần xem lại)"]


def verdict_url(line: str) -> str | None:
    """URL trong 1 dòng kết luận ("TRANG  → url", "POPUP  → url  (…)"); dòng BỎ → None."""
    return line.split("→ ")[-1].split("  (")[0] if "→" in line else None


async def fetch_vn_offers_raw() -> dict:
    """Mở trang monthly-offers thật bằng trình duyệt → raw (như promo_lists.raw_from_html)."""
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            return await collect_raw(browser, "VN", VN_OFFERS_PAGE)
        finally:
            await browser.close()


def vn_offer_coverage(raw: dict, now: datetime) -> OfferCoverage:
    """raw: promo_lists.raw_from_html("VN", VN_OFFERS_PAGE, html) hoặc fetch_vn_offers_raw()."""
    found = parse_links("VN", VN_OFFERS_PAGE, raw["cards"], raw["all_links"], raw["blobs"], now)
    pages = {x for x in found if isinstance(x, str)}
    inline = {x["url"]: x for x in found if isinstance(x, dict)}
    items: dict[str, dict] = {}
    for blob in raw["blobs"]:
        try:
            for it in vn_promotion_items(json.loads(blob) if isinstance(blob, str) else blob):
                items.setdefault(re.sub(r"\s+", " ", it.get("title") or "").strip(), it)
        except ValueError:
            continue
    cfg = SITES["VN"]
    verdicts = [CardVerdict(c, _verdict(c, items.get(c.title), pages, inline, now, cfg))
                for c in vn_offer_cards(raw["html"])]
    covered = {verdict_url(line) or "" for v in verdicts for line in v.lines}
    return OfferCoverage(
        page=VN_OFFERS_PAGE, n_json_items=len(items), pages=pages, inline=inline, cards=verdicts,
        extra=sorted(x for x in pages | set(inline) if x not in covered),
        popup_lines={url: [ln.text for ln in html_to_lines(p["html"], "VN", url)[0]] for url, p in inline.items()})


def db_status(s: Session, urls: list[str]) -> dict[str, str]:
    """URL → 1 dòng mô tả trạng thái trong DB (category/kind, staging, chunk, flight_promotions)."""
    out = {}
    for u in s.exec(select(CrawlerUrl).where(CrawlerUrl.url.in_(urls))):
        st = s.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == u.id)).first()
        fp = s.exec(select(FlightPromotion).where(FlightPromotion.url_id == u.id)).first()
        out[u.url] = (f"DB: {u.category}/{u.kind}{'' if u.is_active else ' ĐÃ TẮT'} · "
                      f"{st.status if st else 'chưa có staging'} · {st.n_chunks if st else 0} chunk · "
                      f"flight_promotions {'✓' if fp else '✗'}")
    return out
