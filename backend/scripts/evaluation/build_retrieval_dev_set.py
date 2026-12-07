"""
scripts/evaluation/build_retrieval_dev_set.py — dựng bộ câu hỏi đánh giá TRUY XUẤT (RAG giai đoạn A) → bản nháp cho người duyệt.

    python -m scripts.evaluation.build_retrieval_dev_set --no-llm        # chỉ dựng câu hỏi + pool ứng viên, KHÔNG gọi OpenAI
    python -m scripts.evaluation.build_retrieval_dev_set                 # + LABEL_MODEL đề xuất ý bắt buộc / chunk liên quan
    python -m scripts.evaluation.build_retrieval_dev_set --apply-review  # CSV đã duyệt → data/eval/rag_eval.jsonl (không gọi gì)

Nguồn câu hỏi: eval_questions_90.json, faq_questions.md (data/archive/dum_data), chat_turn_logs (CHỈ ĐỌC — transaction
READ ONLY), chủ đề thiếu trong data/kb_stats/<ngày mới nhất>/08_topic_coverage.csv, + câu viết tay (so sánh 2 hãng,
không có đáp án). Biến thể không dấu / viết tắt / sai chính tả sinh bằng luật, cố định seed → chạy lại ra cùng bộ.
Mỗi câu, mỗi hãng: gộp top-20 dense, top-20 sparse (BM25), top-20 hybrid RRF hiện tại (kb_search.hybrid_search) — cùng
bộ lọc category chính sách + còn hạn + bỏ chunk ẩn, KHÔNG lọc phạm vi (pool rộng hơn app) → LLM đọc pool, đề
xuất 2–4 ý bắt buộc (kèm hãng, từ khoá CHÉP NGUYÊN VĂN, chunk chứng cứ) + chunk liên quan; code kiểm từ khoá có thật
trong chunk chứng cứ. Chia dev / test cố định seed, phân tầng theo nhóm.
Đọc: Qdrant (query_points), Postgres chat_turn_logs (READ ONLY). NẠP model embed. Gọi OpenAI (trừ --no-llm; nhãn đã có
trong bản nháp cũ với cùng câu hỏi + hãng được dùng lại, --relabel để gán lại).
Ghi: data/eval/rag_eval_draft.jsonl, data/eval/rag_eval_review.csv; --apply-review ghi data/eval/rag_eval.jsonl.
"""
import argparse
import asyncio
import csv
import json
import os
import random
import re
import sys
import time
import unicodedata
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import text

from app.ai_orchestrator.graph.policy_by_airline import named_airlines
from app.ai_orchestrator.rag import kb_search, retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE
from app.core.config import CHAT_MODEL
from app.core.llm_setup import openai_chat
from app.database.database import engine
from scripts.evaluation import paths as eval_paths

SEED = 20261123                      # cố định → cùng câu hỏi, cùng biến thể, cùng chia dev / test mỗi lần chạy
DEV_SIZE = 100                       # còn lại là test (~60)
POOL_TOP = 20                        # top mỗi cách tìm (dense / sparse / hybrid), mỗi hãng
LABEL_MODEL = CHAT_MODEL             # gpt-5.6-luna (effort "none" + temperature 0 — llm_setup.openai_chat)
LABEL_CONCURRENCY = 6
LABEL_TIMEOUT_S = 90                 # prompt dài (~40–80 chunk) → chờ lâu hơn 30 s mặc định của app
CHUNK_PROMPT_CHARS = 900             # cắt nội dung mỗi chunk trong prompt gán nhãn (chunk p90 ≈ 400 token ≈ 1400 ký tự)
MAX_RELEVANT = 8
MAX_MUST_INCLUDE = 4
MAX_KEYWORDS = 3
# lần gán nhãn đầu (23/11/2026): LLM vẫn đánh "trả lời được" rồi viết ý "Không có thông tin về X" / "hãng không có X"
NOT_AN_ANSWER = re.compile(r"^\s*(không có thông tin|không tìm thấy|không đề cập|chưa có thông tin)", re.IGNORECASE)
FAQ_LAST_VIETJET_NO = 107            # faq_questions.md: câu 1–107 lấy từ FAQ Vietjet, 108+ từ FAQ Vietnam Airlines
FAQ_MAX_CHARS = 170                  # câu FAQ quá dài (kể lể nhiều điều kiện) khó làm biến thể tự nhiên
AIRLINE_NAMES = {"VN": "Vietnam Airlines", "VJ": "Vietjet"}
BOTH_AIRLINES = ["VN", "VJ"]         # câu không nêu hãng → node policy tìm VN + VJ (CLAUDE.md)

GROUP_STANDARD = "chuẩn"
GROUP_NO_ACCENT = "không dấu"
GROUP_ABBREVIATION = "viết tắt"
GROUP_TYPO = "sai chính tả"
GROUP_NO_AIRLINE = "không nêu hãng"
GROUP_COMPARE = "so sánh 2 hãng"
GROUP_MISSING_TOPIC = "chủ đề thiếu"
GROUP_REAL = "câu thật"
GROUP_NO_ANSWER = "không có đáp án"
# số câu mỗi nhóm (tổng 160); nhóm 1 hãng chia đôi VN / VJ
PER_AIRLINE_COUNTS = {GROUP_STANDARD: 26, GROUP_NO_ACCENT: 6, GROUP_ABBREVIATION: 6, GROUP_TYPO: 6,
                      GROUP_MISSING_TOPIC: 10}
NO_AIRLINE_COUNT = 16

# câu FAQ của Thai Vietjet (VZ) — hãng khác, kho không có
OTHER_CARRIER = re.compile(r"thai ?viet ?jet|\(vz\)|\bvz\b|thái lan", re.IGNORECASE)
FAQ_LINE = re.compile(r"^(\d+)\.\s+(.+?)\s*$")
REAL_POLICY_TAG = "[KIẾN THỨC NGHIỆP VỤ"
# câu thật có ý chính sách nhưng bị gắn nhầm ngoài phạm vi / gộp lượt tìm vé
REAL_POLICY_HINT = re.compile(r"hành lý|sạc dự phòng|suất ăn|sức khỏe|đổi vé|mấy tháng tuổi", re.IGNORECASE)
# phụ thuộc kết quả tìm vé / khuyến mãi — không phải câu truy xuất chính sách thuần
REAL_EXCLUDE = re.compile(r"tìm vé|chuyến rẻ nhất|vé 0 đồng|khuyến mãi", re.IGNORECASE)
LEADING_NUMBER = re.compile(r"^\s*\d+\.\s*")      # người dùng dán nguyên dòng FAQ "183. Nếu…"
REAL_SQL = text("SELECT DISTINCT user_message, final_context LIKE :tag AS is_policy FROM chat_turn_logs "
                "WHERE user_message IS NOT NULL ORDER BY user_message")

