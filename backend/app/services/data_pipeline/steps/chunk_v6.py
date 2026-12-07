"""
Chunk kho mới (giai đoạn E1, 28/11/2026 — người dùng duyệt luật) — logic THUẦN: không DB, không Qdrant, không LLM.

Đầu vào: PageInput (trang web đã format v6.2 / PDF SkyJoy đã format / văn bản luật dựng bằng code từ *_final.md).
Đầu ra: danh sách Chunk (payload cho Qdrant ở E4) + chunk bị lọc kèm luật lọc.
Người gọi: scripts/knowledge_base/12_chunk_documents.py (đọc crawler_staging FORMATTED, ghi file jsonl — chưa ghi kb_chunks).

Luật (đếm token bằng tokenizer THẬT của reranker, truyền vào qua `count_tokens`):
  - đơn vị = section; header "<tiêu đề trang> › <path đủ cha>" + "\n" + nội dung ≤ CHUNK_MAX_TOKENS (450, vừa
    max_length 512 của reranker khi ghép với câu hỏi);
  - section dài → cắt theo DÒNG (không cắt giữa 1 dòng / 1 hàng bảng; dòng quá dài mới cắt theo câu rồi theo từ),
    các phần đều nhau, MỌI phần mang đủ header; phần tiếp của bảng Markdown lặp lại 2 dòng tiêu đề bảng;
  - gộp section nhỏ liền nhau CÙNG CHA, CÙNG TOPIC tới ~MERGE_TARGET_TOKENS (300), không vượt 450; section < 20 từ
    gộp cả khi khác topic (topic = của section dài nhất, topics = mọi topic); không gộp cặp Hỏi–Đáp, không gộp phần
    của section đã cắt, không gộp Điều / Khoản luật;
  - lọc: hết hạn (effective_to < hôm nay, trừ trang chờ duyệt expiry_review) → expired; quảng cáo (≤ 2 câu, không
    số, có cụm mời gọi) → advert; < 20 từ nội dung và không có dữ kiện → too_short (văn bản luật không lọc ngắn).
"""
import math
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Callable

CHUNK_MAX_TOKENS = 450            # header + nội dung; reranker max_length 512 → chừa ~60 token cho câu hỏi
MERGE_TARGET_TOKENS = 300         # gộp section nhỏ tới khoảng này (300–450)
MIN_CONTENT_WORDS = 20            # chunk ít từ hơn → too_short
ADVERT_MAX_SENTENCES = 2
HEADER_SEPARATOR = " › "
NAMESPACE = uuid.UUID("2b0c7c5e-4c1e-4f53-9d7e-1f0a5e7d6c21")   # id = uuid5(NAMESPACE, "<doc_key>#<số thứ tự>")

FAQ_PREFIX = "Hỏi:"
FAQ_PAIR = re.compile(r"^Hỏi:\s*(.*?)\s*\nĐáp:\s*(.*)$", re.S)
# tên mục chỉ là số bước ("01", "2.", "Bước 3") — section con của nó được gộp với các bước anh em ở cấp ông
STEP_NUMBER = re.compile(r"(bước\s*)?\d{1,2}[.)]?", re.I)
TABLE_PREFIX = "|"
TABLE_RULE = re.compile(r"^\|\s*-{3}")
SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")
DIGIT = re.compile(r"\d")
# chunk ngắn vẫn giữ nếu có dữ kiện (người dùng duyệt 28/11/2026)
FACT = re.compile(r"\d|\b(?:miễn phí|không áp dụng|áp dụng|thu phí|phí|bao gồm)\b", re.I)
WORD = re.compile(r"\w+", re.U)
# cụm mời gọi / lời kết bài của chunk quảng cáo (so chữ thường). KHÔNG có "tìm hiểu thêm", "xem thêm", "hãy đến":
# chạy thử E1 28/11/2026 bắt nhầm câu hướng dẫn thật ("hãy đến quầy làm thủ tục…", "… Tìm hiểu thêm")
ADVERT_PHRASES = ("đặt vé ngay", "đặt ngay", "mua ngay", "đăng ký ngay", "nhanh tay", "khám phá ngay",
                  "trải nghiệm ngay", "đừng bỏ lỡ", "săn vé", "hãy lên kế hoạch", "hãy cùng", "mong rằng bài viết",
                  "hy vọng những chia sẻ", "hy vọng bài viết")

CountTokens = Callable[[str], int]


