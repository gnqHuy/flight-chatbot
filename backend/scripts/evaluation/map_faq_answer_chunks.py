"""
scripts/evaluation/map_faq_answer_chunks.py — BƯỚC 2.1b bộ đánh giá truy xuất rag_eval_v2: danh sách câu FAQ của 2 hãng + chunk
đáp án xác định qua METADATA (không qua hệ thống truy xuất), chọn mẫu phần A / B, ghép cặp phần C.

    python -m scripts.evaluation.map_faq_answer_chunks [--out <thư mục>]

Nguồn câu hỏi (người dùng chốt 30/11/2026):
  VN — faq_questions.md câu 109–399 (291 câu), rút từ faq_extracted.md mục IV "Hỏi đáp thường gặp của Vietnam
       Airlines"; chính file này đã được dựng thành chunk FAQ của kho qua scripts/knowledge_base/restore_vn_faq.py (vn_faq.json →
       chunk "Hỏi: … / Đáp: …", trang support/faq#<nhóm>) → khớp đoạn cuối section (section_exact).
  VJ — chunk "Hỏi: … / Đáp: …" có sẵn trong kho (trang FAQ / cẩm nang trên newweb.vietjetair.com); câu hỏi = dòng
       "Hỏi:"; faq_id "VJ-xxx".
  Câu 1–108 của faq_questions.md BỊ LOẠI: nguồn FAQ Thai Vietjet / trang đại lý (iVIVU, Vietnam Booking), hầu như không
  khớp metadata kho VJ (bước 2.1: 105 / 108 unmatched).
Mỗi dòng = 1 câu hỏi. Câu có mặt ở nhiều trang → 1 trang chính (PRIMARY_URL_HINT, rồi URL ngắn nhất) làm đáp án, chunk
cùng câu ở trang khác → equivalent_chunk_ids (cùng với chunk cùng content_hash / nội dung giống ≥ 0.95). Section bị cắt
nhiều phần (e3_chunks.jsonl part = [k, n]) → mọi phần đều là đáp án. dup_group: 2 câu cùng hãng có ĐÁP ÁN trùng (chunk
đáp án Jaccard ≥ 0.5 hoặc nằm trong chunk tương đương của nhau) → giữ 1 câu. topic: luật từ khoá TOPIC_RULES trên câu hỏi; không khớp → tiêu đề
trang / section của chunk đáp án.
Chọn mẫu (seed 42): phần A ~165 câu / hãng, ≤ 20 câu / topic / hãng, thiếu thì bù ngẫu nhiên (ưu tiên topic hay gặp);
phần B ~45 câu trong phần A, ~50/50 hai hãng, topic hay gặp; phần C ~30 cặp VJ × VN cùng topic, hỏi cùng ý.

CHỈ ĐỌC: Qdrant KB_COLLECTION (scroll payload, không vector), data/kb/chunks/e3_chunks.jsonl, faq_questions.md,
rag_eval.jsonl + eval_questions_90.json (câu đã dùng). Không gọi LLM, không nạp model embed / rerank, không ghi DB / Qdrant.
Ghi: <out>/faq_mapping.jsonl, cross_airline_pairs.jsonl, faq_mapping_summary.md (bản bước 2.1: *_v1, giữ tay).
"""
import argparse
import difflib
import json
import math
import random
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
from scripts.evaluation import paths as eval_paths
from scripts.paths import BACKEND, DATA

DEFAULT_OUT = BACKEND.parent.parent / "thesis_eval_export_20261130" / "rag_eval_v2"
E3_CHUNKS = DATA / "kb" / "chunks" / "e3_chunks.jsonl"

FIRST_VN_NUMBER = 109                # faq_questions.md: 1–108 (Thai Vietjet / đại lý) bị loại, 109–399 = VN
QA_PREFIX = "Hỏi:"                   # chunk FAQ dạng "Hỏi: <câu hỏi>\nĐáp: …" (formatter.enforce_faq / restore_vn_faq)
# trang chính khi 1 câu có ở nhiều trang: VN — FAQ chép tay support/faq#<nhóm> (nguồn câu hỏi); VJ — trang /faq/
PRIMARY_URL_HINT = {"VN": "/support/faq", "VJ": "/faq/"}
SECTION_FUZZY_MIN = 0.9              # VN: tương đồng ≥ 0.9 với đoạn cuối section (yêu cầu bước 2.1)
CONTAINS_MIN_WORDS = 6               # câu ngắn là cụm từ chung, có trong hàng chục chunk (bước 2.1: 27 chunk)
EQUIVALENT_MIN = 0.95                # nội dung giống ≥ 0.95 → chunk tương đương (chấm cũng tính đúng)
# 2 câu cùng hãng là trùng khi ĐÁP ÁN trùng: chunk đáp án Jaccard ≥ 0.5, hoặc đáp án câu này nằm trong chunk tương
# đương của câu kia (cùng nội dung, khác trang). KHÔNG so chữ câu hỏi: lượt đầu 2.1b (ngưỡng 0.9) gộp nhầm câu chỉ khác
# đúng chi tiết quyết định đáp án — Melbourne / Sydney, hành lý ký gửi / xách tay, vali size 24 / 28, Nội Bài / Đà Nẵng
DUP_JACCARD_MIN = 0.5

SEED = 42                            # người dùng chốt 30/11/2026
PART_A_PER_AIRLINE = 165
PART_A_TOPIC_CAP = 20                # tối đa / topic / hãng — tránh topic dày (hội viên VN 57 câu) lấn bộ đánh giá
PART_B_TARGET = 45
PAIR_TARGET = 30
PAIR_MAX_PER_TOPIC = 3               # rải 30 cặp ra ≥ 10 topic
PAIR_MIN_SCORE = 0.2

# chỉ câu nói về HÃNG Thai Vietjet (VZ, trung chuyển Suvarnabhumi, quy định hàng không Thái Lan). KHÔNG "\bthai\b"
# ("mang thai" là chữ Việt) và KHÔNG "Bangkok" (câu Vietjet hợp lệ bay / nối chuyến đến Bangkok: VJ-066, VJ-113)
THAI = re.compile(r"thai\s*viet\s*jet|thai\s*airways|suvarnabhumi|\bvz\b|hội đồng hàng không dân dụng", re.I)
MATCH_RANK = {"kb_faq": 0, "section_exact": 0, "section_fuzzy": 1, "content_contains": 2, "unmatched": 3}

