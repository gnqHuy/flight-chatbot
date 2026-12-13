"""
policy_by_airline — sinh câu trả lời chính sách RIÊNG từng hãng (final-v2): tách context, câu dẫn / câu mẫu, ghép kết quả.

Khi nào (split_by_airline): lượt CHỈ có phần chính sách (± [THÔNG TIN CHUYẾN KHÁCH HỎI]), context nói về ≥ 2 hãng (mục
"▶ HÃNG" + hãng "Không tìm thấy dữ liệu"), ít nhất 1 hãng có dữ liệu, khách KHÔNG hỏi so sánh (so sánh → 1 lần gọi như
cũ: module POLICY lập bảng, cần thấy cả 2 hãng cùng lúc) và KHÔNG hỏi đích danh đúng 1 hãng (→ như cũ, không thêm mục
hãng kia). Vì sao: 1 lần gọi cho cả 2 hãng thì LLM dồn ý cho hãng đầu rồi bỏ / nói "chưa có thông tin" về hãng
sau dù dữ liệu có (eval 23/11/2026, real-14); hãng thiếu dữ liệu để LLM tự viết thì lời lẽ lộn xộn ("Không tìm thấy dữ
liệu về …", "Hãng không có thông tin về dịch vụ này cho Vietjet" — health-clearance).
final_response_node gọi LLM SONG SONG mỗi hãng có dữ liệu 1 lần (prompt: compose.build_airline_prompt) rồi assemble():
câu dẫn mẫu → "### Vietnam Airlines" + phần VN → "### Vietjet" + phần VJ (thứ tự AIRLINE_NAMES); hãng "Không tìm thấy dữ
liệu" → câu mẫu "Hiện mình chưa có thông tin về <chủ đề> của <hãng>.", không gọi LLM. Mã đoạn VN-x / VJ-x giữ nguyên →
link_citations chạy 1 lần trên bản ghép.
QUY ĐỊNH CHUNG (văn bản luật, mục "▶ QUY ĐỊNH CHUNG (áp dụng mọi hãng):" — 28/11/2026): khách hỏi về luật / không có đoạn
riêng của hãng nào và KHÔNG gọi tên hãng → 1 lần gọi (quy định chung, không tách theo hãng); khi tách, mục chung đi kèm
phần của MỌI hãng, hãng chỉ có quy định chung ("Không có quy định riêng của hãng") vẫn gọi LLM — không dùng câu mẫu.
Đọc: context do rag/retrieval._policy_context dựng (dòng "CÂU HỎI: <chủ đề>. <câu hỏi>", "▶ HÃNG XX:", "▶ QUY ĐỊNH
CHUNG…", ghi chú hãng thiếu dữ liệu / chỉ có quy định chung). Hàm thuần: không gọi LLM, không đọc state / DB.
"""
import re
from dataclasses import dataclass, field

from app.ai_orchestrator.graph import question_text
from app.ai_orchestrator.rag import retrieval
from app.core.constants import AIRLINE_NAMES, ContextTag