COMPARE_QUESTIONS = [
    "Hành lý xách tay của Vietnam Airlines và Vietjet khác nhau thế nào?",
    "So sánh phí đổi vé của Vietnam Airlines và Vietjet.",
    "Hãng nào cho hành lý ký gửi miễn cước nhiều hơn, Vietnam Airlines hay Vietjet?",
    "Phụ nữ mang thai bay Vietnam Airlines và Vietjet có quy định khác nhau không?",
    "Quy định trẻ em đi một mình của Vietnam Airlines và Vietjet khác gì nhau?",
    "So sánh điều kiện hoàn vé giữa Vietnam Airlines và Vietjet.",
    "Quầy thủ tục của Vietnam Airlines và Vietjet đóng trước giờ bay bao lâu, hãng nào sớm hơn?",
    "Vietnam Airlines và Vietjet hãng nào cho vận chuyển thú cưng?",
    "So sánh quy định mang chất lỏng lên máy bay của VN và VJ.",
    "Em bé dưới 2 tuổi đi Vietnam Airlines và Vietjet có hành lý miễn cước không, khác nhau thế nào?",
    "Hạng Thương gia Vietnam Airlines và SkyBOSS Vietjet có quyền lợi gì khác nhau?",
    "Check-in online của Vietnam Airlines và Vietjet mở trước giờ bay bao lâu?",
]
# câu trong lĩnh vực hãng bay nhưng kho không có thông tin (LLM gán nhãn xác nhận lại; người duyệt quyết định)
NO_ANSWER_QUESTIONS = [
    ("VN", "Vietnam Airlines có cho thuê pin sạc laptop trên máy bay không?"),
    ("VN", "Lương tiếp viên Vietnam Airlines một tháng bao nhiêu?"),
    ("VN", "Vietnam Airlines có tổ chức tour du lịch Nam Cực không?"),
    ("VN", "Mật khẩu wifi phòng chờ Bông Sen của Vietnam Airlines ở Nội Bài là gì?"),
    ("VN", "Giá cổ phiếu HVN của Vietnam Airlines hôm nay là bao nhiêu?"),
    ("VN", "Vietnam Airlines có bán vé tàu hỏa Bắc – Nam không?"),
    ("VN", "Phi công Vietnam Airlines phải bay bao nhiêu giờ mỗi tháng?"),
    ("VN", "Vietnam Airlines có phục vụ lẩu nóng trên chuyến bay không?"),
    ("VJ", "Vietjet có dịch vụ đưa đón bằng trực thăng từ sân bay không?"),
    ("VJ", "Lương phi công Vietjet bao nhiêu một tháng?"),
    ("VJ", "Phòng chờ SkyBOSS của Vietjet có phòng tập gym không?"),
    ("VJ", "Vietjet có trông giữ thú cưng tại sân bay khi khách đi du lịch không?"),
    ("VJ", "Vietjet có tổ chức đám cưới trên máy bay theo yêu cầu không?"),
    ("VJ", "Giá cổ phiếu VJC của Vietjet hôm nay là bao nhiêu?"),
    ("VJ", "Vietjet có cho khách thử lái máy bay mô phỏng trong phòng chờ không?"),
    ("VJ", "Số điện thoại riêng của tổng giám đốc Vietjet là gì?"),
]
# chủ đề POLICY không khớp tiêu đề trang / mục nào (kb_stats 08) → 1 câu hỏi mẫu, {airline} = tên hãng
MISSING_TOPIC_QUESTIONS = {
    "mua thêm hành lý": "Làm sao để mua thêm hành lý ký gửi sau khi đã đặt vé {airline}?",
    "để quên đồ trên máy bay": "Tôi để quên đồ trên máy bay {airline} thì làm sao lấy lại?",
    "sạc dự phòng": "Được mang sạc dự phòng bao nhiêu mAh lên máy bay {airline}?",
    "thiết bị điện tử": "Mang laptop, máy tính bảng lên máy bay {airline} có quy định gì?",
    "vật phẩm cấm": "Những vật phẩm nào bị cấm mang lên máy bay {airline}?",
    "đồ có mùi": "Có được mang sầu riêng, mắm tôm lên máy bay {airline} không?",
    "rượu bia": "Được mang bao nhiêu lít rượu lên máy bay {airline}?",
    "kim tiêm y tế": "Tôi bị tiểu đường, có được mang kim tiêm insulin lên máy bay {airline} không?",
    "nhạc cụ": "Mang đàn guitar lên máy bay {airline} thì quy định thế nào?",
    "dụng cụ thể thao": "Vận chuyển gậy golf, xe đạp trên chuyến bay {airline} thế nào?",
    "hoa và cây": "Có được mang hoa tươi, cây cảnh lên máy bay {airline} không?",
    "xe đẩy em bé": "Có được mang xe đẩy em bé lên máy bay {airline} miễn phí không?",
    "em bé sơ sinh": "Em bé sơ sinh bao nhiêu ngày tuổi thì được bay {airline}?",
    "hành khách khuyết tật": "Hành khách khuyết tật đi {airline} được hỗ trợ những gì?",
    "ưu đãi sinh viên": "{airline} có ưu đãi giá vé cho sinh viên không?",
    "vé khứ hồi bỏ chặng": "Vé khứ hồi {airline}, không bay chặng đi thì chặng về có bị hủy không?",
    "đổi tên hành khách": "Có được đổi tên hành khách trên vé {airline} không, phí bao nhiêu?",
    "đặt trùng vé": "Lỡ đặt trùng 2 vé {airline} cho cùng một người thì xử lý thế nào?",
    "đổi lịch bay từ hãng": "{airline} tự đổi giờ bay của tôi thì tôi được hỗ trợ gì?",
    "giờ đóng quầy": "Quầy thủ tục {airline} đóng trước giờ bay bao lâu?",
    "suất ăn đặc biệt": "Đặt suất ăn chay trên chuyến bay {airline} thế nào?",
    "hóa đơn VAT": "Làm sao lấy hóa đơn VAT cho vé {airline}?",
    "liên hệ tổng đài": "Số tổng đài chăm sóc khách hàng của {airline} là bao nhiêu?",
    "di chuyển giữa nhà ga": "Nối chuyến {airline} ở Tân Sơn Nhất, đi từ nhà ga quốc nội sang quốc tế thế nào?",
    "wifi và giải trí": "Trên máy bay {airline} có wifi và giải trí không?",
    "tích dặm": "Bay {airline} có được tích điểm / tích dặm không?",
    "hội viên FUN": "Chương trình hội viên FUN của {airline} có quyền lợi gì?",
    "credit shell": "Credit shell của {airline} là gì, dùng thế nào?",
}
# viết tắt kiểu chat (dài trước ngắn: "như thế nào" trước "thế nào", "vé máy bay" trước "máy bay")
ABBREVIATIONS = [("vietnam airlines", "vna"), ("vietjet air", "vj"), ("vietjet", "vj"), ("như thế nào", "ntn"),
                 ("thế nào", "ntn"), ("hành lý", "hl"), ("không", "ko"), ("được", "dc"), ("bao nhiêu", "bn"),
                 ("vé máy bay", "vé"), ("chuyến bay", "cb"), ("máy bay", "mb"), ("với", "vs"), ("người", "ng"),
                 ("tôi", "mình"), ("trẻ em", "trẻ"), ("hộ chiếu", "hc"), ("điện thoại", "đt"), ("thông tin", "tt")]
