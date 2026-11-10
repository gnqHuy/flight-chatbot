"""
Soát luồng khuyến mãi (CHỈ ĐỌC: crawler_urls, crawler_staging, kb_chunks, flight_promotions; trang VN thật / file HTML).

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
ERROR_SNIPPET_CHARS = 60
SECTION_SEARCH_DEPTH = 12          # số tầng cha tìm tiêu đề mục (.cmp-title) của 1 thẻ
CALENDAR_SECTION = "ƯU ĐÃI HÀNG TUẦN (lịch)"
CALENDAR_TITLE_FALLBACK_CHARS = 50  # ô lịch không có tiêu đề → lấy 50 ký tự đầu mô tả
CTA_SNIPPET_CHARS = 70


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


def promo_status(session: Session, airlines: list[str], url_part: str | None = None,
                 include_off: bool = False) -> list[AirlinePromos]:
    groups = []
    for code in [code.upper() for code in airlines]:
        airline = session.exec(select(Airline).where(Airline.code == code)).first()
        if airline:
            groups.append(_airline_promos(session, airline, url_part, include_off))
    return groups


def _airline_promos(session: Session, airline: Airline, url_part: str | None, include_off: bool) -> AirlinePromos:
    url_rows = session.exec(_promo_urls_query(airline.id, url_part, include_off)).all()
    ids = [url_row.id for url_row in url_rows]
    chunk_counts, promotions = {}, {}
    if url_rows:
        chunk_counts = dict(session.exec(select(KbChunk.url_id, func.count()).where(KbChunk.url_id.in_(ids))
                                         .group_by(KbChunk.url_id)).all())
        promotions = {promo.url_id: promo
                      for promo in session.exec(select(FlightPromotion).where(FlightPromotion.url_id.in_(ids)))}
    states: Counter = Counter()
    rows = []
    for url_row in url_rows:
        staging = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == url_row.id)).first()
        state = _state_text(staging)
        states[state.split(" ")[0]] += 1
        promo = promotions.get(url_row.id)
        rows.append(PromoStatus(url=url_row.url, kind=url_row.kind, is_active=url_row.is_active, title=url_row.title,
                                state=state, n_chunks=chunk_counts.get(url_row.id, 0),
                                promotion=promo.model_dump() if promo else None))
    return AirlinePromos(code=airline.code, include_off=include_off, promos=rows, n_promotions=len(promotions),
                         states=dict(states))


def _promo_urls_query(airline_id: int, url_part: str | None, include_off: bool):
    query = (select(CrawlerUrl)
             .where(CrawlerUrl.airline_id == airline_id)
             .where(CrawlerUrl.category == "promotion")
             .order_by(CrawlerUrl.kind, CrawlerUrl.url))
    if not include_off:
        query = query.where(CrawlerUrl.is_active == True)  # noqa: E712
    if url_part:
        query = query.where(CrawlerUrl.url.contains(url_part))
    return query


def _state_text(staging: CrawlerStaging | None) -> str:
    """'INDEXED' / 'SKIPPED (EXPIRED)' / 'ERROR (format: …)' / 'CHƯA TẢI'."""
    if not staging:
        return "CHƯA TẢI"
    if staging.status == "SKIPPED":
        return f"{staging.status} ({staging.skip_reason})"
    if staging.status == "ERROR":
        return f"{staging.status} ({staging.error_stage}: {(staging.error_message or '')[:ERROR_SNIPPET_CHARS]})"
    return staging.status


def db_status(session: Session, urls: list[str]) -> dict[str, str]:
    """URL → 1 dòng mô tả trạng thái trong DB (category/kind, staging, chunk, flight_promotions)."""
    lines = {}
    for url_row in session.exec(select(CrawlerUrl).where(CrawlerUrl.url.in_(urls))):
        staging = session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == url_row.id)).first()
        promotion = session.exec(select(FlightPromotion).where(FlightPromotion.url_id == url_row.id)).first()
        lines[url_row.url] = (f"DB: {url_row.category}/{url_row.kind}{'' if url_row.is_active else ' ĐÃ TẮT'} · "
                              f"{staging.status if staging else 'chưa có staging'} · "
                              f"{staging.n_chunks if staging else 0} chunk · "
                              f"flight_promotions {'✓' if promotion else '✗'}")
    return lines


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


async def fetch_vn_offers_raw() -> dict:
    """Mở trang monthly-offers thật bằng trình duyệt → raw (như promo_lists.raw_from_html)."""
    # import trong hàm: chỉ cần khi không đọc từ file HTML đã lưu
    from playwright.async_api import async_playwright
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            return await collect_raw(browser, "VN", VN_OFFERS_PAGE)
        finally:
            await browser.close()


def vn_offer_coverage(raw: dict, now: datetime) -> OfferCoverage:
    """raw: promo_lists.raw_from_html("VN", VN_OFFERS_PAGE, html) hoặc fetch_vn_offers_raw()."""
    found = parse_links("VN", VN_OFFERS_PAGE, raw["cards"], raw["all_links"], raw["blobs"], now)
    pages = {x for x in found if isinstance(x, str)}
    inline = {x["url"]: x for x in found if isinstance(x, dict)}
    json_items = _json_items_by_title(raw["blobs"])
    site = SITES["VN"]
    verdicts = [CardVerdict(card, _verdict(card, json_items.get(card.title), pages, inline, now, site))
                for card in vn_offer_cards(raw["html"])]
    covered = {verdict_url(line) or "" for verdict in verdicts for line in verdict.lines}
    popup_lines = {url: [line.text for line in html_to_lines(promo["html"], "VN", url)[0]]
                   for url, promo in inline.items()}
    return OfferCoverage(page=VN_OFFERS_PAGE, n_json_items=len(json_items), pages=pages, inline=inline,
                         cards=verdicts, extra=sorted(x for x in pages | set(inline) if x not in covered),
                         popup_lines=popup_lines)


def vn_offer_cards(html: str) -> list[OfferCard]:
    """Mọi thẻ khuyến mãi hiển thị trên trang (bỏ trùng: carousel lặp thẻ)."""
    soup = BeautifulSoup(html, "lxml")
    seen: set = set()
    return _promotion_cards(soup, seen) + _calendar_cards(soup, seen)


def verdict_url(line: str) -> str | None:
    """URL trong 1 dòng kết luận ("TRANG  → url", "POPUP  → url  (…)"); dòng BỎ → None."""
    return line.split("→ ")[-1].split("  (")[0] if "→" in line else None


def _json_items_by_title(blobs: list) -> dict[str, dict]:
    """Khuyến mãi trong JSON data-promotion theo tiêu đề (gộp khoảng trắng); trùng tiêu đề → giữ bản đầu."""
    items: dict[str, dict] = {}
    for blob in blobs:
        try:
            for item in vn_promotion_items(json.loads(blob) if isinstance(blob, str) else blob):
                items.setdefault(re.sub(r"\s+", " ", item.get("title") or "").strip(), item)
        except ValueError:
            continue
    return items


def _promotion_cards(soup: BeautifulSoup, seen: set) -> list[OfferCard]:
    cards = []
    for el in soup.select(".cmp-promotion-list__promotion-card"):
        title = re.sub(r"\s+", " ", el.get("data-title") or "").strip()
        section = _section(el)
        if not title or (section, title) in seen:
            continue
        seen.add((section, title))
        description = el.select_one(".cmp-promotion-list__shortDescription")
        cards.append(OfferCard(section=section, title=title,
                               dates=re.sub(r"\s+", " ", el.get("data-effective-date") or ""),
                               cta=(el.get("data-cta-direct") or "").strip(),
                               popup_chars=len(_text(str(description))) if description else 0))
    return cards


def _calendar_cards(soup: BeautifulSoup, seen: set) -> list[OfferCard]:
    """Ô lịch "Ưu đãi hàng tuần"."""
    cards = []
    for el in soup.select(".promotion-calendar-card"):
        title_el = el.select_one(".promotion-calendar-card__title")
        link = el.select_one("a.promotion-calendar-card__cta")
        description = el.select_one(".promotion-calendar-card__desc")
        if title_el:
            title = title_el.get_text(" ", strip=True)
        else:
            title = description.get_text(" ", strip=True)[:CALENDAR_TITLE_FALLBACK_CHARS] if description else ""
        key = ("ƯU ĐÃI HÀNG TUẦN", title, link.get("href") if link else None)
        if not title or key in seen:
            continue
        seen.add(key)
        cards.append(OfferCard(section=CALENDAR_SECTION, title=title, dates="",
                               cta=(link.get("href") or "").strip() if link else "", popup_chars=0,
                               desc=description.get_text(" ", strip=True) if description else ""))
    return cards


def _section(card) -> str:
    """Tên mục chứa thẻ: tiêu đề khối + tên tab (Tổng hợp ưu đãi có 3 tab)."""
    title = ""
    parent = card
    for _ in range(SECTION_SEARCH_DEPTH):
        parent = parent.parent
        if parent is None:
            break
        title_el = parent.select_one(".cmp-title__text, .cmp-title")
        if title_el:
            title = title_el.get_text(" ", strip=True)
            break
    tab = card.find_parent(attrs={"role": "tabpanel"})
    if tab and tab.get("data-cmp-data-layer"):
        try:
            name = next(iter(json.loads(tab["data-cmp-data-layer"]).values())).get("dc:title")
            title = f"{title} › {name}" if name else title
        except (ValueError, StopIteration, AttributeError):
            pass
    return title or "?"


def _verdict(card: OfferCard, json_item: dict | None, pages: set[str], inline: dict[str, dict], now,
             site) -> list[str]:
    """Thẻ → dòng kết luận: TRANG / POPUP (có thể cả hai), hoặc 1 dòng BỎ kèm lý do."""
    got = []
    cta = normalize_promo_url(card.cta, VN_OFFERS_PAGE, site) if card.cta else None
    if cta and cta in pages:
        got.append(f"TRANG  → {cta}")
    popup_url = f"{VN_OFFERS_PAGE}#{slugify(card.title)}"
    if popup_url in inline:
        got.append(f"POPUP  → {popup_url}  ({len(_text(inline[popup_url]['html']))} ký tự)")
    if got:
        return got
    return [_skip_reason(card, json_item, cta, now)]


def _skip_reason(card: OfferCard, json_item: dict | None, cta: str | None, now) -> str:
    if json_item is not None and not vn_is_active(json_item, now):
        return f"BỎ     · đã hết hạn / chưa tới ngày hiển thị ({json_item.get('effectiveEndDate')})"
    if card.cta and not cta:
        return f"BỎ     · link ngoài site hoặc không phải trang: {card.cta[:CTA_SNIPPET_CHARS]}"
    if not card.cta and card.section.startswith("ƯU ĐÃI HÀNG TUẦN"):
        return "BỎ     · ô trống trên lịch (chưa có ưu đãi, không có link)"
    min_chars = INLINE_WITH_CTA_MIN_CHARS if cta else INLINE_MIN_CHARS
    if card.popup_chars < min_chars and not cta:
        return f"BỎ     · không có link, popup chỉ {card.popup_chars} ký tự (< {min_chars})"
    return "BỎ     · ?? (không khớp — cần xem lại)"


def _text(html: str) -> str:
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)
