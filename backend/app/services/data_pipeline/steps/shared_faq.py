"""
Bước 3 (extract) — cắt "Câu hỏi thường gặp" dùng chung giữa các trang cùng nhóm, để mỗi bài chỉ nằm ở 1 URL.

VN Trung tâm trợ giúp (help-desk/common-topics/<nhóm>/…, adapter.faq_group): mỗi trang = bài của chính nó (H1 + nội
dung) rồi "## Câu hỏi thường gặp" (accordion) gồm bài của các trang anh em → cùng 1 câu trả lời lặp ở 3–10 trang
(chạy thử D1 26/11/2026: 55 cặp trang giống > 70%). Người dùng duyệt 26/11/2026: CẮT THEO BÀI.
  - Câu hỏi chỉ có ở 1 trang = FAQ riêng của trang đó (nhóm dịch vụ bổ trợ, hành lý…) → giữ nguyên, TRỪ khi bài của 1
    trang trong nhóm đã chứa trọn câu trả lời (Flight-schedule: "xem lịch sử chuyến bay" chỉ ở accordion của
    check-flight, bài đầy đủ ở view-historical-flights) → bỏ.
  - Câu hỏi có ở ≥ 2 trang → chỉ giữ ở trang "nhà" của nó:
      1. trang có bài (phần trước FAQ) chứa nhiều đoạn câu của câu trả lời nhất (≥ HOME_MIN_CONTAINMENT) — chỉ tính
         đoạn RIÊNG: đoạn có trong bài của ≥ 2 trang (câu liên hệ tổng đài…) không tính (D1b: câu hỏi hóa đơn VAT
         bị kéo sang trang "thông tin cá nhân" chỉ vì chung câu liên hệ);
         chứa TRỌN câu trả lời → bỏ câu hỏi ở mọi trang (bài nhà đã có đủ chữ);
      2. không có → trang có tiêu đề / slug chung nhiều từ với câu hỏi nhất (≥ HOME_MIN_TITLE_OVERLAP);
      3. vẫn không có = bài không có trang riêng → về trang mục lục của nhóm (index_url, vd common-topics/Flight-schedule;
         người dùng duyệt 27/11/2026): trang mục lục bỏ phần mục lục, chỉ còn "# Câu hỏi thường gặp – <nhóm>" + các câu
         này. Nhóm không có trang mục lục → giữ ở 1 trang đang chứa nó (gần tiêu đề nhất), báo lại.
    Trang nhà không có câu hỏi đó trong accordion (website bỏ câu hỏi của chính trang) → thêm vào cuối FAQ của trang nhà.
Kiểm (lost_segments): hợp các đoạn câu của nhóm trước và sau khi cắt phải bằng nhau (bỏ qua dòng câu hỏi).
Hàm thuần: đọc / trả Line (steps/extractor), không DB, không mạng. Gọi từ Extractor (cả nhóm, kể cả trang không nằm
trong lượt chạy — chỉ đọc) và scripts/knowledge_base/05_dry_run_extract.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.data_pipeline.steps.extractor import Line, strip_accents

HOME_MIN_CONTAINMENT = 0.5        # ≥ 1/2 đoạn câu của câu trả lời nằm trong bài → trang đó là nhà
HOME_MIN_TITLE_OVERLAP = 0.5      # ≥ 1/2 từ nội dung của câu hỏi có trong tiêu đề / slug trang
SEGMENT_MIN_WORDS = 2             # đoạn câu ngắn hơn ("Xem thêm") không dùng để so
SEGMENT_SPLIT = re.compile(r"(?<=[.!?;:])\s+")
ITEM_PREFIX = "### "              # nút accordion → "### câu hỏi" (extractor._add_toggle)
INDEX_TITLE = "Câu hỏi thường gặp"
# hư từ của câu hỏi FAQ ("Tôi có thể … như thế nào?") — không dùng để so với tiêu đề trang
QUESTION_STOPWORDS = set("toi co the lam the nao nhu gi khi neu duoc cua va cho voi la thi o dau tai ve mot cac nhung "
                         "vietnam airlines vna can muon bi da".split())


@dataclass
class FaqItem:
    """Một câu hỏi thường gặp và các dòng trả lời."""
    question: str                 # chữ câu hỏi (không "### ")
    lines: list[Line]             # dòng câu hỏi + câu trả lời


@dataclass
class FaqPage:
    """Trang đã tách thành bài riêng, phần FAQ và phần sau FAQ."""
    own: list[Line]               # bài của trang (trước FAQ)
    heading: Line | None          # dòng "## Câu hỏi thường gặp"
    intro: list[Line]             # dòng giữa tiêu đề FAQ và câu hỏi đầu
    items: list[FaqItem]
    tail: list[Line]              # dòng sau FAQ (tiêu đề cấp ≤ 2 kế tiếp trở đi)


@dataclass
class Placement:
    """Câu hỏi dùng chung (≥ 2 trang) hoặc đã có trọn trong bài của 1 trang: giữ ở đâu (báo cáo)."""
    question: str
    pages: list[str]              # trang chứa câu hỏi trước khi cắt
    home: str                     # trang giữ câu hỏi; "" = bỏ hẳn (bài của covered_by đã có đủ)
    covered_by: str = ""
    rule: str = ""                # covered | containment | title | index | no_own_page


@dataclass
class GroupResult:
    """Kết quả xếp FAQ của một nhóm trang: dòng mới, nơi đặt từng câu, tiêu đề mới."""
    lines: dict[str, list[Line]]
    placements: list[Placement] = field(default_factory=list)
    titles: dict[str, str] = field(default_factory=dict)      # tiêu đề mới (trang mục lục nhận câu hỏi)


def cut_shared_faq(pages: dict[str, list[Line]], faq_heading: str, index_url: str | None = None,
                   group_name: str = "") -> GroupResult:
    """pages: url → dòng của mọi trang trong 1 nhóm. Trả url → dòng sau khi cắt + nơi giữ từng câu hỏi dùng chung.
    index_url: trang mục lục của nhóm (có trong pages) — nhận câu hỏi không có trang riêng; group_name: tên nhóm."""
    split = {url: split_page(lines, faq_heading) for url, lines in pages.items()}
    own_segments = {url: segments(page.own) for url, page in split.items()}
    common = _common_segments(own_segments)
    carriers = _carriers(split)
    kept: dict[str, list[FaqItem]] = {url: [] for url in pages}
    placements = []
    for question, urls in carriers.items():
        item = next(item for item in split[urls[0]].items if item.question == question)
        placement = place_item(item, urls, split, own_segments, common)
        if placement.rule == "no_own_page" and index_url in split:
            placement.home, placement.rule = index_url, "index"
        if len(urls) == 1 and placement.rule != "covered":
            kept[urls[0]].append(item)            # FAQ riêng của trang: giữ tại chỗ
            continue
        placements.append(placement)
        if placement.home:
            kept[placement.home].append(item)
    lines = {url: _assemble(split[url], kept[url]) for url in pages}
    titles = {}
    if index_url in split and kept[index_url]:
        title = f"{INDEX_TITLE} – {group_name}" if group_name else INDEX_TITLE
        lines[index_url] = [Line(f"# {title}", 0, "h")] + [line for item in kept[index_url] for line in item.lines]
        titles[index_url] = title
    return GroupResult(lines, placements, titles)


def split_page(lines: list[Line], faq_heading: str) -> FaqPage:
    """Tách dòng 1 trang: bài | tiêu đề FAQ | các câu hỏi | phần sau FAQ."""
    start = next((index for index, line in enumerate(lines) if _is_faq_heading(line, faq_heading)), None)
    if start is None:
        return FaqPage(list(lines), None, [], [], [])
    page = FaqPage(lines[:start], lines[start], [], [], [])
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.kind == "h" and _level(line) <= 2:
            page.tail = lines[index:]
            break
        if line.kind == "h" and line.text.startswith(ITEM_PREFIX):
            page.items.append(FaqItem(line.text[len(ITEM_PREFIX):].strip(), [line]))
        elif page.items:
            page.items[-1].lines.append(line)
        else:
            page.intro.append(line)
    return page


def place_item(item: FaqItem, urls: list[str], split: dict[str, FaqPage], own_segments: dict[str, set[str]],
               common: set[str]) -> Placement:
    """Chọn trang "nhà" cho một câu hỏi xuất hiện ở nhiều trang."""
    answer = segments(item.lines[1:])
    covered = next((url for url in sorted(split) if answer and answer <= own_segments[url]), None)
    if covered is not None:
        return Placement(item.question, urls, "", covered, "covered")
    specific = (answer - common) or answer
    containment = {url: _containment(specific, own_segments[url]) for url in split}
    overlap = {url: _title_overlap(item.question, url, page) for url, page in split.items()}
    best = max(split, key=lambda url: (containment[url], overlap[url], -len(url)))
    if containment[best] >= HOME_MIN_CONTAINMENT:
        return Placement(item.question, urls, best, rule="containment")
    best = max(split, key=lambda url: (overlap[url], containment[url], -len(url)))
    if overlap[best] >= HOME_MIN_TITLE_OVERLAP:
        return Placement(item.question, urls, best, rule="title")
    keeper = max(urls, key=lambda url: (overlap[url], containment[url], -len(url)))
    return Placement(item.question, urls, keeper, rule="no_own_page")


def segments(lines: list[Line]) -> set[str]:
    """Đoạn câu đã chuẩn hoá (bỏ dấu, chữ thường, bỏ ký hiệu đầu dòng) — đơn vị so nội dung."""
    out = set()
    for line in lines:
        text = line.text.lstrip("#-| ").strip()
        for part in SEGMENT_SPLIT.split(text):
            words = re.findall(r"[a-z0-9]+", strip_accents(part.lower()))
            if len(words) >= SEGMENT_MIN_WORDS:
                out.add(" ".join(words))
    return out


def lost_segments(before: dict[str, list[Line]], after: dict[str, list[Line]], faq_heading: str,
                  dropped_index: str | None = None) -> set[str]:
    """Đoạn câu có trong nhóm trước khi cắt mà mất sau khi cắt (bỏ qua dòng câu hỏi "### …" và tiêu đề FAQ — bị bỏ khi
    trang hết câu hỏi). dropped_index: trang mục lục đã thay phần mục lục bằng câu hỏi (mục lục bỏ có chủ ý — không
    tính). Phải rỗng."""
    def union(pages: dict[str, list[Line]], skip_own: str | None) -> set[str]:
        """Mọi đoạn câu của nhóm (trang được chỉ định chỉ tính phần FAQ)."""
        found: set[str] = set()
        for url, lines in pages.items():
            if url == skip_own:
                lines = [line for item in split_page(lines, faq_heading).items for line in item.lines]
            found |= segments([line for line in lines if not _is_question_or_heading(line, faq_heading)])
        return found
    return union(before, dropped_index) - union(after, None)


def _is_question_or_heading(line: Line, faq_heading: str) -> bool:
    """Dòng có phải câu hỏi "### …" hoặc tiêu đề FAQ không."""
    return line.text.startswith(ITEM_PREFIX) or _is_faq_heading(line, faq_heading)


def _common_segments(own_segments: dict[str, set[str]]) -> set[str]:
    """Đoạn câu có trong bài của ≥ 2 trang của nhóm (câu chung: liên hệ, hotline…)."""
    seen: dict[str, int] = {}
    for found in own_segments.values():
        for segment in found:
            seen[segment] = seen.get(segment, 0) + 1
    return {segment for segment, count in seen.items() if count >= 2}


def _carriers(split: dict[str, FaqPage]) -> dict[str, list[str]]:
    """câu hỏi → các trang chứa nó (thứ tự URL). Cùng câu hỏi khác câu trả lời giữa các trang: so theo câu hỏi —
    D1 đo: mọi câu hỏi lặp đều cùng 1 bản trả lời."""
    carriers: dict[str, list[str]] = {}
    for url in sorted(split):
        for item in split[url].items:
            carriers.setdefault(item.question, []).append(url)
    return carriers


def _assemble(page: FaqPage, items: list[FaqItem]) -> list[Line]:
    """Bài + FAQ còn lại (giữ thứ tự gốc của trang; câu hỏi chuyển tới nằm cuối). Hết câu hỏi → bỏ cả tiêu đề FAQ."""
    original = [item for item in page.items if item in items]
    moved = [item for item in items if item not in page.items]
    remaining = original + moved
    if not remaining:
        return page.own + page.tail
    heading = [page.heading] if page.heading is not None else [Line("## Câu hỏi thường gặp", 0, "h")]
    body = [line for item in remaining for line in item.lines]
    return page.own + heading + page.intro + body + page.tail


def _containment(answer: set[str], own: set[str]) -> float:
    """Tỉ lệ đoạn câu trả lời có trong bài của trang."""
    return len(answer & own) / len(answer) if answer else 0.0


def _title_overlap(question: str, url: str, page: FaqPage) -> float:
    """Tỉ lệ từ của câu hỏi có trong tiêu đề / slug trang."""
    wanted = _question_words(question)
    title = next((line.text for line in page.own if line.kind == "h"), "")
    slug = url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
    return len(wanted & _question_words(f"{title} {slug}")) / len(wanted) if wanted else 0.0


def _question_words(text: str) -> set[str]:
    """Từ nội dung (bỏ dấu, bỏ từ dừng) của câu."""
    words = re.findall(r"[a-z0-9]+", strip_accents(text.lower()))
    return {word for word in words if len(word) > 1 and word not in QUESTION_STOPWORDS}


def _is_faq_heading(line: Line, faq_heading: str) -> bool:
    """Dòng có phải tiêu đề mục câu hỏi thường gặp không."""
    return line.kind == "h" and line.text.lstrip("# ").strip().lower() == faq_heading


def _level(line: Line) -> int:
    """Cấp tiêu đề Markdown (số dấu #)."""
    return len(line.text) - len(line.text.lstrip("#"))