MIN_ABBREVIATIONS = 2                # ít hơn → câu gần như nguyên bản, không đáng là biến thể
TYPO_WORDS = 3                       # số từ bị gõ sai mỗi câu
TONE_MARKS = ["̀", "́", "̉", "̃", "̣"]   # huyền sắc hỏi ngã nặng (dạng tách NFD)
PROTECTED_WORDS = re.compile(r"vietnam|airlines|vietjet|skyboss|lotusmiles", re.IGNORECASE)

LABEL_PROMPT = """Bạn gán nhãn bộ đánh giá TRUY XUẤT cho chatbot hãng bay. CHỈ dựa vào nội dung các đoạn (chunk) bên dưới,
không dùng hiểu biết riêng.

Câu hỏi: {question}
Hãng cần trả lời: {airlines}

Các đoạn lấy từ kho tri thức:
{chunks}

Trả về (theo đúng thứ tự):
- note: ≤ 40 từ — với từng hãng: đoạn nào nói TRỰC TIẾP điều khách hỏi, hoặc vì sao không có / chỉ trả lời một phần
  / các trang mâu thuẫn.
- answerable_airlines: các hãng (trong {codes}) có ít nhất 1 đoạn nói TRỰC TIẾP điều khách hỏi (hỏi trực thăng → đoạn
  phải nói về trực thăng; hỏi lương → đoạn phải nói về lương). Đoạn chỉ cùng chủ đề rộng (phòng chờ, thú cưng, suất
  ăn…) mà không nói điều được hỏi → hãng đó KHÔNG trả lời được. Không hãng nào → [].
- must_include: 2–4 ý bắt buộc một câu trả lời đúng phải có, chia cho các hãng trong answerable_airlines (mỗi hãng
  ≥ 1 ý), lấy từ nội dung đoạn. answerable_airlines rỗng → []. "Không có thông tin…" / suy đoán "hãng không có
  dịch vụ X" KHÔNG bao giờ là ý bắt buộc. Mỗi ý:
  - airline: mã hãng (VN / VJ)
  - point: 1 câu khẳng định ngắn (≤ 25 từ), có số liệu / điều kiện cụ thể nếu đoạn có
  - keywords: 1–3 cụm CHÉP NGUYÊN VĂN (đúng chính tả, dấu, khoảng trắng) từ nội dung đoạn chứng cứ, mỗi cụm 1–5 từ,
    đặc trưng cho ý: ưu tiên số + đơn vị ("7 kg", "24 giờ"), tên dịch vụ / giấy tờ. KHÔNG chép câu hỏi, tiêu đề mục,
    cụm dài; KHÔNG chọn từ chung ("hành lý", "hành khách", "quầy làm thủ tục")
  - evidence: số thứ tự các đoạn chứa ý đó
- relevant: số thứ tự các đoạn chứa TRỰC TIẾP thông tin trả lời (tối đa {max_relevant}, liên quan nhất trước). Đoạn chỉ
  cùng chủ đề chung, quảng cáo, mục lục, danh sách sân bay → KHÔNG tính. Không hãng nào trả lời được → [].
"""


class MustIncludeLabel(BaseModel):
    airline: str
    point: str
    keywords: list[str]
    evidence: list[int]


class QuestionLabel(BaseModel):
    note: str                        # đứng đầu: structured output sinh theo thứ tự → LLM xét từng hãng trước khi kết luận
    answerable_airlines: list[str]
    must_include: list[MustIncludeLabel]
    relevant: list[int]


@dataclass
class EvalQuestion:
    id: str
    group: str
    source: str
    question: str
    airlines: list[str]              # hãng truyền vào retrieve (như node policy: nêu hãng → hãng đó, không → VN + VJ)
    split: str = ""
    base_question: str = ""          # biến thể: câu gốc — pool gộp thêm kết quả tìm câu gốc (xem build_pools)


@dataclass
class PoolChunk:
    chunk_id: str                    # id point Qdrant (= Candidate.chunk_id của retrieval)
    airline: str
    category: str
    url: str
    url_id: int | None
    title: str
    section: str
    text: str
    parent_text: str
    ranks: dict[str, int] = field(default_factory=dict)    # dense / sparse / hybrid → hạng (1 = cao nhất)

    def best_rank(self) -> int:
        return min(self.ranks.values())