# (chủ đề, từ khoá) — thứ tự = ưu tiên: chủ đề hẹp trước ("Nâng hạng có được hoàn/đổi không?" → nâng hạng). So trên chữ
# thường CÓ DẤU, nguyên từ (bỏ dấu thì "chó" = "cho"). Sửa sau lượt 2.1: "kiện" → "kiện hành lý" ("điều kiện"), bỏ "lên
# máy bay" ở check-in (quá rộng), bảo hiểm trước sức khỏe ("bồi thường chi phí y tế" là câu TripCARE).
TOPIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("thú cưng", ("thú cưng", "thú nuôi", "chó", "mèo", "động vật", "vật nuôi", "chim cảnh")),
    ("bảo hiểm", ("bảo hiểm", "tripcare", "sky care", "skycare", "travel safe", "chi phí y tế", "nằm viện",
                  "thương tật")),
    ("phụ nữ mang thai & sức khỏe", ("mang thai", "thai phụ", "có bầu", "sức khỏe", "sức khoẻ", "bệnh", "y tế", "oxy",
                                    "bình dưỡng khí", "giấy khám", "say máy bay", "tiêm", "cáng")),
    ("hành khách cần hỗ trợ (xe lăn, khuyết tật)", ("xe lăn", "khuyết tật", "khiếm thị", "khiếm thính", "hạn chế khả năng",
                                                   "hỗ trợ đặc biệt", "hành khách đặc biệt", "người cao tuổi",
                                                   "suy giảm", "dịch vụ đặc biệt")),
    ("trẻ em & em bé", ("trẻ em", "em bé", "trẻ sơ sinh", "sơ sinh", "đi một mình", "trẻ dưới", "dưới 14 tuổi",
                        "dưới 12 tuổi", "dưới 2 tuổi", "nôi")),
    ("nâng hạng", ("nâng hạng",)),
    ("hội viên & dặm", ("bông sen", "lotusmiles", "dặm", "hội viên", "fun coin", "thành viên fun", "skyjoy", "skypoint",
                        "điểm thưởng", "tích lũy", "tích luỹ", "thẻ thành viên", "vé thưởng")),
    ("vật phẩm đặc biệt", ("sạc dự phòng", "pin", "chất lỏng", "nhạc cụ", "dụng cụ thể thao", "xe đạp", "golf",
                           "vũ khí", "dễ vỡ", "hàng nguy hiểm", "vật phẩm", "rượu", "thiết bị điện tử", "lithium",
                           "đồ dùng cá nhân", "vật dụng", "quá khổ", "ván lướt", "dao", "bật lửa", "thuốc lá")),
    ("mua thêm hành lý", ("mua thêm hành lý", "mua hành lý", "hành lý trả trước", "quá cước", "tính cước",
                          "hành lý mua thêm", "mua trước hành lý", "gói hành lý", "thêm hành lý", "ngoài tiêu chuẩn")),
    ("hành lý xách tay", ("xách tay",)),
    ("hành lý ký gửi", ("ký gửi", "hành lý", "kiện hành lý", "thất lạc", "hư hỏng")),
    ("chỗ ngồi", ("chỗ ngồi", "ghế", "chọn chỗ")),
    ("suất ăn", ("suất ăn", "ăn uống", "thực đơn", "đồ ăn", "nước uống", "món ăn", "bữa ăn")),
    ("nối chuyến", ("nối chuyến", "quá cảnh", "transit")),
    ("hoàn vé", ("hoàn vé", "hoàn tiền", "hủy vé", "huỷ vé", "credit shell", "bảo lưu", "hoàn lại", "hoàn trả")),
    ("đổi vé / đổi chuyến", ("đổi vé", "đổi ngày", "đổi chuyến", "thay đổi chuyến", "đổi tên", "đổi giờ", "lỡ chuyến",
                             "hủy chuyến", "huỷ chuyến", "bị hủy", "bị huỷ", "chậm chuyến", "điều chỉnh giờ",
                             "thay đổi ngày", "thay đổi hành trình", "đổi hành trình", "chuyến bay bị", "lịch bay",
                             "đã đổi", "đổi thành công", "phí đổi")),
    ("check-in & giờ đóng quầy", ("check-in", "check in", "làm thủ tục", "quầy", "thẻ lên tàu", "thẻ lên máy bay",
                                  "boarding", "đến sân bay trước", "cửa lên máy bay", "đóng quầy")),
    ("giấy tờ tùy thân", ("giấy tờ", "cccd", "cmnd", "căn cước", "hộ chiếu", "visa", "thị thực", "khai sinh",
                          "định danh", "nhập cảnh", "xuất cảnh")),
    ("thanh toán & hóa đơn", ("thanh toán", "hóa đơn", "hoá đơn", "vat", "thẻ tín dụng", "tiền tệ", "biên lai",
                              "ngoại tệ", "e-tax", "chuyển khoản")),
    ("sân bay & phòng chờ", ("phòng chờ", "phòng khách", "sân bay", "lounge", "xe bus", "xe buýt", "nhà ga")),
    ("giải trí & tiện ích", ("giải trí", "wifi", "wi-fi", "lotushop", "miễn thuế", "mua sắm", "tạp chí", "internet",
                             "điện thoại", "kết nối")),
]
OTHER_TOPIC = "khác"
ALL_TOPICS = [topic for topic, _ in TOPIC_RULES] + [OTHER_TOPIC]
# chủ đề hay gặp: ưu tiên khi bù phần A, nguồn phần B
FREQUENT_TOPICS = ("hành lý xách tay", "hành lý ký gửi", "mua thêm hành lý", "hoàn vé", "đổi vé / đổi chuyến",
                   "check-in & giờ đóng quầy", "giấy tờ tùy thân", "trẻ em & em bé", "phụ nữ mang thai & sức khỏe",
                   "vật phẩm đặc biệt")