MIN_AIRLINES = 2                 # context nói về < 2 hãng (có dữ liệu + thiếu dữ liệu) → 1 lần gọi như cũ
# câu hỏi so sánh giữa các hãng → giữ 1 lần gọi (bảng so sánh). Không gồm "hơn": "mang nhiều hơn 7kg" không phải so sánh hãng
COMPARE_QUESTION = re.compile(r"so sánh|hãng nào|khác gì|khác nhau|khác biệt")
# khách gọi tên đúng 1 hãng → trả lời riêng hãng đó như cũ (chữ thường; "vn" trong "vnđ" không khớp nhờ \b)
AIRLINE_MENTIONS = {
    "VN": re.compile(r"vietnam airlines|vietnamairlines|\bvna\b|\bvn\b|hãng quốc gia"),
    "VJ": re.compile(r"vietjet|viet jet|\bvj\b"),
}
NAMED_ONE_AIRLINE = 1
SECTION_LINE = re.compile(rf"^{re.escape(retrieval.AIRLINE_SECTION_PREFIX)}([A-Z0-9]+):[ \t]*$", re.MULTILINE)
GENERAL_LINE = re.compile(rf"^{re.escape(retrieval.GENERAL_SECTION_LINE)}[ \t]*$", re.MULTILINE)
MISSING_LINE = re.compile(rf"^{re.escape(retrieval.MISSING_AIRLINES_PREFIX)}([^—)]+?)\s*—.*$", re.MULTILINE)
GENERAL_ONLY_LINE = re.compile(rf"^{re.escape(retrieval.GENERAL_ONLY_AIRLINES_PREFIX)}([^—)]+?)\s*—.*$", re.MULTILINE)
# khách hỏi đích danh văn bản pháp luật (chữ thường) → trả lời 1 lần theo quy định chung khi không gọi tên hãng
LEGAL_QUESTION = re.compile(r"nghị định|thông tư|\bnđ\b|pháp luật|\bluật\b|quy định của nhà nước|bộ xây dựng")
# topic_keyword của extract là "cụm chủ đề 2-6 từ"; phần trước ". " dài hơn → coi như không có chủ đề (câu hỏi gốc)
TOPIC_MAX_WORDS = 6
TOPIC_SEPARATOR = question_text.TOPIC_SEPARATOR   # dòng "CÂU HỎI: <topic_keyword>. <câu hỏi>" (graph/question_text)
POLITE_PREFIX = "Dạ, "
HEADING = re.compile(r"^### ", re.MULTILINE)
MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
# câu báo thiếu dữ liệu (chữ thường) — chỉ bỏ khi câu đó gọi tên hãng KHÁC (drop_other_airline_sections)
NO_INFO = re.compile(r"(chưa|không) có (thông tin|dữ liệu)|không tìm thấy (thông tin|dữ liệu)")


@dataclass
class AirlinePart:
    """Phần context của một hãng khi sinh câu trả lời theo hãng."""
    code: str                    # "VN"
    name: str                    # "Vietnam Airlines"
    parts: list[str] = field(default_factory=list)    # context đưa LLM; rỗng = hãng không có dữ liệu (câu mẫu)


@dataclass
class PolicySplit:
    """Context chính sách đã tách theo hãng kèm chủ đề."""
    topic: str | None            # "hành lý xách tay" — cho câu dẫn / câu mẫu; None → câu chung
    airlines: list[AirlinePart]  # theo thứ tự AIRLINE_NAMES (VN → VJ), hãng lạ xếp sau

    @property
    def with_data(self) -> list[AirlinePart]:
        """Các hãng có dữ liệu để gọi LLM."""
        return [airline for airline in self.airlines if airline.parts]


def split_by_airline(llm_parts: list[str], question: str) -> PolicySplit | None:
    """Tách lượt chính sách thành phần của từng hãng; không đủ điều kiện (xem docstring đầu file) → None."""
    policy = [part for part in llm_parts if part.startswith(ContextTag.POLICY_INFO)]
    asked = [part for part in llm_parts if part.startswith(ContextTag.ASKED_FLIGHT)]
    if len(policy) != 1 or len(policy) + len(asked) != len(llm_parts):
        return None
    text = (question or "").lower()
    if COMPARE_QUESTION.search(text) or len(named_airlines(text)) == NAMED_ONE_AIRLINE:
        return None
    header, sections, general = _sections(policy[0])
    if general and _general_answer_once(text, sections):
        return None
    general_only = _listed_airlines(GENERAL_ONLY_LINE, header) if general else set()
    codes = set(sections) | _listed_airlines(MISSING_LINE, header) | general_only
    if not (sections or general) or len(codes) < MIN_AIRLINES:
        return None
    header_clean = GENERAL_ONLY_LINE.sub("", MISSING_LINE.sub("", header)).rstrip()
    shared = f"{header_clean}\n\n{general}" if general else header_clean
    airlines = []
    for code in _ordered(codes):
        part = AirlinePart(code, airline_name(code))
        if code in sections:
            part.parts = [f"{shared}\n\n{sections[code]}", *_asked_for(asked, part.name)]
        elif code in general_only:
            part.parts = [shared, *_asked_for(asked, part.name)]
        airlines.append(part)
    return PolicySplit(topic_of(header), airlines)