@dataclass
class DraftRecord:
    id: str
    split: str
    group: str
    source: str
    question: str
    airlines: list[str]
    answerable_airlines: list[str] | None = None     # None: chưa gán nhãn (--no-llm)
    must_include: list[dict] = field(default_factory=list)
    relevant: list[dict] = field(default_factory=list)
    llm_note: str = ""
    pool_size: int = 0
    label_model: str = ""
    label_tokens: int = 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    # .env bật LangSmith cho app; gán nhãn không cần trace (gửi 160 prompt dài ra ngoài, hết hạn mức → lỗi 429).
    # load_dotenv không ghi đè biến đã có, langsmith đọc biến lúc gọi LLM đầu tiên → đặt ở đây là đủ
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    args = _parser().parse_args(argv)
    if args.apply_review:
        return apply_review(Path(args.draft), Path(args.review), Path(args.out_final))
    questions = build_questions()
    if args.limit:
        questions = questions[:args.limit]
    print(f"{len(questions)} câu hỏi — " + ", ".join(f"{group}: {count}" for group, count in _count_groups(questions)))
    started = time.perf_counter()
    pools = asyncio.run(build_pools(questions))
    print(f"Pool ứng viên xong sau {time.perf_counter() - started:.0f} s "
          f"(trung bình {sum(len(pool) for pool in pools.values()) / max(1, len(pools)):.0f} chunk / câu).")
    previous = {} if args.relabel else _previous_labels(Path(args.draft))
    records = asyncio.run(label_all(questions, pools, previous, use_llm=not args.no_llm))
    write_draft(records, Path(args.draft))
    write_review_csv(records, Path(args.review))
    _print_summary(records)
    print(f"\nĐã ghi {args.draft}\nĐã ghi {args.review}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.evaluation.build_retrieval_dev_set",
                                     description="Dựng bộ câu hỏi đánh giá truy xuất (bản nháp + CSV duyệt)")
    parser.add_argument("--no-llm", action="store_true", help="chỉ dựng câu hỏi + pool, không gọi OpenAI")
    parser.add_argument("--relabel", action="store_true", help="gán nhãn lại cả câu đã có nhãn trong bản nháp cũ")
    parser.add_argument("--limit", type=int, help="chỉ N câu đầu (chạy thử)")
    parser.add_argument("--apply-review", action="store_true", help="đọc CSV đã duyệt → ghi rag_eval.jsonl")
    parser.add_argument("--draft", default=str(eval_paths.RAG_EVAL_DRAFT))
    parser.add_argument("--review", default=str(eval_paths.RAG_EVAL_REVIEW))
    parser.add_argument("--out-final", default=str(eval_paths.RAG_EVAL))
    return parser


# ── 1. câu hỏi ────────────────────────────────────────────────────────────────────────────────────────────────

def build_questions() -> list[EvalQuestion]:
    rng = random.Random(SEED)
    eval90 = json.loads(eval_paths.QUESTIONS.read_text(encoding="utf-8"))
    used_faq_numbers = {item["source_no"] for item in eval90}
    questions = standard_questions(eval90, rng)
    questions += variant_questions(faq_questions(), used_faq_numbers, rng)
    questions += no_airline_questions(eval90, rng)
    questions += [EvalQuestion("", GROUP_COMPARE, "viết tay", question, BOTH_AIRLINES) for question in COMPARE_QUESTIONS]
    questions += missing_topic_questions(rng)
    questions += real_questions()
    questions += [EvalQuestion("", GROUP_NO_ANSWER, "viết tay", question, [airline])
                  for airline, question in NO_ANSWER_QUESTIONS]
    for number, question in enumerate(questions, 1):
        question.id = f"rag-{number:03d}"
    assign_splits(questions, rng)
    return questions


def standard_questions(eval90: list[dict], rng: random.Random) -> list[EvalQuestion]:
    """Câu FAQ gốc (eval_questions_90 nhóm VN / VJ); câu không nêu hãng → thêm "Với <hãng>, " (node policy chỉ lọc
    1 hãng khi câu nêu hãng)."""
    questions = []
    for airline in BOTH_AIRLINES:
        items = [item for item in eval90 if item["group"] == airline and not OTHER_CARRIER.search(item["question"])]
        for item in rng.sample(items, PER_AIRLINE_COUNTS[GROUP_STANDARD]):
            questions.append(EvalQuestion("", GROUP_STANDARD, f"eval_questions_90 {item['id']}",
                                          with_airline(item["question"], airline), [airline]))
    return questions


def faq_questions() -> list[tuple[int, str, str]]:
    """(số thứ tự, câu hỏi, hãng) từ faq_questions.md — bỏ câu của Thai Vietjet."""
    items = []
    for line in eval_paths.FAQ_QUESTIONS.read_text(encoding="utf-8").splitlines():
        match = FAQ_LINE.match(line)
        if not match or OTHER_CARRIER.search(match.group(2)):
            continue
        number = int(match.group(1))
        items.append((number, match.group(2), "VJ" if number <= FAQ_LAST_VIETJET_NO else "VN"))
    return items


def variant_questions(faq: list[tuple[int, str, str]], used_numbers: set[int],
                      rng: random.Random) -> list[EvalQuestion]:
    """Không dấu / viết tắt / sai chính tả từ câu FAQ CHƯA dùng ở eval_questions_90 (mỗi câu gốc dùng 1 lần)."""
    questions = []
    for airline in BOTH_AIRLINES:
        pool = [(number, question) for number, question, owner in faq
                if owner == airline and number not in used_numbers and _usable_faq(question)]
        rng.shuffle(pool)
        for group, make in ((GROUP_NO_ACCENT, strip_accents), (GROUP_ABBREVIATION, abbreviate), (GROUP_TYPO, None)):
            taken = 0
            while taken < PER_AIRLINE_COUNTS[group] and pool:
                number, original = pool.pop()
                base = with_airline(original, airline)
                variant = make(base) if make else add_typos(base, random.Random(f"{SEED}-{number}"))
                if variant is None:
                    continue                    # viết tắt: câu không đủ cụm để viết tắt → lấy câu khác
                questions.append(EvalQuestion("", group, f"faq_questions.md #{number}: {base}", variant, [airline],
                                              base_question=base))
                taken += 1
    return questions


def _usable_faq(question: str) -> bool:
    return len(question) <= FAQ_MAX_CHARS and not question.isupper() and question.rstrip().endswith("?")


def no_airline_questions(eval90: list[dict], rng: random.Random) -> list[EvalQuestion]:
    items = [item for item in eval90 if item["group"] == "GENERAL" and not named_airlines(item["question"].lower())]
    return [EvalQuestion("", GROUP_NO_AIRLINE, f"eval_questions_90 {item['id']}", item["question"], BOTH_AIRLINES)
            for item in rng.sample(items, NO_AIRLINE_COUNT)]