# từ không mang ý (ghép cặp C so phần còn lại); tên hãng bỏ để câu VJ / VN so được với nhau
STOPWORDS = set("""tôi có thể được không thì là gì nào như thế của cho và các những khi nếu này đó với tại trên trong
về bởi vì sao làm muốn cần phải đã đang sẽ bị ở ra vào lên hay hoặc mà để từ đến một hai ai bạn quý khách hành
vietnam airlines vietjet air vna vj vn hãng""".split())
WORD = re.compile(r"\w+", re.UNICODE)
SOURCE_NOTE = [
    "**Nguồn câu hỏi**",
    "",
    "- **VN (291 câu)**: faq_questions.md câu 109–399, rút từ `data/archive/dum_data/faq_extracted.md` mục IV "
    "\"Hỏi đáp thường gặp của Vietnam Airlines\". Chính file này đã được dựng thành chunk FAQ của kho qua "
    "`scripts/knowledge_base/restore_vn_faq.py` (→ `vn_faq.json` → chunk \"Hỏi: … / Đáp: …\", trang `support/faq#<nhóm>`) — câu hỏi có nguyên "
    "văn trong chunk đáp án, phần A phải viết lại theo giọng người dùng để không thành tra chuỗi.",
    "- **VJ**: chunk \"Hỏi: … / Đáp: …\" có sẵn trong kho (trang FAQ và cẩm nang trên newweb.vietjetair.com), câu hỏi = "
    "dòng \"Hỏi:\"; faq_id \"VJ-xxx\".",
    "- **Câu 1–108 của faq_questions.md bị loại**: nguồn FAQ Thai Vietjet (26–108) và trang đại lý iVIVU / Vietnam "
    "Booking (1–25) — ngoài phạm vi kho; bước 2.1 chỉ 3 / 108 câu khớp metadata kho VJ (bản 2.1: `*_v1`).",
    "",
]


@dataclass
class KbChunk:
    chunk_id: str
    airline: str
    url: str
    title: str
    section: str
    last_section: str                # đoạn cuối đường dẫn section (path[-1])
    category: str
    text: str
    content_hash: str | None
    group_key: tuple                 # (url, đường dẫn section) — các phần của cùng 1 section
    part: tuple[int, int] | None     # (k, n) từ e3: phần k / n; None = section không bị cắt
    norm_section: str = ""
    fold_section: str = ""
    norm_text: str = ""
    fold_text: str = ""


@dataclass
class FaqRow:
    faq_id: str
    airline: str
    question: str
    match_type: str
    similarity: float | None
    answer_chunk_ids: list[str]
    equivalent_chunk_ids: list[str]
    urls: list[str]
    sections: list[str]
    category: list[str]
    topic: str
    drop_thai: bool
    is_heading: bool
    dup_group: int | None
    in_old_rag_eval: bool
    question_in_chunk: bool = False
    selected_part_a: bool = False
    selected_part_b: bool = False
    source: str = ""                 # faq_questions.md #N | kb_faq
    other_page_urls: list[str] | None = None   # trang khác có cùng câu hỏi (chunk → equivalent)
    topic_source: str = ""           # question | answer_title | none
    dup_keep: bool | None = None