@dataclass
class SectionInput:
    """Một mục nội dung đầu vào của bước chunk."""
    path: list[str]
    text: str
    topic: str
    source: str                   # text | image | pdf | legal
    label: str | None = None      # dòng tên mục khi gộp với section anh em; None → phần tử cuối của path
    mergeable: bool = True        # False: luôn 1 chunk riêng (Điều luật trọn vẹn — header phải giữ tên Điều)
    # cha dùng để gộp (None → path[:-1]); bước có cha là số bước "01" / "2." → cha = cấp ông (lift_step_sections)
    parent: tuple[str, ...] | None = None


@dataclass
class PageInput:
    """Một trang (hoặc văn bản PDF / luật) đầu vào của bước chunk."""
    doc_key: str                  # khoá ổn định cho id chunk (URL trang web / khoá văn bản PDF, luật)
    url: str
    title: str
    summary: str
    airline: str                  # VN | VJ | chung
    tier: int | None
    page_type: str
    prompt_version: str
    sections: list[SectionInput]
    effective_from: str | None = None
    effective_to: str | None = None
    url_id: int | None = None
    scope: str = "unknown"        # domestic | international | both | unknown (lọc phạm vi của retrieval)
    extra: dict = field(default_factory=dict)       # văn bản luật: so_hieu, ngay_hieu_luc


@dataclass
class Chunk:
    """Một chunk đã dựng: header, nội dung, chủ đề, số token."""
    id: str
    doc_key: str
    url: str
    title: str
    path: list[str]
    header: str
    content: str
    tokens: int
    words: int
    topic: str
    topics: list[str]
    source: str
    airline: str
    tier: int | None
    page_type: str
    summary: str
    effective_from: str | None
    effective_to: str | None
    prompt_version: str
    chunk_index: int
    url_id: int | None = None
    scope: str = "unknown"
    merged_paths: list[list[str]] = field(default_factory=list)   # gộp ≥ 2 section: path từng section
    part: list[int] | None = None                                  # section bị cắt: [phần, tổng số phần]
    alt_urls: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        """Chuỗi đếm token / rerank: header + nội dung."""
        return f"{self.header}\n{self.content}"


@dataclass
class DroppedChunk:
    """Chunk bị bỏ kèm luật đã bỏ nó."""
    chunk: Chunk
    rule: str                     # expired | advert | too_short


def chunk_page(page: PageInput, count_tokens: CountTokens, today: date) -> tuple[list[Chunk], list[DroppedChunk]]:
    """Chia trang thành chunk: cắt mục dài, gộp mục ngắn cùng cha, bỏ chunk hết hạn / quảng cáo / quá ngắn."""
    units = []
    for section in lift_step_sections(page.sections):
        if section.text.strip():                  # section rỗng sau khi dọn (chỉ có tên file) → không tạo chunk
            units += _section_units(page, section, count_tokens)
    groups = _merge_units(units, page.title, count_tokens)
    chunks = [_build_chunk(page, group, index, count_tokens) for index, group in enumerate(groups)]
    kept, dropped = [], []
    for chunk in chunks:
        rule = drop_rule(chunk, today)
        if rule:
            dropped.append(DroppedChunk(chunk, rule))
        else:
            kept.append(chunk)
    return kept, dropped


# ── dọn nội dung trước khi chunk (E3 duyệt 28/11/2026) ────────────────────────────────────────────────────────

# dòng chỉ là tên file ảnh / tài liệu, có thể có ký hiệu danh sách và tiền tố mô tả ("- Ấn phẩm hướng dẫn: a_b.jpg");
# link tài liệu dạng "tên (URL)" kết thúc bằng ")" nên không khớp
FILE_NAME_LINE = re.compile(r"^\s*(?:[-*•+]\s*)?(?:[^:\n]{0,80}:\s*)?[^:\n]{1,120}\.(?:jpe?g|png|gif|webp|svg|pdf)"
                            r"\s*\.?\s*$", re.I)
# câu dẫn thừa LLM chèn vào phần Đáp của FAQ VN: "Đáp: Câu hỏi về <chủ đề>: <nhắc lại câu hỏi>"
FAQ_ECHO = re.compile(r"^(Đáp:\s*)Câu hỏi về [^:\n]+:\s*(.*)$")
QUESTION_LINE = re.compile(r"^Hỏi:\s*(.+)$")


@dataclass
class CleanupStats:
    """Số dòng tên file và câu hỏi lặp đã dọn."""
    file_lines: int = 0
    faq_echoes: int = 0