def missing_topic_questions(rng: random.Random) -> list[EvalQuestion]:
    """Cặp (chủ đề, hãng) không khớp tiêu đề trang / mục theo cả 2 cách (kb_stats 08) → câu hỏi mẫu."""
    rows = _read_csv(_latest_topic_coverage())
    questions = []
    for airline in BOTH_AIRLINES:
        topics = [row["topic"] for row in rows if row["airline"] == airline
                  and row["title_phrase_matches"] == "0" and row["title_all_words_matches"] == "0"
                  and row["topic"] in MISSING_TOPIC_QUESTIONS]
        count = min(PER_AIRLINE_COUNTS[GROUP_MISSING_TOPIC], len(topics))
        for topic in rng.sample(topics, count):
            question = MISSING_TOPIC_QUESTIONS[topic].format(airline=AIRLINE_NAMES[airline])
            questions.append(EvalQuestion("", GROUP_MISSING_TOPIC, f"08_topic_coverage: {topic}", question, [airline]))
    return questions


def _latest_topic_coverage() -> Path:
    files = sorted(eval_paths.KB_STATS_DIR.glob("*/08_topic_coverage.csv"))
    if not files:
        raise SystemExit(f"Không thấy 08_topic_coverage.csv trong {eval_paths.KB_STATS_DIR}")
    return files[-1]


def real_questions() -> list[EvalQuestion]:
    """Câu khách thật hỏi chính sách (chat_turn_logs, CHỈ ĐỌC). Không nêu hãng → VN + VJ."""
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        rows = connection.execute(REAL_SQL, {"tag": f"%{REAL_POLICY_TAG}%"}).all()
        connection.rollback()
    seen, questions = set(), []
    for message, is_policy in rows:
        question = LEADING_NUMBER.sub("", message).strip()
        if not (is_policy or REAL_POLICY_HINT.search(question)) or REAL_EXCLUDE.search(question):
            continue
        if question.lower() in seen:
            continue
        seen.add(question.lower())
        named = named_airlines(question.lower())
        airlines = [code for code in BOTH_AIRLINES if code in named] or BOTH_AIRLINES
        questions.append(EvalQuestion("", GROUP_REAL, "chat_turn_logs", question, airlines))
    return questions


def with_airline(question: str, airline: str) -> str:
    if airline in named_airlines(question.lower()):
        return question
    first_word = question.split(" ", 1)[0]
    keep_case = first_word.isupper() or question.isupper()     # viết tắt ("ESTA") / câu viết hoa toàn bộ
    body = question if keep_case else question[0].lower() + question[1:]
    return f"Với {AIRLINE_NAMES[airline]}, {body}"


def strip_accents(question: str) -> str:
    decomposed = unicodedata.normalize("NFD", question.replace("đ", "d").replace("Đ", "D"))
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def abbreviate(question: str) -> str | None:
    result, replaced = question.lower().rstrip("?").rstrip(), 0
    for phrase, short in ABBREVIATIONS:
        result, count = re.subn(rf"(?<!\w){re.escape(phrase)}(?!\w)", short, result)
        replaced += count
    return result if replaced >= MIN_ABBREVIATIONS else None


def add_typos(question: str, rng: random.Random) -> str:
    """Gõ sai TYPO_WORDS từ: đổi / bỏ dấu thanh, rơi 1 chữ, đảo 2 chữ liền nhau. Không đụng tên hãng."""
    words = question.split(" ")
    candidates = [i for i, word in enumerate(words) if len(word) >= 3 and word.isalpha()
                  and not PROTECTED_WORDS.search(word)]
    for index in rng.sample(candidates, min(TYPO_WORDS, len(candidates))):
        words[index] = _typo_word(words[index], rng)
    return " ".join(words)


def _typo_word(word: str, rng: random.Random) -> str:
    toned = [i for i, char in enumerate(word) if _tone_of(char)]
    if toned and rng.random() < 0.5:
        position = toned[0]
        other_tones = [mark for mark in TONE_MARKS if mark != _tone_of(word[position])] + [""]
        return word[:position] + _with_tone(word[position], rng.choice(other_tones)) + word[position + 1:]
    if len(word) < 4 or rng.random() < 0.5:          # rơi 1 chữ (không phải chữ đầu)
        position = rng.randrange(1, len(word) - 1)
        return word[:position] + word[position + 1:]
    position = rng.randrange(2, len(word))            # đảo 2 chữ liền nhau, giữ nguyên chữ đầu
    return word[:position - 1] + word[position] + word[position - 1] + word[position + 1:]


def _tone_of(char: str) -> str:
    return next((mark for mark in unicodedata.normalize("NFD", char) if mark in TONE_MARKS), "")


def _with_tone(char: str, tone: str) -> str:
    """Bỏ dấu thanh cũ rồi ghép dấu mới vào chữ (giữ mũ / móc: "ậ" → "ấ"); ghép NFC từ chữ đã dựng sẵn để dấu thanh
    đứng sau dấu mũ (thay thẳng trong dạng NFD ra "á̂")."""
    toneless = unicodedata.normalize("NFC", "".join(mark for mark in unicodedata.normalize("NFD", char)
                                                    if mark not in TONE_MARKS))
    return unicodedata.normalize("NFC", toneless + tone)


def assign_splits(questions: list[EvalQuestion], rng: random.Random) -> None:
    """dev DEV_SIZE câu, còn lại test — phân tầng theo nhóm (số dev mỗi nhóm tỉ lệ với cỡ nhóm, phần dư chia theo
    phần lẻ lớn nhất)."""
    groups: dict[str, list[EvalQuestion]] = {}
    for question in questions:
        groups.setdefault(question.group, []).append(question)
    dev_size = min(DEV_SIZE, len(questions))
    exact = {group: len(items) * dev_size / len(questions) for group, items in groups.items()}
    quota = {group: int(value) for group, value in exact.items()}
    by_remainder = sorted(groups, key=lambda group: exact[group] - quota[group], reverse=True)
    for group in by_remainder[:dev_size - sum(quota.values())]:
        quota[group] += 1
    for group, items in groups.items():
        shuffled = items[:]
        rng.shuffle(shuffled)
        for position, question in enumerate(shuffled):
            question.split = "dev" if position < quota[group] else "test"


def _count_groups(questions) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for question in questions:
        counts[question.group] = counts.get(question.group, 0) + 1
    return list(counts.items())