def main() -> None:
    args = build_parser().parse_args()
    chunks = load_chunks()
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    old_numbers, old_questions = old_rag_eval_usage()
    rows = vn_rows(chunks, old_numbers, old_questions) + vj_rows(chunks, old_questions)
    print(f"{len(rows)} câu (VN {sum(row.airline == 'VN' for row in rows)}, VJ {sum(row.airline == 'VJ' for row in rows)}),"
          f" {len(chunks)} chunk (kho {COLLECTION_NAME}, bỏ chunk ẩn)")
    add_content_equivalents(rows, chunks, by_id)
    for row in rows:
        row.question_in_chunk = question_in_chunk(row, by_id)
    assign_dup_groups(rows)
    select_part_a(rows)
    select_part_b(rows)
    pairs = cross_airline_pairs(rows)
    write_outputs(Path(args.out), rows, pairs, chunks)
    print(f"Ghi {args.out}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Câu FAQ 2 hãng → chunk kho hiện hành + chọn mẫu (chỉ đọc)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    return parser


# ── 1. đọc kho ────────────────────────────────────────────────────────────────────────────────────────────────

def load_chunks() -> list[KbChunk]:
    parts = e3_parts()
    client = get_client()
    chunks, offset = [], None
    while True:
        points, offset = client.scroll(COLLECTION_NAME, limit=1000, offset=offset, with_payload=True,
                                       with_vectors=False)
        for point in points:
            chunk = to_chunk(str(point.id), point.payload, parts)
            if chunk is not None:
                chunks.append(chunk)
        if offset is None:
            break
    for chunk in chunks:
        chunk.norm_section, chunk.fold_section = normalize(chunk.last_section), fold(chunk.last_section)
        chunk.norm_text, chunk.fold_text = normalize(chunk.text), fold(chunk.text)
    return chunks


def e3_parts() -> dict[str, tuple[int, int]]:
    """id chunk → (k, n): phần k / n của section bị cắt (E1). Không có trong e3 (luật mở rộng E4, khuyến mãi chép từ
    v2_b) → coi như section không bị cắt."""
    parts = {}
    for line in E3_CHUNKS.open(encoding="utf-8"):
        row = json.loads(line)
        if row.get("part"):
            parts[row["id"]] = tuple(row["part"])
    return parts


def to_chunk(chunk_id: str, payload: dict, parts: dict) -> KbChunk | None:
    if payload.get("hidden"):                        # chunk ẩn không truy xuất được → không làm đáp án
        return None
    path = payload.get("path") or []
    section = payload.get("section") or ""
    last = path[-1] if path else section.split(" › ")[-1]
    url = payload.get("source_url") or ""
    return KbChunk(chunk_id=chunk_id, airline=payload.get("airline") or "", url=url, title=payload.get("title") or "",
                   section=section, last_section=last, category=payload.get("category") or "",
                   text=payload.get("text") or "", content_hash=payload.get("content_hash"),
                   group_key=(url, tuple(path) if path else section), part=parts.get(chunk_id))


def old_rag_eval_usage() -> tuple[set[int], list[str]]:
    """Câu đã dùng ở rag_eval.jsonl cũ: số FAQ (nguồn "faq_questions.md #N" / "eval_questions_90 <id>" → source_no)
    + câu hỏi đã chuẩn hoá (đối chiếu câu VJ mới theo nội dung)."""
    eval90 = {item["id"]: item["source_no"] for item in json.loads(eval_paths.QUESTIONS.read_text(encoding="utf-8"))}
    numbers, questions = set(), []
    for line in eval_paths.RAG_EVAL.open(encoding="utf-8"):
        record = json.loads(line)
        questions.append(normalize(record.get("question", "")))
        source = record.get("source", "")
        direct = re.match(r"faq_questions\.md #(\d+)", source)
        via_eval90 = re.match(r"eval_questions_90 (\S+)", source)
        if direct:
            numbers.add(int(direct.group(1)))
        elif via_eval90 and eval90.get(via_eval90.group(1)):
            numbers.add(eval90[via_eval90.group(1)])
    return numbers, questions


# ── 2. chuẩn hoá ──────────────────────────────────────────────────────────────────────────────────────────────

def normalize(text: str) -> str:
    """Chữ thường, bỏ tiền tố "Hỏi:", bỏ dấu câu, gộp khoảng trắng (giữ dấu tiếng Việt)."""
    text = unicodedata.normalize("NFC", text).lower()
    text = re.sub(r"^\s*hỏi\s*:\s*", "", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fold(text: str) -> str:
    """normalize + bỏ dấu (đ → d): khớp được "huỷ" / "hủy", câu gõ thiếu dấu."""
    decomposed = unicodedata.normalize("NFD", normalize(text).replace("đ", "d"))
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def similarity(left: str, right: str) -> float:
    return difflib.SequenceMatcher(None, left, right, autojunk=False).ratio()


def could_reach(left: str, right: str, minimum: float) -> bool:
    """Chặn trên của ratio theo độ dài: 2·min / (a + b) < minimum → không thể đạt (bỏ qua, đỡ chạy difflib)."""
    total = len(left) + len(right)
    return total > 0 and 2 * min(len(left), len(right)) / total >= minimum


# ── 3. câu VN (faq_questions.md 109–399) ──────────────────────────────────────────────────────────────────────

def vn_rows(chunks: list[KbChunk], old_numbers: set[int], old_questions: list[str]) -> list[FaqRow]:
    own = [chunk for chunk in chunks if chunk.airline == "VN"]
    rows = []
    for number, question in faq_file_questions():
        match_type, score, matched = find_matches(question, own)
        row = make_row(f"VN-{number:03d}", "VN", question, match_type, score, matched, own, f"faq_questions.md #{number}")
        row.in_old_rag_eval = number in old_numbers or used_before(question, old_questions)
        rows.append(row)
    return rows


def faq_file_questions() -> list[tuple[int, str]]:
    items = []
    for line in eval_paths.FAQ_QUESTIONS.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^(\d+)\.\s+(.+?)\s*$", line)
        if match and int(match.group(1)) >= FIRST_VN_NUMBER:
            items.append((int(match.group(1)), match.group(2)))
    return items


def find_matches(question: str, own: list[KbChunk]) -> tuple[str, float | None, list[KbChunk]]:
    """section_exact → section_fuzzy (≥ 0.9) → content_contains (câu ≥ 6 từ) → unmatched (thứ tự bước 2.1)."""
    norm_question, fold_question = normalize(question), fold(question)
    exact = [chunk for chunk in own if norm_question == chunk.norm_section or fold_question == chunk.fold_section]
    if exact:
        return "section_exact", 1.0, exact
    scores: dict[str, float] = {}
    for chunk in own:
        if chunk.norm_section not in scores and could_reach(fold_question, chunk.fold_section, SECTION_FUZZY_MIN):
            scores[chunk.norm_section] = max(similarity(norm_question, chunk.norm_section),
                                             similarity(fold_question, chunk.fold_section))
    fuzzy = [chunk for chunk in own if scores.get(chunk.norm_section, 0) >= SECTION_FUZZY_MIN]
    if fuzzy:
        return "section_fuzzy", max(scores[chunk.norm_section] for chunk in fuzzy), fuzzy
    if len(norm_question.split()) >= CONTAINS_MIN_WORDS:
        contains = [chunk for chunk in own if norm_question in chunk.norm_text or fold_question in chunk.fold_text]
        if contains:
            return "content_contains", None, contains
    return "unmatched", None, []


# ── 4. câu VJ (chunk "Hỏi: … / Đáp: …" của kho) ──────────────────────────────────────────────────────────────

def vj_rows(chunks: list[KbChunk], old_questions: list[str]) -> list[FaqRow]:
    """1 dòng / câu hỏi khác nhau (dòng "Hỏi:" đã chuẩn hoá); thứ tự faq_id theo URL rồi câu hỏi → ổn định."""
    own = [chunk for chunk in chunks if chunk.airline == "VJ"]
    by_question: dict[str, list[KbChunk]] = defaultdict(list)
    first_text: dict[str, str] = {}
    for chunk in own:
        if not chunk.text.startswith(QA_PREFIX):
            continue
        question = qa_question(chunk.text)
        key = normalize(question)
        by_question[key].append(chunk)
        first_text.setdefault(key, question)
    ordered = sorted(by_question, key=lambda key: (min(chunk.url for chunk in by_question[key]), key))
    rows = []
    for index, key in enumerate(ordered, 1):
        question = first_text[key]
        row = make_row(f"VJ-{index:03d}", "VJ", question, "kb_faq", 1.0, by_question[key], own, "kb_faq")
        row.in_old_rag_eval = used_before(question, old_questions)
        rows.append(row)
    return rows


def qa_question(text: str) -> str:
    """Câu hỏi = dòng đầu sau "Hỏi:" (tới "Đáp:" / xuống dòng)."""
    first = text[len(QA_PREFIX):].split("\n", 1)[0]
    return re.split(r"\s*Đáp\s*:", first, maxsplit=1)[0].strip()


def used_before(question: str, old_questions: list[str]) -> bool:
    """Câu đã nằm trong 1 câu của rag_eval cũ (cũ thường thêm "Với <hãng>, " trước câu FAQ)."""
    norm_question = normalize(question)
    return len(norm_question.split()) >= CONTAINS_MIN_WORDS and any(norm_question in old for old in old_questions)


# ── 5. dựng dòng: trang chính + chunk tương đương ────────────────────────────────────────────────────────────

def make_row(faq_id: str, airline: str, question: str, match_type: str, score: float | None, matched: list[KbChunk],
             own: list[KbChunk], source: str) -> FaqRow:
    """Chunk khớp ở nhiều trang → trang chính làm đáp án, trang khác → tương đương; thêm phần còn lại của section bị cắt."""
    primary_url = choose_primary_url(airline, {chunk.url for chunk in matched})
    primary = [chunk for chunk in matched if chunk.url == primary_url]
    others = [chunk for chunk in matched if chunk.url != primary_url]
    answer = expand_parts(primary, match_type, own)
    other_ids = [chunk.chunk_id for chunk in expand_parts(others, match_type, own)]
    topic, topic_source = topic_of(question, answer)
    return FaqRow(
        faq_id=faq_id, airline=airline, question=question, match_type=match_type,
        similarity=round(score, 3) if score is not None else None,
        answer_chunk_ids=[chunk.chunk_id for chunk in answer], equivalent_chunk_ids=other_ids,
        urls=sorted({chunk.url for chunk in answer}), sections=sorted({chunk.section for chunk in answer}),
        category=sorted({chunk.category for chunk in answer}), topic=topic, drop_thai=bool(THAI.search(question)),
        is_heading=is_heading(question), dup_group=None, in_old_rag_eval=False, source=source,
        other_page_urls=sorted({chunk.url for chunk in others}), topic_source=topic_source)


def choose_primary_url(airline: str, urls: set[str]) -> str | None:
    """Trang chính: chứa PRIMARY_URL_HINT của hãng (không phân biệt hoa thường) → URL ngắn → thứ tự chữ."""
    if not urls:
        return None
    hint = PRIMARY_URL_HINT[airline]
    return min(urls, key=lambda url: (hint not in url.lower(), len(url), url))


def expand_parts(matched: list[KbChunk], match_type: str, own: list[KbChunk]) -> list[KbChunk]:
    """Thêm phần còn lại của section bị cắt: khớp section / chunk FAQ → mọi phần; khớp nội dung ở phần k → phần sau k."""
    by_group = defaultdict(list)
    for chunk in own:
        if chunk.part:
            by_group[chunk.group_key].append(chunk)
    answer = {chunk.chunk_id: chunk for chunk in matched}
    for chunk in matched:
        if not chunk.part:
            continue
        for sibling in by_group[chunk.group_key]:
            if match_type != "content_contains" or sibling.part[0] > chunk.part[0]:
                answer.setdefault(sibling.chunk_id, sibling)
    return sorted(answer.values(), key=lambda chunk: (chunk.url, str(chunk.group_key), chunk.part or (0, 0)))


def is_heading(question: str) -> bool:
    """Mục là tiêu đề, không phải câu hỏi: chữ IN HOA, hoặc ngắn (≤ 4 từ) không có dấu "?"."""
    letters = [char for char in question if char.isalpha()]
    upper_ratio = sum(char.isupper() for char in letters) / max(len(letters), 1)
    return upper_ratio >= 0.8 or ("?" not in question and len(question.split()) <= 4)


def topic_of(question: str, answer: list[KbChunk]) -> tuple[str, str]:
    topic = topic_by_keywords(question)
    if topic != OTHER_TOPIC:
        return topic, "question"
    for chunk in answer:
        topic = topic_by_keywords(f"{chunk.title} {chunk.section}")
        if topic != OTHER_TOPIC:
            return topic, "answer_title"
    return OTHER_TOPIC, "none"


def topic_by_keywords(text: str) -> str:
    lowered = " " + unicodedata.normalize("NFC", text).lower() + " "
    for topic, keywords in TOPIC_RULES:
        for keyword in keywords:
            if re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", lowered):
                return topic
    return OTHER_TOPIC


def add_content_equivalents(rows: list[FaqRow], chunks: list[KbChunk], by_id: dict[str, KbChunk]) -> None:
    """Thêm chunk cùng content_hash / nội dung giống ≥ 0.95 với chunk đáp án (ngoài chunk cùng câu ở trang khác)."""
    by_hash = defaultdict(list)
    for chunk in chunks:
        if chunk.content_hash:
            by_hash[chunk.content_hash].append(chunk.chunk_id)
    cache: dict[str, set[str]] = {}
    for row in rows:
        equivalent = set(row.equivalent_chunk_ids)
        for chunk_id in row.answer_chunk_ids:
            if chunk_id not in cache:
                cache[chunk_id] = equivalents_of(by_id[chunk_id], chunks, by_hash)
            equivalent |= cache[chunk_id]
        row.equivalent_chunk_ids = sorted(equivalent - set(row.answer_chunk_ids))


def equivalents_of(target: KbChunk, chunks: list[KbChunk], by_hash: dict) -> set[str]:
    found = set(by_hash.get(target.content_hash, [])) if target.content_hash else set()
    for chunk in chunks:
        if chunk.chunk_id == target.chunk_id or chunk.chunk_id in found:
            continue
        if not could_reach(target.norm_text, chunk.norm_text, EQUIVALENT_MIN):
            continue
        matcher = difflib.SequenceMatcher(None, target.norm_text, chunk.norm_text, autojunk=False)
        if matcher.quick_ratio() >= EQUIVALENT_MIN and matcher.ratio() >= EQUIVALENT_MIN:
            found.add(chunk.chunk_id)
    found.discard(target.chunk_id)
    return found


def question_in_chunk(row: FaqRow, by_id: dict[str, KbChunk]) -> bool:
    """Câu hỏi gốc có nguyên văn (đã chuẩn hoá) trong nội dung chunk đáp án không — bước viết lại dùng để kiểm độ trùng."""
    norm_question = normalize(row.question)
    return bool(norm_question) and any(norm_question in by_id[chunk_id].norm_text for chunk_id in row.answer_chunk_ids)


# ── 6. nhóm trùng giữa các câu ───────────────────────────────────────────────────────────────────────────────

def assign_dup_groups(rows: list[FaqRow]) -> None:
    """Nhóm trùng = thành phần liên thông của "cùng hãng và đáp án trùng" (is_duplicate);
    mỗi nhóm giữ 1 câu (keep_rank)."""
    matched = [row for row in rows if row.answer_chunk_ids]
    parent = {row.faq_id: row.faq_id for row in matched}

    def root(faq_id: str) -> str:
        while parent[faq_id] != faq_id:
            parent[faq_id] = parent[parent[faq_id]]
            faq_id = parent[faq_id]
        return faq_id

    for index, left in enumerate(matched):
        for right in matched[index + 1:]:
            if left.airline == right.airline and is_duplicate(left, right):
                parent[root(right.faq_id)] = root(left.faq_id)
    members = defaultdict(list)
    for row in matched:
        members[root(row.faq_id)].append(row)
    group_number = 0
    for group in sorted(members.values(), key=lambda items: items[0].faq_id):
        if len(group) < 2:
            continue
        group_number += 1
        keep = min(group, key=keep_rank)
        for row in group:
            row.dup_group = group_number
            row.dup_keep = row is keep


def is_duplicate(left: FaqRow, right: FaqRow) -> bool:
    left_ids, right_ids = set(left.answer_chunk_ids), set(right.answer_chunk_ids)
    if len(left_ids & right_ids) / len(left_ids | right_ids) >= DUP_JACCARD_MIN:
        return True
    left_cover = left_ids | set(left.equivalent_chunk_ids)
    right_cover = right_ids | set(right.equivalent_chunk_ids)
    return left_ids <= right_cover and right_ids <= left_cover


def keep_rank(row: FaqRow) -> tuple:
    """Giữ câu: không phải tiêu đề → khớp chắc hơn → có dấu "?" → ngắn hơn → faq_id."""
    return row.is_heading, MATCH_RANK[row.match_type], "?" not in row.question, len(row.question), row.faq_id


def is_usable(row: FaqRow) -> bool:
    """Dùng được: có đáp án, không phải câu Thai Vietjet, là câu giữ lại của nhóm trùng (nếu có nhóm)."""
    return row.match_type != "unmatched" and not row.drop_thai and row.dup_keep is not False


# ── 7. chọn mẫu phần A / B, ghép cặp phần C ──────────────────────────────────────────────────────────────────

def select_part_a(rows: list[FaqRow]) -> None:
    """Mỗi hãng: ≤ 20 câu / topic (topic ít hơn lấy hết) → thiếu 165 thì bù ngẫu nhiên phần dư, topic hay gặp trước."""
    rng = random.Random(SEED)
    for airline in ("VJ", "VN"):
        by_topic = defaultdict(list)
        for row in rows:
            if row.airline == airline and is_usable(row):
                by_topic[row.topic].append(row)
        chosen, leftover = [], []
        for topic in ALL_TOPICS:                     # thứ tự cố định → cùng seed, cùng kết quả
            pool = sorted(by_topic[topic], key=lambda row: row.faq_id)
            rng.shuffle(pool)
            chosen += pool[:PART_A_TOPIC_CAP]
            leftover += pool[PART_A_TOPIC_CAP:]
        rng.shuffle(leftover)
        leftover.sort(key=lambda row: row.topic not in FREQUENT_TOPICS)   # sort ổn định: giữ thứ tự ngẫu nhiên
        chosen += leftover[:max(PART_A_PER_AIRLINE - len(chosen), 0)]
        if len(chosen) > PART_A_PER_AIRLINE:          # tổng phần giới hạn đã vượt 165 → bớt ngẫu nhiên topic dày
            chosen = trim_to_target(chosen, rng)
        for row in chosen:
            row.selected_part_a = True


def trim_to_target(chosen: list[FaqRow], rng: random.Random) -> list[FaqRow]:
    """Bớt về 165: mỗi lượt bỏ 1 câu ngẫu nhiên của topic đang nhiều câu nhất (ngoài topic hay gặp trước)."""
    chosen = list(chosen)
    while len(chosen) > PART_A_PER_AIRLINE:
        counts = Counter(row.topic for row in chosen)
        topic = max(counts, key=lambda name: (name not in FREQUENT_TOPICS, counts[name], name))
        victims = [row for row in chosen if row.topic == topic]
        chosen.remove(rng.choice(victims))
    return chosen


def select_part_b(rows: list[FaqRow]) -> None:
    """~45 câu trong phần A, topic hay gặp, ~50/50 hãng: lần lượt (topic, hãng) lấy 1 câu tới khi đủ; mỗi hãng ≤ ceil(45/2).
    Trong (topic, hãng) ưu tiên câu không phải tiêu đề, chưa dùng ở rag_eval cũ."""
    rng = random.Random(SEED)
    per_airline_cap = math.ceil(PART_B_TARGET / 2)
    pools = {}
    for topic in FREQUENT_TOPICS:
        for airline in ("VJ", "VN"):
            pool = sorted((row for row in rows if row.selected_part_a and row.topic == topic and row.airline == airline),
                          key=lambda row: row.faq_id)
            rng.shuffle(pool)
            pool.sort(key=lambda row: (row.is_heading, row.in_old_rag_eval))
            pools[(topic, airline)] = pool
    taken, per_airline = 0, Counter()
    while taken < PART_B_TARGET and any(pools.values()):
        progressed = False
        for (topic, airline), pool in pools.items():
            if pool and taken < PART_B_TARGET and per_airline[airline] < per_airline_cap:
                pool.pop(0).selected_part_b = True
                taken += 1
                per_airline[airline] += 1
                progressed = True
        if not progressed:
            break


def cross_airline_pairs(rows: list[FaqRow]) -> list[dict]:
    """Cặp (VJ, VN) cùng topic, hỏi cùng ý: điểm = 0.6 · Jaccard từ nội dung + 0.4 · difflib (đã bỏ tên hãng / từ
    rỗng); chọn tham lam theo điểm, mỗi câu 1 cặp, ≤ PAIR_MAX_PER_TOPIC / topic. Chọn trong câu dùng được (không bắt buộc
    thuộc phần A — phần C ghép câu mới)."""
    usable = [row for row in rows if is_usable(row) and row.topic != OTHER_TOPIC and not row.is_heading]
    vj = [row for row in usable if row.airline == "VJ"]
    vn = [row for row in usable if row.airline == "VN"]
    candidates = []
    for left in vj:
        for right in vn:
            if left.topic != right.topic:
                continue
            score, shared, ratio = pair_score(left.question, right.question)
            if score >= PAIR_MIN_SCORE and shared:
                candidates.append((score, left, right, shared, ratio))
    candidates.sort(key=lambda item: (-item[0], item[1].faq_id, item[2].faq_id))
    used, per_topic, pairs = set(), Counter(), []
    for score, left, right, shared, ratio in candidates:
        if len(pairs) >= PAIR_TARGET:
            break
        if left.faq_id in used or right.faq_id in used or per_topic[left.topic] >= PAIR_MAX_PER_TOPIC:
            continue
        used |= {left.faq_id, right.faq_id}
        per_topic[left.topic] += 1
        pairs.append({"vj_faq_id": left.faq_id, "vn_faq_id": right.faq_id, "topic": left.topic,
                      "vj_question": left.question, "vn_question": right.question, "score": round(score, 3),
                      "reason": f"cùng topic \"{left.topic}\"; từ chung: {', '.join(sorted(shared))}; "
                                f"tương đồng chuỗi {ratio:.2f}"})
    return pairs


def pair_score(left: str, right: str) -> tuple[float, set[str], float]:
    left_words, right_words = content_words(left), content_words(right)
    shared = left_words & right_words
    jaccard = len(shared) / max(len(left_words | right_words), 1)
    ratio = similarity(" ".join(sorted(left_words)), " ".join(sorted(right_words)))
    return 0.6 * jaccard + 0.4 * ratio, shared, ratio


def content_words(text: str) -> set[str]:
    return {word for word in WORD.findall(text.lower()) if word not in STOPWORDS and len(word) > 1}


# ── 8. ghi file ───────────────────────────────────────────────────────────────────────────────────────────────

def write_outputs(out_dir: Path, rows: list[FaqRow], pairs: list[dict], chunks: list[KbChunk]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "faq_mapping.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(asdict(row), ensure_ascii=False) + "\n")
    with (out_dir / "cross_airline_pairs.jsonl").open("w", encoding="utf-8") as handle:
        for pair in pairs:
            handle.write(json.dumps(pair, ensure_ascii=False) + "\n")
    (out_dir / "faq_mapping_summary.md").write_text(summary(rows, pairs, chunks), encoding="utf-8")


def summary(rows: list[FaqRow], pairs: list[dict], chunks: list[KbChunk]) -> str:
    lines = [f"# rag_eval_v2 — bước 2.1b: câu FAQ 2 hãng → chunk, chọn mẫu ({date.today():%d/%m/%Y})", "",
             f"Kho: `{COLLECTION_NAME}` ({len(chunks)} chunk không ẩn). Script: `scripts/evaluation/map_faq_answer_chunks.py` "
             f"(chỉ đọc, không LLM / model). Seed {SEED}.", ""]
    lines += SOURCE_NOTE
    lines += overview_section(rows)
    lines += vj_source_section(rows)
    lines += topic_tables(rows)
    lines += dup_section(rows)
    lines += pairs_section(pairs)
    lines += part_b_section(rows)
    lines += rules_section()
    return "\n".join(lines) + "\n"


def by_airline(rows: list[FaqRow], condition) -> tuple[int, int]:
    vj = sum(1 for row in rows if row.airline == "VJ" and condition(row))
    vn = sum(1 for row in rows if row.airline == "VN" and condition(row))
    return vj, vn


def overview_section(rows: list[FaqRow]) -> list[str]:
    def line(label: str, condition) -> str:
        vj, vn = by_airline(rows, condition)
        return f"| {label} | {vj} | {vn} | {vj + vn} |"
    lines = ["## 1. Tổng quan", "", "| | VJ | VN | Tổng |", "|---|---|---|---|",
             line("Câu (dòng faq_mapping)", lambda row: True)]
    for match_type in ("kb_faq", "section_exact", "section_fuzzy", "content_contains", "unmatched"):
        lines.append(line(f"match_type = {match_type}", lambda row, value=match_type: row.match_type == value))
    lines += [line("drop_thai", lambda row: row.drop_thai),
              line("is_heading", lambda row: row.is_heading),
              line("có ở nhiều trang (trang khác → equivalent)", lambda row: bool(row.other_page_urls)),
              line("có equivalent_chunk_ids", lambda row: bool(row.equivalent_chunk_ids)),
              line("trong nhóm trùng, bị gộp (dup_keep = false)", lambda row: row.dup_keep is False),
              line("**dùng được** (có đáp án, không Thai, không bị gộp)", is_usable),
              line("**phần A** (selected_part_a)", lambda row: row.selected_part_a),
              line("**phần B** (selected_part_b)", lambda row: row.selected_part_b),
              line("đã dùng ở rag_eval cũ (dùng được)", lambda row: is_usable(row) and row.in_old_rag_eval)]
    usable_vj, usable_vn = by_airline(rows, is_usable)
    in_chunk_vj, in_chunk_vn = by_airline(rows, lambda row: is_usable(row) and row.question_in_chunk)
    lines += ["", "**question_in_chunk** (câu hỏi gốc có nguyên văn trong chunk đáp án — câu dùng được): "
                  f"VJ {in_chunk_vj} / {usable_vj} ({100 * in_chunk_vj / max(usable_vj, 1):.1f} %), "
                  f"VN {in_chunk_vn} / {usable_vn} ({100 * in_chunk_vn / max(usable_vn, 1):.1f} %). "
                  "→ phần A viết lại câu phải đổi cách diễn đạt, không chép câu FAQ.", ""]
    sizes = [len(row.answer_chunk_ids) for row in rows if row.answer_chunk_ids]
    lines += [f"Chunk đáp án / câu: trung bình {sum(sizes) / max(len(sizes), 1):.2f}, tối đa {max(sizes, default=0)}.", ""]
    return lines


def vj_source_section(rows: list[FaqRow]) -> list[str]:
    """Trang nguồn của câu VJ theo nhóm đường dẫn (faq / cẩm nang / khác) — để biết câu "FAQ" VJ đến từ đâu."""
    groups = Counter()
    pages = Counter()
    for row in rows:
        if row.airline != "VJ" or not row.urls:
            continue
        url = row.urls[0]
        groups[page_kind(url)] += 1
        pages[url] += 1
    lines = ["## 2. Trang nguồn của câu VJ", "", "| Loại trang | Câu |", "|---|---|"]
    lines += [f"| {kind} | {number} |" for kind, number in groups.most_common()]
    lines += ["", "<details><summary>Câu theo trang</summary>", "", "| Trang | Câu |", "|---|---|"]
    lines += [f"| {url} | {number} |" for url, number in pages.most_common()]
    lines += ["", "</details>", ""]
    return lines


def page_kind(url: str) -> str:
    lowered = url.lower()
    if "/faq" in lowered:
        return "trang FAQ (/faq/)"
    if "cam-nang" in lowered:
        return "cẩm nang du lịch (/news/cam-nang…)"
    if "skyjoy" in lowered:
        return "SkyJoy"
    return "khác"


def topic_tables(rows: list[FaqRow]) -> list[str]:
    usable = Counter((row.topic, row.airline) for row in rows if is_usable(row))
    part_a = Counter((row.topic, row.airline) for row in rows if row.selected_part_a)
    total_a = sum(part_a.values())
    lines = [f"## 3. Topic × hãng — trước (dùng được) và sau chọn mẫu phần A (≤ {PART_A_TOPIC_CAP} / topic / hãng)", "",
             "| Topic | VJ trước | VN trước | VJ phần A | VN phần A | Tổng phần A | % |", "|---|---|---|---|---|---|---|"]
    for topic in sorted(ALL_TOPICS, key=lambda name: -(part_a[(name, "VJ")] + part_a[(name, "VN")])):
        selected = part_a[(topic, "VJ")] + part_a[(topic, "VN")]
        lines.append(f"| {topic} | {usable[(topic, 'VJ')]} | {usable[(topic, 'VN')]} | {part_a[(topic, 'VJ')]} | "
                     f"{part_a[(topic, 'VN')]} | {selected} | {100 * selected / max(total_a, 1):.1f} |")
    vj_before, vn_before = by_airline(rows, is_usable)
    vj_after, vn_after = by_airline(rows, lambda row: row.selected_part_a)
    lines.append(f"| **Tổng** | {vj_before} | {vn_before} | {vj_after} | {vn_after} | {vj_after + vn_after} | 100 |")
    source = Counter(row.topic_source for row in rows if row.selected_part_a)
    lines += ["", f"Nguồn topic (phần A): câu hỏi {source['question']}, tiêu đề chunk đáp án {source['answer_title']}, "
                  f"không gắn được {source['none']}.", ""]
    return lines


def dup_section(rows: list[FaqRow]) -> list[str]:
    groups = defaultdict(list)
    for row in rows:
        if row.dup_group:
            groups[row.dup_group].append(row)
    per_airline = Counter(members[0].airline for members in groups.values())
    multi_page = by_airline(rows, lambda row: bool(row.other_page_urls))
    lines = ["## 4. Trùng lặp", "",
             f"- Cùng 1 câu hỏi ở nhiều trang (đã gộp thành 1 dòng, trang khác → equivalent_chunk_ids): VJ {multi_page[0]}, "
             f"VN {multi_page[1]} câu.",
             f"- Nhóm trùng giữa các câu (đáp án trùng: Jaccard chunk đáp án ≥ {DUP_JACCARD_MIN} hoặc đáp án "
             f"nằm trong chunk tương đương của nhau): VJ {per_airline['VJ']}, VN {per_airline['VN']} nhóm. ✅ = đề xuất giữ.", ""]
    for number, members in sorted(groups.items()):
        lines.append(f"- **Nhóm {number}** ({members[0].airline}, {len(members)} câu)")
        lines += [f"  - {'✅' if member.dup_keep else '  '} {member.faq_id} {member.question}" for member in members]
    lines.append("")
    return lines


def pairs_section(pairs: list[dict]) -> list[str]:
    lines = [f"## 5. Cặp VJ–VN ứng viên cho phần C ({len(pairs)})", "",
             "| VJ | Câu VJ | VN | Câu VN | Topic | Điểm |", "|---|---|---|---|---|---|"]
    lines += [f"| {pair['vj_faq_id']} | {cell(pair['vj_question'])} | {pair['vn_faq_id']} | {cell(pair['vn_question'])} | "
              f"{pair['topic']} | {pair['score']} |" for pair in pairs]
    lines.append("")
    return lines


def part_b_section(rows: list[FaqRow]) -> list[str]:
    chosen = sorted((row for row in rows if row.selected_part_b), key=lambda row: (row.topic, row.airline, row.faq_id))
    counts = Counter(row.airline for row in chosen)
    lines = [f"## 6. Câu phần B ({len(chosen)}: VJ {counts['VJ']}, VN {counts['VN']})", "",
             "| Topic | Hãng | faq_id | Câu FAQ |", "|---|---|---|---|"]
    lines += [f"| {row.topic} | {row.airline} | {row.faq_id} | {cell(row.question)} |" for row in chosen]
    lines.append("")
    return lines


def rules_section() -> list[str]:
    lines = ["## 7. Luật từ khoá gắn topic (thứ tự = ưu tiên; so chữ thường có dấu, nguyên từ)", ""]
    lines += [f"{index}. **{topic}**: {', '.join(keywords)}" for index, (topic, keywords) in enumerate(TOPIC_RULES, 1)]
    lines += [f"{len(TOPIC_RULES) + 1}. **{OTHER_TOPIC}**: không khớp luật nào (thử câu hỏi trước, rồi tiêu đề trang + "
              "section của chunk đáp án).", ""]
    return lines


def cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


if __name__ == "__main__":
    main()