def clean_section_text(text: str, stats: CleanupStats) -> str:
    """Bỏ dòng chỉ là tên file; bỏ câu dẫn "Câu hỏi về …: <câu hỏi>" khi phần sau đúng là câu hỏi của dòng "Hỏi:"
    (chỉ đúng mẫu này — câu khác giữ nguyên)."""
    lines, question = [], ""
    for line in text.splitlines():
        if FILE_NAME_LINE.match(line):
            stats.file_lines += 1
            continue
        question_match = QUESTION_LINE.match(line.strip())
        if question_match:
            question = question_match.group(1).strip()
        echo = FAQ_ECHO.match(line.strip())
        if echo and question and _same_question(echo.group(2), question):
            remainder = echo.group(2).strip()[len(question):].strip(" ?:.")
            line = f"Đáp: {remainder}".rstrip() if remainder else "Đáp:"
            stats.faq_echoes += 1
        lines.append(line)
    return "\n".join(lines).strip()


def _same_question(echoed: str, question: str) -> bool:
    """Phần sau "Câu hỏi về …:" bắt đầu bằng đúng câu hỏi (so chữ thường, bỏ "?" cuối)."""
    return echoed.strip().lower().startswith(question.strip().rstrip("?").lower())


def lift_step_sections(sections: list[SectionInput]) -> list[SectionInput]:
    """Section có cha chỉ là số bước ([…, "3 bước…", "01", "Đăng ký tài khoản"]) → cha gộp = cấp ông, nhãn khi gộp =
    "01. Đăng ký tài khoản": các bước anh em (01, 02, 03) gộp được thành 1 chunk trước khi lọc ngắn (duyệt 28/11/2026:
    các bước SkyJoy mỗi bước 1 dòng bị lọc "quá ngắn" vì mỗi bước có cha riêng)."""
    lifted = []
    for section in sections:
        path = section.path
        if len(path) >= 2 and STEP_NUMBER.fullmatch(path[-2].strip()) and section.parent is None:
            label = f"{path[-2].strip().rstrip('.')}. {path[-1]}"
            section = replace(section, parent=tuple(path[:-2]), label=section.label or label)
        lifted.append(section)
    return lifted


def make_header(title: str, path: list[str]) -> str:
    """Header của chunk: tiêu đề trang và đường dẫn mục."""
    return HEADER_SEPARATOR.join([title] + [name for name in path if name])


def drop_rule(chunk: Chunk, today: date) -> str | None:
    """expired: trừ trang đánh dấu extra["expiry_review"] (ngày hết hạn nghi là của 1 mục nhỏ — chờ người duyệt).
    too_short: chỉ khi KHÔNG có dữ kiện (số / miễn phí / áp dụng / phí / bao gồm); văn bản luật không lọc ngắn
    (khoản luật ngắn vẫn là quy định)."""
    expired = chunk.effective_to and chunk.effective_to < today.isoformat()
    if expired and not chunk.extra.get("expiry_review"):
        return "expired"
    if is_advert(chunk.content):
        return "advert"
    short = chunk.words < MIN_CONTENT_WORDS and chunk.source != "legal"
    if short and not has_fact(chunk.content) and not has_distinct_answer(chunk.content):
        return "too_short"
    return None


def has_distinct_answer(content: str) -> bool:
    """Cặp Hỏi–Đáp có phần Đáp KHÁC câu hỏi (sau chuẩn hoá) → câu trả lời thật dù ngắn, không lọc (duyệt 28/11/2026:
    "Nâng hạng có được hoàn/đổi không? — Nâng hạng không được hoàn đổi." bị lọc vì < 20 từ). Đáp rỗng hoặc chép lại
    câu hỏi ("Lấy vé thưởng… / Đáp: Lấy vé thưởng…") → vẫn lọc."""
    match = FAQ_PAIR.match(content.strip())
    if not match:
        return False
    question, answer = _normalized(match.group(1)), _normalized(match.group(2))
    return bool(answer) and answer != question


def _normalized(text: str) -> str:
    """Văn bản chỉ còn từ, viết thường."""
    return " ".join(WORD.findall(text.lower()))


def has_fact(content: str) -> bool:
    """Nội dung có số liệu / thông tin cụ thể không."""
    return bool(FACT.search(content))


def is_advert(content: str) -> bool:
    """Nội dung có phải lời mời quảng cáo ngắn không có số liệu không."""
    lowered = content.lower()
    sentences = [sentence for sentence in SENTENCE_END.split(content.replace("\n", " ")) if sentence.strip()]
    has_invitation = any(phrase in lowered for phrase in ADVERT_PHRASES)
    return len(sentences) <= ADVERT_MAX_SENTENCES and not DIGIT.search(content) and has_invitation