# ── 2. pool ứng viên ──────────────────────────────────────────────────────────────────────────────────────────

async def build_pools(questions: list[EvalQuestion]) -> dict[str, list[PoolChunk]]:
    """Tuần tự (model embed nạp 1 lần; Qdrant cục bộ nhanh) — mỗi câu: dense + sparse + hybrid từng hãng.
    Biến thể (không dấu / viết tắt / sai chính tả): gộp thêm pool của câu gốc — chỉ tìm bằng câu đã làm hỏng thì
    truy xuất trượt bị LLM gán thành "kho không có đáp án" (lần gán nhãn đầu 23/11/2026: rag-053, 057, 072…)."""
    pools = {}
    for number, question in enumerate(questions, 1):
        pool = await candidate_pool(question.question, question.airlines)
        if question.base_question:
            pool = merge_pools(pool, await candidate_pool(question.base_question, question.airlines))
        pools[question.id] = pool
        if number % 20 == 0 or number == len(questions):
            print(f"  pool {number}/{len(questions)}")
    return pools


async def candidate_pool(query: str, airlines: list[str]) -> list[PoolChunk]:
    vector = await kb_search.aembed_query(query)
    indices, values = kb_search.query_sparse(query)
    hybrid_prefetch = max(retrieval.MIN_PREFETCH, retrieval.current_settings().candidates)   # như app
    client = kb_search.get_async_client()
    chunks: dict[str, PoolChunk] = {}
    for airline in airlines:
        query_filter = kb_search.build_filter(POLICY_CATEGORIES, [airline], None)
        dense = (await client.query_points(COLLECTION_NAME, query=vector, using=DENSE, query_filter=query_filter,
                                           limit=POOL_TOP, with_payload=True)).points
        sparse = []
        if indices:                                  # câu không ra từ khoá BM25 nào → bỏ nhánh sparse
            sparse_vector = kb_search.models.SparseVector(indices=indices, values=values)
            sparse = (await client.query_points(COLLECTION_NAME, query=sparse_vector, using=SPARSE,
                                                query_filter=query_filter, limit=POOL_TOP, with_payload=True)).points
        hybrid = await kb_search.hybrid_search(query, POLICY_CATEGORIES, [airline], None, limit=POOL_TOP,
                                               candidates=hybrid_prefetch, query_vector=vector)
        for method, points in (("dense", dense), ("sparse", sparse), ("hybrid", hybrid)):
            for rank, point in enumerate(points, 1):
                chunk = chunks.get(str(point.id)) or _pool_chunk(point)
                chunk.ranks[method] = rank
                chunks[chunk.chunk_id] = chunk
    return sorted(chunks.values(), key=lambda chunk: (chunk.best_rank(), chunk.ranks.get("hybrid", POOL_TOP + 1)))


def merge_pools(variant_pool: list[PoolChunk], base_pool: list[PoolChunk]) -> list[PoolChunk]:
    """Hạng tìm bằng câu gốc ghi khoá "<cách>_gốc" — hạng của chính câu biến thể giữ nguyên để đọc lại."""
    chunks = {chunk.chunk_id: chunk for chunk in variant_pool}
    for base_chunk in base_pool:
        chunk = chunks.setdefault(base_chunk.chunk_id, replace(base_chunk, ranks={}))
        chunk.ranks.update({f"{method}_gốc": rank for method, rank in base_chunk.ranks.items()})
    return sorted(chunks.values(), key=lambda chunk: (chunk.best_rank(), chunk.ranks.get("hybrid", POOL_TOP + 1)))


def _pool_chunk(point) -> PoolChunk:
    payload = point.payload or {}
    return PoolChunk(chunk_id=str(point.id), airline=payload.get("airline") or "", category=payload.get("category") or "",
                     url=payload.get("source_url") or "", url_id=payload.get("url_id"), title=payload.get("title") or "",
                     section=payload.get("section") or "", text=payload.get("text") or "",
                     parent_text=payload.get("parent_text") or "")


# ── 3. gán nhãn bằng LLM ──────────────────────────────────────────────────────────────────────────────────────

async def label_all(questions: list[EvalQuestion], pools: dict[str, list[PoolChunk]], previous: dict,
                    use_llm: bool) -> list[DraftRecord]:
    model = openai_chat(LABEL_MODEL, timeout=LABEL_TIMEOUT_S,
                        max_retries=2).with_structured_output(QuestionLabel, include_raw=True) if use_llm else None
    semaphore = asyncio.Semaphore(LABEL_CONCURRENCY)
    done = 0

    async def one(question: EvalQuestion) -> DraftRecord:
        nonlocal done
        record = DraftRecord(question.id, question.split, question.group, question.source, question.question,
                             question.airlines, pool_size=len(pools[question.id]))
        # pool đổi (vd biến thể gộp thêm pool câu gốc) → cỡ pool đổi → gán nhãn lại
        cached = previous.get((question.question, tuple(question.airlines), len(pools[question.id])))
        if cached:
            _copy_label(cached, record)
        elif model is not None:
            async with semaphore:
                await label_question(model, record, pools[question.id])
            done += 1
            if done % 10 == 0:
                print(f"  gán nhãn {done} câu")
        return record

    return list(await asyncio.gather(*(one(question) for question in questions)))


async def label_question(model, record: DraftRecord, pool: list[PoolChunk]) -> None:
    prompt = LABEL_PROMPT.format(question=record.question, codes=", ".join(record.airlines),
                                 airlines=", ".join(f"{code} ({AIRLINE_NAMES[code]})" for code in record.airlines),
                                 chunks="\n\n".join(_chunk_block(n, chunk) for n, chunk in enumerate(pool, 1)),
                                 max_relevant=MAX_RELEVANT)
    try:
        reply = await model.ainvoke(prompt)
    except Exception as error:  # noqa: BLE001 — 1 câu lỗi không làm hỏng cả bộ; câu đó để trống nhãn
        record.llm_note = f"(lỗi gán nhãn: {type(error).__name__}: {error})"[:300]
        return
    label: QuestionLabel | None = reply.get("parsed")
    usage = getattr(reply.get("raw"), "usage_metadata", None) or {}
    record.label_tokens = int(usage.get("total_tokens", 0))
    record.label_model = LABEL_MODEL
    if label is None:
        record.llm_note = f"(LLM trả sai cấu trúc: {reply.get('parsing_error')})"[:300]
        return
    apply_label(record, label, pool)