def intro_sentence(topic: str | None, has_lead: bool) -> str:
    """Câu dẫn mẫu; đã có câu soạn sẵn đứng trước (vd câu tìm vé, đã mở đầu "Dạ") → bỏ "Dạ, "."""
    subject = f"quy định {topic}" if topic else "quy định"
    sentence = f"{subject} của từng hãng như sau:"
    if has_lead:
        return sentence[:1].upper() + sentence[1:]
    return POLITE_PREFIX + sentence


def heading(airline: AirlinePart) -> str:
    """Tiêu đề mục của một hãng trong câu trả lời."""
    return f"### {airline.name}"


def missing_sentence(topic: str | None, name: str) -> str:
    """Câu mẫu khi hãng không có dữ liệu về chủ đề."""
    subject = topic or "nội dung này"
    return f"Hiện mình chưa có thông tin về {subject} của {name}."


def named_airlines(question_lower: str) -> set[str]:
    """Các hãng khách gọi tên trong câu hỏi (đã chữ thường)."""
    return {code for code, pattern in AIRLINE_MENTIONS.items() if pattern.search(question_lower)}


def assemble(split: PolicySplit, intro: str, bodies: dict[str, str]) -> str:
    """Câu dẫn → mỗi hãng "### <Hãng>" + phần LLM viết (tiêu đề "###" trong phần thân hạ thành "####"); hãng không có
    dữ liệu / LLM trả rỗng → câu mẫu."""
    blocks = [intro]
    for airline in split.airlines:
        body = demote_headings(bodies.get(airline.code, "").strip())
        blocks.append(f"{heading(airline)}\n{body or missing_sentence(split.topic, airline.name)}")
    return "\n\n".join(blocks)


def drop_other_airline_sections(body: str, own_code: str) -> str:
    """Bỏ mục có tiêu đề là tên hãng KHÁC trong phần thân LLM viết cho hãng `own_code` (tiêu đề + mọi dòng tới tiêu
    đề kế tiếp cùng cấp hoặc cấp cao hơn).

    Vì sao (10/12/2026, "hành lý ký gửi của VN và VJ"): lần gọi của VN tự thêm "### Vietjet — Hệ thống chưa có thông tin
    về … của Vietjet" (module POLICY chung bảo "dữ liệu 2 hãng → BẮT BUỘC chia mục theo hãng", lấn câu "không nhắc hãng
    khác" của AIRLINE_PART) → câu trả lời có 2 mục Vietjet, mục đầu nói không có dữ liệu. Phần thân của 1 hãng không bao giờ
    cần mục của hãng khác — code đã đặt tiêu đề từng hãng.
    Cũng bỏ DÒNG không tiêu đề vừa gọi tên hãng khác vừa báo "chưa có / không có thông tin" (cùng ngày: phần VJ kết bằng
    "Hệ thống hiện chưa có thông tin về quy định hành lý ký gửi của Vietnam Airlines." dù VN có mục riêng đầy đủ)."""
    kept: list[str] = []
    dropped_any = False
    dropping_level = 0                  # > 0: đang bỏ mục hãng khác có tiêu đề cấp này
    for line in body.split("\n"):
        level, title = _heading_parts(line)
        if level and dropping_level and level <= dropping_level:
            dropping_level = 0
        if level and _names_other_airline(title, own_code):
            dropping_level = level
            dropped_any = True
            continue
        if not level and not dropping_level and _says_other_airline_missing(line, own_code):
            dropped_any = True
            continue
        if not dropping_level:
            kept.append(line)
    if not dropped_any:
        return body                     # giữ nguyên từng ký tự: stream_format so phần đã gửi theo tiền tố
    return "\n".join(kept).strip()