# ── section → đơn vị (1 section vừa, hoặc các phần của section dài) ──────────────────────────────────────────

@dataclass
class _Unit:
    """Một mục (hoặc một phần của mục dài) chờ gộp thành chunk."""
    section: SectionInput
    body: str
    part: list[int] | None = None


def _section_units(page: PageInput, section: SectionInput, count_tokens: CountTokens) -> list[_Unit]:
    """Đơn vị của một mục; mục quá giới hạn token thì cắt thành nhiều phần."""
    header = make_header(page.title, section.path)
    body = section.text.strip()
    if count_tokens(f"{header}\n{body}") <= CHUNK_MAX_TOKENS:
        return [_Unit(section, body)]
    budget = CHUNK_MAX_TOKENS - count_tokens(header) - 2          # dòng "\n" + sai số khi ghép
    parts = split_lines(body.splitlines(), budget, count_tokens)
    # kiểm lại bằng token thật của cả chuỗi (đếm từng dòng rồi cộng lệch vài token) — phần dư → cắt nhỏ hơn
    checked: list[str] = []
    for part in parts:
        if count_tokens(f"{header}\n{part}") <= CHUNK_MAX_TOKENS:
            checked.append(part)
        else:
            checked += split_lines(part.splitlines(), int(budget * 0.8), count_tokens)
    return [_Unit(section, part, [number + 1, len(checked)]) for number, part in enumerate(checked)]


def split_lines(lines: list[str], budget: int, count_tokens: CountTokens) -> list[str]:
    """Cắt danh sách dòng thành các phần ≤ budget token, đều nhau (số phần = ceil(tổng / budget)); không cắt giữa
    1 dòng — dòng dài hơn budget mới cắt theo câu, rồi theo từ. Phần tiếp của bảng Markdown lặp lại tiêu đề bảng."""
    pieces = [piece for line in lines if line.strip() for piece in _fit_line(line, budget, count_tokens)]
    sizes = [count_tokens(piece) for piece in pieces]
    total = sum(sizes)
    target = math.ceil(total / max(1, math.ceil(total / budget)))
    parts: list[list[str]] = [[]]
    used = 0
    table_head: list[str] = []
    for index, (piece, size) in enumerate(zip(pieces, sizes)):
        table_head = _table_head(pieces, index, table_head)
        if parts[-1] and (used + size > budget or used >= target):
            carried = table_head if piece.startswith(TABLE_PREFIX) and piece not in table_head else []
            parts.append(list(carried))
            used = sum(count_tokens(line) for line in carried)
        parts[-1].append(piece)
        used += size
    return ["\n".join(part) for part in parts if part]


def _table_head(pieces: list[str], index: int, current: list[str]) -> list[str]:
    """2 dòng tiêu đề của bảng Markdown đang đọc (dòng tiêu đề + dòng |---|); hết bảng → rỗng."""
    piece = pieces[index]
    if not piece.startswith(TABLE_PREFIX):
        return []
    if index + 1 < len(pieces) and TABLE_RULE.match(pieces[index + 1]):
        return [piece, pieces[index + 1]]
    return current


def _fit_line(line: str, budget: int, count_tokens: CountTokens) -> list[str]:
    """Cắt một dòng dài theo câu cho vừa ngân sách token."""
    if count_tokens(line) <= budget:
        return [line]
    out, current = [], ""
    for sentence in SENTENCE_END.split(line):
        for piece in _fit_words(sentence, budget, count_tokens):
            candidate = f"{current} {piece}".strip()
            if current and count_tokens(candidate) > budget:
                out.append(current)
                current = piece
            else:
                current = candidate
    return out + ([current] if current else [])


def _fit_words(sentence: str, budget: int, count_tokens: CountTokens) -> list[str]:
    """Cắt một câu dài theo từ cho vừa ngân sách token."""
    if count_tokens(sentence) <= budget:
        return [sentence]
    out, current = [], ""
    for word in sentence.split():
        candidate = f"{current} {word}".strip()
        if current and count_tokens(candidate) > budget:
            out.append(current)
            current = word
        else:
            current = candidate
    return out + ([current] if current else [])


# ── gộp section nhỏ cùng cha ─────────────────────────────────────────────────────────────────────────────────