def _chunk_block(number: int, chunk: PoolChunk) -> str:
    where = " > ".join(part for part in (chunk.title, chunk.section) if part)
    body = chunk.text if len(chunk.text) <= CHUNK_PROMPT_CHARS else chunk.text[:CHUNK_PROMPT_CHARS] + "…"
    return f"[{number}] {chunk.airline} | {chunk.category} | {where}\n{body}"


def apply_label(record: DraftRecord, label: QuestionLabel, pool: list[PoolChunk]) -> None:
    """Kiểm nhãn LLM: hãng ngoài câu hỏi bị bỏ, số đoạn ngoài pool bị bỏ, từ khoá không có trong đoạn chứng cứ bị bỏ
    (ghi chú "từ khoá không khớp"); đoạn chứng cứ của ý bắt buộc gộp vào danh sách liên quan."""
    answerable = [code for code in label.answerable_airlines if code in record.airlines]
    notes = [label.note.strip()] if label.note.strip() else []
    must_include, evidence_numbers = [], []
    for item in label.must_include:
        if item.airline not in answerable or NOT_AN_ANSWER.search(item.point):
            continue
        if len(must_include) >= MAX_MUST_INCLUDE:
            break
        evidence = [n for n in item.evidence if 1 <= n <= len(pool)]
        evidence_texts = [normalize_text(pool[n - 1].text + "\n" + pool[n - 1].parent_text) for n in evidence]
        keywords = [kw for kw in item.keywords if any(normalize_text(kw) in body for body in evidence_texts)]
        keywords = keywords[:MAX_KEYWORDS]
        if len(keywords) < min(len(item.keywords), MAX_KEYWORDS):
            notes.append(f"từ khoá không khớp: {', '.join(set(item.keywords) - set(keywords))}")
        must_include.append({"airline": item.airline, "point": item.point.strip(), "keywords": keywords,
                             "evidence_chunk_ids": [pool[n - 1].chunk_id for n in evidence]})
        evidence_numbers += evidence
    answered = {item["airline"] for item in must_include}
    if set(answerable) - answered:                    # hãng chỉ còn ý "không có thông tin" → coi là không có đáp án
        notes.append(f"bỏ hãng không còn ý hợp lệ: {', '.join(sorted(set(answerable) - answered))}")
        answerable = [code for code in answerable if code in answered]
    if not answerable:
        must_include, evidence_numbers = [], []
    relevant_numbers = [n for n in label.relevant if 1 <= n <= len(pool)][:MAX_RELEVANT] if answerable else []
    relevant_numbers += [n for n in evidence_numbers if n not in relevant_numbers]
    record.answerable_airlines = answerable
    record.must_include = must_include
    record.relevant = [_relevant_entry(pool[n - 1]) for n in dict.fromkeys(relevant_numbers)
                       if pool[n - 1].airline in answerable]    # chunk của hãng không có đáp án không tính liên quan
    record.llm_note = "; ".join(notes)
    if record.group == GROUP_NO_ANSWER and record.answerable_airlines:
        keep_designed_no_answer(record)


def keep_designed_no_answer(record: DraftRecord) -> None:
    """Câu nhóm "không có đáp án" do người viết: LLM hay lấy đoạn cùng chủ đề rộng làm đáp án (hỏi cho thuê
    pin sạc → trả quy định sạc dự phòng) → giữ nhãn thiết kế [], ý kiến LLM đưa vào ghi chú cho người duyệt quyết."""
    first_point = record.must_include[0]["point"] if record.must_include else ""
    record.llm_note = (f"THIẾT KẾ: không có đáp án — LLM lại cho là có ({', '.join(record.answerable_airlines)}): "
                       f"{first_point} | {record.llm_note}")
    record.answerable_airlines, record.must_include, record.relevant = [], [], []


def _relevant_entry(chunk: PoolChunk) -> dict:
    return {"airline": chunk.airline, "chunk_id": chunk.chunk_id, "url": chunk.url, "url_id": chunk.url_id,
            "title": chunk.title, "section": chunk.section, "category": chunk.category, "ranks": chunk.ranks}


def _copy_label(cached: dict, record: DraftRecord) -> None:
    for key in ("answerable_airlines", "must_include", "relevant", "llm_note", "label_model", "label_tokens"):
        setattr(record, key, cached.get(key))


def _previous_labels(path: Path) -> dict:
    """Nhãn đã có trong bản nháp cũ (khoá: câu hỏi + hãng + cỡ pool) — chạy lại không tốn gọi OpenAI cho câu không đổi."""
    if not path.exists():
        return {}
    labels = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record.get("answerable_airlines") is not None and not record.get("llm_note", "").startswith("(lỗi"):
            labels[(record["question"], tuple(record["airlines"]), record["pool_size"])] = record
    return labels


def normalize_text(value: str) -> str:
    """So từ khoá với nội dung chunk (dùng chung với rag_eval): chữ thường, NFC, gộp khoảng trắng, "7 kg" ≡ "7kg"."""
    value = unicodedata.normalize("NFC", value or "").lower()
    value = re.sub(r"\s+", " ", value)
    return re.sub(r"(\d)\s+(?=[^\W\d_])", r"\1", value).strip()



# ── 4. ghi bản nháp + CSV duyệt ───────────────────────────────────────────────────────────────────────────────

REVIEW_COLUMNS = ["id", "nhóm", "câu", "hãng", "must_include", "url+mục đề xuất", "duyệt", "ghi chú",
                  "tập", "có đáp án (LLM)", "ghi chú LLM", "nguồn"]
FIELD_SEPARATOR = " | "
RELEVANT_SPLIT = re.compile(r"\s+\|\s+")
UNLABELED_MARK = "chưa gán"
REJECT_MARKS = {"bỏ", "bo", "loại", "loai", "x", "no", "không", "khong"}
NO_ANSWER_MARK = "không"


def write_draft(records: list[DraftRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(asdict(record), ensure_ascii=False) + "\n" for record in records),
                    encoding="utf-8")