def _heading_parts(line: str) -> tuple[int, str]:
    """Dòng tiêu đề Markdown "### Vietjet" → (3, "Vietjet"); không phải tiêu đề → (0, "")."""
    match = MARKDOWN_HEADING.match(line)
    if not match:
        return 0, ""
    return len(match.group(1)), match.group(2)


def _names_other_airline(title: str, own_code: str) -> bool:
    """Tiêu đề gọi tên hãng khác và không gọi tên hãng đang viết ("Vietjet" trong phần VN)."""
    mentioned = named_airlines(title.strip("* ").lower())
    return bool(mentioned) and own_code not in mentioned


def _says_other_airline_missing(line: str, own_code: str) -> bool:
    """Dòng kiểu "Hệ thống chưa có thông tin về … của Vietnam Airlines." trong phần của hãng khác."""
    return _names_other_airline(line, own_code) and bool(NO_INFO.search(line.lower()))


def demote_headings(body: str) -> str:
    """Phần thân 1 hãng nằm dưới "### <Hãng>" → mục con "### <chủ đề>" LLM viết thành "#### <chủ đề>"."""
    return HEADING.sub("#### ", body)


def topic_of(header: str) -> str | None:
    """Chủ đề từ dòng "CÂU HỎI: <topic_keyword>. <câu hỏi>"; không có topic_keyword → None."""
    for line in header.splitlines():
        if not line.startswith(retrieval.POLICY_QUESTION_PREFIX):
            continue
        query = line[len(retrieval.POLICY_QUESTION_PREFIX):].strip()
        topic, separator, _ = query.partition(TOPIC_SEPARATOR)
        if separator and 0 < len(topic.split()) <= TOPIC_MAX_WORDS:
            return topic.strip()
    return None


def airline_name(code: str) -> str:
    """Tên đầy đủ của hãng theo mã."""
    return AIRLINE_NAMES.get(code, code)


# ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _sections(context: str) -> tuple[str, dict[str, str], str]:
    """(phần đầu: thẻ + CÂU HỎI + ghi chú, {mã hãng: "▶ HÃNG XX:" + các đoạn của hãng},
    "▶ QUY ĐỊNH CHUNG…" + các đoạn luật — "" nếu không có)."""
    matches = sorted([*SECTION_LINE.finditer(context), *GENERAL_LINE.finditer(context)], key=lambda match: match.start())
    if not matches:
        return context, {}, ""
    sections, general = {}, ""
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(context)
        block = context[match.start():end].rstrip()
        if match.re is GENERAL_LINE:
            general = block
        else:
            sections[match.group(1)] = block
    return context[:matches[0].start()].rstrip(), sections, general


def _general_answer_once(question_lower: str, sections: dict[str, str]) -> bool:
    """Có quy định chung, khách không gọi tên hãng nào, và hỏi về luật hoặc không hãng nào có đoạn riêng → 1 lần gọi."""
    if named_airlines(question_lower):
        return False
    return bool(LEGAL_QUESTION.search(question_lower)) or not sections


def _listed_airlines(pattern: re.Pattern, header: str) -> set[str]:
    """Mã hãng liệt kê trong dòng ghi chú "(… hãng: VN, VJ — …)"."""
    match = pattern.search(header)
    if not match:
        return set()
    return {code.strip() for code in match.group(1).split(",") if code.strip()}


def _ordered(codes: set[str]) -> list[str]:
    """Mã hãng theo thứ tự cố định (VN → VJ), hãng lạ xếp sau."""
    known = [code for code in AIRLINE_NAMES if code in codes]
    return known + sorted(codes - set(known))


def _asked_for(asked_parts: list[str], name: str) -> list[str]:
    """[THÔNG TIN CHUYẾN KHÁCH HỎI] chỉ giữ các dòng chuyến của hãng này ("- VJ0805 (Vietjet, 17:35 → 19:05): …")."""
    lines = [line for part in asked_parts for line in part.splitlines()[1:] if name in line]
    return [f"{ContextTag.ASKED_FLIGHT}\n" + "\n".join(lines)] if lines else []