def _mergeable(unit: _Unit) -> bool:
    """Đơn vị có được gộp với đơn vị khác không."""
    return unit.section.mergeable and unit.part is None and not unit.body.startswith(FAQ_PREFIX)


def _parent(unit: _Unit) -> tuple[str, ...]:
    """Mục cha dùng để quyết định gộp."""
    if unit.section.parent is not None:
        return unit.section.parent
    return tuple(unit.section.path[:-1])


def _merge_units(units: list[_Unit], title: str, count_tokens: CountTokens) -> list[list[_Unit]]:
    """Gộp các đơn vị liền nhau cùng cha thành nhóm, trong giới hạn token."""
    groups: list[list[_Unit]] = []
    for unit in units:
        last = groups[-1] if groups else None
        if last and _can_join(last, unit, title, count_tokens):
            last.append(unit)
        else:
            groups.append([unit])
    return groups


def _can_join(group: list[_Unit], unit: _Unit, title: str, count_tokens: CountTokens) -> bool:
    """Gộp khi cùng cha + cùng topic, tới ~MERGE_TARGET_TOKENS. Section ngắn (< MIN_CONTENT_WORDS từ — vd 1 dòng
    "Chọn chỗ: Miễn phí" của trang điều kiện giá vé) được gộp dù KHÁC topic và dù nhóm đã đủ ~300 token (người dùng
    duyệt E1 28/11/2026: đứng riêng thì bị lọc "quá ngắn" — mất 382 dữ kiện)."""
    first = group[0]
    if not (_mergeable(first) and _mergeable(unit)):
        return False
    if _parent(first) != _parent(unit):
        return False
    short_involved = _is_short(unit) or all(_is_short(member) for member in group)
    same_topic = all(member.section.topic == unit.section.topic for member in group)
    if not same_topic and not short_involved:
        return False
    if count_tokens(_group_text(group, title)) >= MERGE_TARGET_TOKENS and not _is_short(unit):
        return False
    return count_tokens(_group_text(group + [unit], title)) <= CHUNK_MAX_TOKENS


def _is_short(unit: _Unit) -> bool:
    """Đơn vị có ít từ hơn ngưỡng tối thiểu không."""
    return len(WORD.findall(unit.body)) < MIN_CONTENT_WORDS


def _group_path(group: list[_Unit]) -> list[str]:
    """1 section → path của nó; nhóm gộp → path cha chung."""
    return list(_parent(group[0])) if len(group) > 1 else list(group[0].section.path)


def _group_text(group: list[_Unit], title: str) -> str:
    """Toàn văn của nhóm (header + nội dung) để đếm token."""
    return f"{make_header(title, _group_path(group))}\n{_group_content(group)}"


def _group_content(group: list[_Unit]) -> str:
    """Nội dung của nhóm; nhiều mục thì mỗi mục có dòng tên mục."""
    if len(group) == 1:
        return group[0].body
    blocks = []
    for unit in group:
        label = _merge_label(unit)
        blocks.append(f"{label}:\n{unit.body}" if label else unit.body)
    return "\n".join(blocks)


def _merge_label(unit: _Unit) -> str:
    """Dòng tên mục đặt trước nội dung section khi gộp. Bỏ khi tên mục đã nằm trong dòng đầu của nội dung (LLM hay
    lấy câu đầu làm tên mục — chạy thử E1: "Hãy hỏi câu hỏi ngắn…:" + "- Hãy hỏi câu hỏi ngắn…")."""
    if unit.section.label is not None:
        label = unit.section.label
    else:
        label = unit.section.path[-1] if unit.section.path else ""
    label = label.strip().rstrip(":.").strip()
    first_line = unit.body.splitlines()[0].lower() if unit.body else ""
    if not label or label.lower() in first_line:
        return ""
    return label


def _build_chunk(page: PageInput, group: list[_Unit], index: int, count_tokens: CountTokens) -> Chunk:
    """Dựng Chunk từ một nhóm đơn vị."""
    first = group[0]
    path = _group_path(group)
    header = make_header(page.title, path)
    content = _group_content(group)
    sources = {unit.section.source for unit in group}
    # topic = topic của section dài nhất; topics = mọi topic trong nhóm (theo thứ tự gặp)
    longest = max(group, key=lambda unit: len(WORD.findall(unit.body)))
    topics = list(dict.fromkeys(unit.section.topic for unit in group))
    return Chunk(
        id=str(uuid.uuid5(NAMESPACE, f"{page.doc_key}#{index}")), doc_key=page.doc_key, url=page.url,
        title=page.title, path=path, header=header, content=content, tokens=count_tokens(f"{header}\n{content}"),
        words=len(WORD.findall(content)), topic=longest.section.topic, topics=topics,
        source=first.section.source if len(sources) == 1 else "text", airline=page.airline, tier=page.tier,
        page_type=page.page_type, summary=page.summary, effective_from=page.effective_from,
        effective_to=page.effective_to, prompt_version=page.prompt_version, chunk_index=index, url_id=page.url_id,
        scope=page.scope,
        merged_paths=[list(unit.section.path) for unit in group] if len(group) > 1 else [], part=first.part,
        extra=dict(page.extra))