def write_review_csv(records: list[DraftRecord], path: Path) -> None:
    """Mỗi ý bắt buộc 1 dòng "<hãng> | <ý> | <từ khoá; từ khoá>", mỗi chunk 1 dòng "<hãng> | <url> | <mục> | (<tiêu
    đề>)" — sửa thẳng trong ô, --apply-review đọc lại đúng định dạng này. utf-8-sig để Excel mở đúng tiếng Việt."""
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(REVIEW_COLUMNS)
        for record in records:
            answerable = UNLABELED_MARK if record.answerable_airlines is None else \
                (", ".join(record.answerable_airlines) or NO_ANSWER_MARK)
            writer.writerow([record.id, record.group, record.question, ", ".join(record.airlines),
                             "\n".join(_must_include_line(item) for item in record.must_include),
                             "\n".join(_relevant_line(item) for item in record.relevant),
                             "", "", record.split, answerable, record.llm_note, record.source])


def _must_include_line(item: dict) -> str:
    return FIELD_SEPARATOR.join([item["airline"], item["point"], "; ".join(item["keywords"])])


def _relevant_line(item: dict) -> str:
    return FIELD_SEPARATOR.join([item["airline"], item["url"], item.get("section") or "-", f"({item.get('title', '')})"])


def _print_summary(records: list[DraftRecord]) -> None:
    print("\nSố câu theo nhóm (dev / test, hãng truyền vào retrieve):")
    for group, _count in _count_groups(records):
        items = [record for record in records if record.group == group]
        dev = sum(1 for record in items if record.split == "dev")
        airlines = {}
        for record in items:
            key = "+".join(record.airlines)
            airlines[key] = airlines.get(key, 0) + 1
        print(f"  {group:<16} {len(items):>3}  (dev {dev}, test {len(items) - dev})  "
              + ", ".join(f"{key}: {count}" for key, count in airlines.items()))
    labeled = [record for record in records if record.answerable_airlines is not None]
    if labeled:
        no_answer = sum(1 for record in labeled if not record.answerable_airlines)
        partial = sum(1 for record in labeled if 0 < len(record.answerable_airlines) < len(record.airlines))
        tokens = sum(record.label_tokens or 0 for record in labeled)
        print(f"Đã gán nhãn {len(labeled)} câu: LLM cho là không trả lời được {no_answer}, chỉ 1 trong 2 hãng {partial};"
              f" {sum(len(r.must_include) for r in labeled)} ý bắt buộc; ~{tokens:,} token.")
    errors = [record.id for record in records if record.llm_note.startswith("(")]
    if errors:
        print(f"Lỗi gán nhãn ({len(errors)}): {', '.join(errors)} — chạy lại lệnh sẽ chỉ gán các câu này.")


# ── 5. CSV đã duyệt → rag_eval.jsonl ──────────────────────────────────────────────────────────────────────────

def apply_review(draft_path: Path, review_path: Path, out_path: Path) -> int:
    """Cột "duyệt" = bỏ / x / loại → bỏ câu; còn lại giữ, lấy nội dung các ô ĐÃ SỬA (câu, hãng, must_include,
    url+mục, có đáp án). Ý giữ nguyên câu chữ → giữ chunk chứng cứ cũ; chunk giữ nguyên url + mục → giữ chunk_id."""
    drafts = {record["id"]: record for record in map(json.loads, draft_path.read_text(encoding="utf-8").splitlines())}
    kept, dropped, unmarked = [], [], 0
    for row in _read_csv(review_path):
        mark = row["duyệt"].strip().lower()
        if mark in REJECT_MARKS:
            dropped.append(row["id"])
            continue
        unmarked += not mark
        kept.append(_reviewed_record(drafts[row["id"]], row))
    out_path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in kept), encoding="utf-8")
    print(f"Giữ {len(kept)} câu (dev {sum(r['split'] == 'dev' for r in kept)}, test "
          f"{sum(r['split'] == 'test' for r in kept)}), bỏ {len(dropped)}: {', '.join(dropped) or '-'}")
    if unmarked:
        print(f"Lưu ý: {unmarked} câu chưa ghi gì ở cột 'duyệt' — vẫn được giữ như bản LLM đề xuất.")
    print(f"Đã ghi {out_path}")
    return 0


def _reviewed_record(draft: dict, row: dict) -> dict:
    record = dict(draft)
    record["question"] = row["câu"].strip()
    record["airlines"] = _codes(row["hãng"]) or draft["airlines"]
    answerable = row["có đáp án (LLM)"].strip().lower()
    if answerable != UNLABELED_MARK:
        record["answerable_airlines"] = _codes(answerable)      # "không" / trống → [] (không hãng nào có đáp án)
    old_points = {item["point"]: item for item in draft.get("must_include") or []}
    record["must_include"] = [_parsed_must_include(line, old_points) for line in _lines(row["must_include"])]
    # nhiều chunk cùng URL + mục (mục dài bị cắt) → mỗi khoá giữ danh sách, đọc lần lượt theo thứ tự dòng
    old_chunks: dict[tuple[str, str], list[dict]] = {}
    for item in draft.get("relevant") or []:
        old_chunks.setdefault((item["url"], item.get("section") or "-"), []).append(item)
    record["relevant"] = [_parsed_relevant(line, old_chunks) for line in _lines(row["url+mục đề xuất"])]
    record["review_note"] = row["ghi chú"].strip()
    return record


def _parsed_must_include(line: str, old_points: dict) -> dict:
    parts = re.split(r"\s*\|\s*", line.strip(), maxsplit=2)
    airline, point, keywords = (parts + ["", ""])[:3]
    old = old_points.get(point, {})
    return {"airline": airline.upper(), "point": point,
            "keywords": [kw.strip() for kw in keywords.split(";") if kw.strip()],
            "evidence_chunk_ids": old.get("evidence_chunk_ids", [])}


def _parsed_relevant(line: str, old_chunks: dict) -> dict:
    parts = RELEVANT_SPLIT.split(line.strip(), maxsplit=3)     # tiêu đề VJ có " | " → luôn là phần cuối
    airline, url, section = (parts + ["", ""])[:3]
    same_place = old_chunks.get((url, section))
    if same_place:
        return same_place.pop(0)
    return {"airline": airline.upper(), "chunk_id": None, "url": url, "url_id": None, "title": "",
            "section": "" if section == "-" else section, "category": "", "ranks": {}}


def _lines(cell: str) -> list[str]:
    return [line.strip() for line in (cell or "").splitlines() if line.strip()]


def _codes(value: str) -> list[str]:
    return [code for code in re.split(r"[,+\s]+", value.upper()) if code in AIRLINE_NAMES]


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


if __name__ == "__main__":
    sys.exit(main())