# ── văn bản luật (*_final.md) → PageInput, KHÔNG qua LLM ─────────────────────────────────────────────────────

ARTICLE = re.compile(r"^Điều (\d+)\.\s")
CHAPTER = re.compile(r"^Chương [IVXLC]+\.")
CLAUSE = re.compile(r"^(\d{1,2})\.\s")


def legal_page(markdown: str, doc_key: str, url: str, so_hieu: str, ngay_hieu_luc: str,
               count_tokens: CountTokens) -> PageInput:
    """Chia theo Điều; Điều vừa 1 chunk → 1 section [Chương?, Điều]; Điều dài → mỗi khoản 1 section
    [Chương?, Điều, Khoản n] (khoản nhỏ liền nhau được gộp lại ở bước gộp, khoản quá dài cắt theo điểm a), b)…)."""
    heading, _, body = markdown.partition("\n")
    title = heading.lstrip("# ").split(" — ")[0].strip()
    paragraphs = [" ".join(block.split()) for block in re.split(r"\n\s*\n", body) if block.strip()]
    sections: list[SectionInput] = []
    for chapter, article_title, article_paragraphs in _articles(paragraphs):
        sections += _article_sections(title, chapter, article_title, article_paragraphs, count_tokens)
    return PageInput(doc_key=doc_key, url=url, title=title, summary=title, airline="chung", tier=1,
                     page_type="legal", prompt_version="legal-code", sections=sections, effective_from=ngay_hieu_luc,
                     scope="both",
                     extra={"so_hieu": so_hieu, "ngay_hieu_luc": ngay_hieu_luc})


def _articles(paragraphs: list[str]):
    """([chương] hoặc [], tên Điều, các đoạn của Điều) theo thứ tự văn bản; đoạn trước Điều đầu tiên bỏ."""
    chapter: list[str] = []
    article_chapter: list[str] = []
    current_title, current = None, []
    for paragraph in paragraphs:
        is_chapter, is_article = bool(CHAPTER.match(paragraph)), bool(ARTICLE.match(paragraph))
        if (is_chapter or is_article) and current_title:
            yield article_chapter, current_title, current
            current_title, current = None, []
        if is_chapter:
            chapter = [paragraph]
        elif is_article:
            current_title, article_chapter = paragraph, list(chapter)
        elif current_title:
            current.append(paragraph)
    if current_title:
        yield article_chapter, current_title, current


def _article_sections(title: str, chapter: list[str], article_title: str, paragraphs: list[str],
                      count_tokens: CountTokens) -> list[SectionInput]:
    """Mục của một Điều luật: cả Điều nếu vừa, không thì tách theo Khoản."""
    path = chapter + [article_title]
    whole = "\n".join(paragraphs)
    if count_tokens(f"{make_header(title, path)}\n{whole}") <= CHUNK_MAX_TOKENS:
        # không gộp 2 Điều ngắn liền nhau: header chung chỉ còn tên văn bản (chạy thử E1: Điều 33 + 34 NĐ 208)
        return [SectionInput(path, whole, "legal", "legal", mergeable=False)]
    clauses: list[tuple[str, list[str]]] = []
    for paragraph in paragraphs:
        match = CLAUSE.match(paragraph)
        if match or not clauses:
            clauses.append((f"Khoản {match.group(1)}" if match else "Mở đầu", [paragraph]))
        else:
            clauses[-1][1].append(paragraph)
    # mỗi khoản 1 chunk, không gộp: header phải mang đủ "<văn bản> › Điều N. <tên> › Khoản M" (người dùng duyệt
    # 28/11/2026); khoản quá dài vẫn cắt theo điểm a), b)… và mọi phần mang cùng header
    return [SectionInput(path + [name], "\n".join(lines), "legal", "legal", mergeable=False)
            for name, lines in clauses]
