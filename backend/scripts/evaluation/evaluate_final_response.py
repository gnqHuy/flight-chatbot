"""
scripts/evaluation/evaluate_final_response.py — đánh giá bước trả lời (final_response_spec.md mục 6) theo từng tổ hợp
phiên bản prompt × model: final-v0 (luôn gọi LLM) / final-v1 (prompt 1 khối, dòng NGUỒN) / final-v2 (prompt lắp ghép,
link nguồn trong nội dung) trên data/final_eval.jsonl (build_final_response_cases.py dựng).

    python -m scripts.evaluation.evaluate_final_response                       # DEFAULT_RUNS
    python -m scripts.evaluation.evaluate_final_response --runs final-v2:gpt-5.6-luna final-v2:gpt-6-luna
    python -m scripts.evaluation.evaluate_final_response --versions final-v2 --model gpt-5.6-luna --ids health-clearance
    python -m scripts.evaluation.evaluate_final_response --judge-all          # giám khảo chấm cả câu code viết (cách cũ)

GỌI OPENAI THẬT (model câu trả lời theo từng lần chạy — mặc định FINAL_MODEL; judge = JUDGE_MODEL).
Không đọc / ghi DB, Redis, Qdrant (ca đã chứa sẵn node_results / state). Ghi: data/eval/out/final_eval_<phiên
bản>_<giờ>.jsonl (từng ca) + data/eval/out/final_eval_report_<giờ>.md (bảng theo nhóm).

Chấm bằng luật (None = không áp dụng cho ca đó):
  mode_ok            TEMPLATE / LLM đúng bảng spec mục 1 (v0 luôn LLM)
  length_ok          theo module (compose.select_modules — như v2 chọn, áp cho mọi phiên bản): TEMPLATE / khuyến mãi /
                     ngoài phạm vi / chào hỏi ≤ 3 câu; chính sách ≤ 400 từ (trần mềm 350) — sinh riêng từng hãng:
                     ≤ 290 từ × số lần gọi (trần mềm 250 / hãng); so sánh chuyến: phần LLM ("### Nên chọn") ≤ 95 từ
                     (ưu / nhược điểm do code đặt dưới bảng); nhiều yêu cầu → không chấm
  no_false_not_found kết quả tìm vé còn hiệu lực → không nói "không tìm thấy / chưa có chuyến"
  airlines_covered   chính sách ≥ 2 hãng, câu hỏi không nêu hãng, không so sánh → mỗi hãng 1 tiêu đề "### <tên hãng>";
                     câu hỏi so sánh → nhắc đủ tên các hãng có dữ liệu
  prewritten_kept    v1 có câu soạn sẵn (+ bảng so sánh) → đứng nguyên văn ở đầu và chỉ 1 lần (code đặt; kiểm việc
                     bỏ đoạn LLM lỡ chép lại)
  table_ok           so sánh chuyến → bảng code dựng có nguyên văn; chính sách: câu hỏi so sánh → có bảng, còn lại
                     → KHÔNG có bảng
  table_no_repeat    phần LLM viết (sau bảng) không chép lại giá / giờ đã có trong bảng so sánh — trừ khi đó là tiêu
                     chí khách hỏi (expect.analysis_criteria: PRICE → được nhắc giá, TIME → được nhắc giờ)
  table_headers_unique / blank_line_after_table   tiêu đề cột bảng không trùng; luôn có dòng trống sau bảng
  numbers_grounded   mọi số trong câu trả lời (chuẩn hoá: bỏ dấu chấm nghìn / đơn vị, giờ h:mm, ngày d/m) có trong
                     trạng thái + dữ liệu + câu soạn sẵn + câu hỏi của khách; báo các số không có căn cứ
  no_leak            không lộ thẻ hệ thống [..], URL trần, mã đoạn [VN-1], ghi chú "[VJ không có dữ liệu]" (link nguồn
                     "[Hãng](url)" của v2 không tính)
  sources_ok         (v0 / v1) chính sách → có dòng NGUỒN, mọi mã dẫn có trong context
  inline_links_ok    (v2) chính sách → có ít nhất 1 link nguồn, MỌI link thuộc policy_sources, không còn mã đoạn
  must_include_ok    ca có expect.must_include (vd "xác nhận sức khỏe": 07 ngày, 14 ngày, 18 tuổi, phòng vé) → có đủ;
                     so khớp sau chuẩn hoá (bỏ **, "07" ≡ "7", "10 kg" ≡ "10kg"), "a|b" = 1 trong các cách viết.
                     Kèm coverage = tỉ lệ ý có mặt (trung bình các ca, báo ở dòng "coverage")
Chấm bằng LLM judge (PHỤ — giám khảo có thể báo nhầm, cần xem tay): faithful, model = JUDGE_MODEL (.env).
  Mặc định CHỈ chấm phần LLM viết (29/11/2026): bỏ câu soạn sẵn / bảng code đặt đầu (prewritten), lời mời điền form
  cuối, câu dẫn + câu "chưa có thông tin" của sinh theo hãng; ca TEMPLATE (không có phần LLM) → không chấm. Câu code
  viết không phải việc của model, chấm vào chỉ thêm báo nhầm. --judge-all: chấm cả câu trả lời như trước.
Ca partial_state (ca thật thiếu last_search — chat_turn_logs không lưu) → báo ở bảng riêng, không tính vào "Tổng".
Báo thêm token prompt / output trung bình mỗi ca LLM (usage_metadata) theo từng tổ hợp; thời gian TB / trung vị / p90.
Ca > SLOW_CASE_MS đánh dấu "timeout/retry", đếm riêng, kèm log của client OpenAI (timeout, "Retrying request … (retry
1 of 2)") — llm_setup: timeout 30 s, max_retries 2 → 1 lần timeout ≈ 32 s, 2 lần ≈ 64 s (lần chạy 22/11/2026).
--repeat N: chạy mỗi tổ hợp N lần (nhãn "#1", "#2") để thấy độ dao động giữa các lần.
"""
import argparse
import asyncio
import json
import logging
import math
import os
import re
import statistics
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from langchain_openai import ChatOpenAI

from app.ai_orchestrator.graph import response_templates, turn_facts
from app.ai_orchestrator.graph.nodes import final_response_node
from app.ai_orchestrator.graph.prompts.final import compose
from app.ai_orchestrator.graph.prompts.final_prompt import (FINAL_PROMPT_V0_VERSION, FINAL_PROMPT_V1_VERSION,
                                                            FINAL_PROMPT_VERSION)
from app.ai_orchestrator.rag.sources import STRAY_AIRLINE_NOTE, normalize_source_url, sources_for_reply
from app.core import llm_setup
from app.core.config import FINAL_MODEL, JUDGE_MODEL
from app.utils.comparison_table import FACTS_HEADER, table_blocks
from scripts.evaluation import paths as eval_paths

DATA_PATH = eval_paths.FINAL_EVAL
OUT_DIR = eval_paths.OUT_DIR
VERSIONS = (FINAL_PROMPT_V0_VERSION, FINAL_PROMPT_V1_VERSION, FINAL_PROMPT_VERSION)
# mặc định so model đang dùng (FINAL_MODEL = gpt-5.6-luna) với model rẻ hơn gpt-6-luna
DEFAULT_RUNS = ("final-v2:gpt-5.6-luna", "final-v2:gpt-6-luna")
POLICY_MAX_WORDS = 400              # module POLICY: trần mềm ~350 từ (+15% dung sai) — hoàn nguyên 23/11/2026 (đợt 575)
PER_AIRLINE_MAX_WORDS = 290         # sinh riêng từng hãng: AIRLINE_PART trần mềm ~250 từ / hãng (+15%)
ANALYSIS_MAX_WORDS = 95             # module FLIGHT_ANALYSIS: "### Nên chọn" ≤ 80 từ (+~15%) — trước 120 / 210
SHORT_MODULES = {"PROMO", "OUT_OF_SCOPE", "GREETING"}
MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
JUDGE_CONCURRENCY = 5
JUDGE_REASONING_EFFORT = "none"       # giám khảo faithful chỉ đọc + so — không cần suy luận; "none" giữ được temperature 0
# lỗi mạng / API tạm thời (lần chạy 22/11/2026 dừng giữa chừng vì OpenAIConnectionError) → thử lại, vẫn lỗi thì ghi
# ca đó mode="error" (không tính điểm) và chạy tiếp, không làm sập cả lần chạy
CASE_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 5
ERROR_MODE = "error"
# ca chậm hơn mức này gần như chắc do timeout / thử lại của client OpenAI (bình thường 1–10 s) → đếm riêng
SLOW_CASE_MS = 20_000
P90 = 0.9
OPENAI_LOGGER = "openai._base_client"
OPENAI_EVENT_PREFIXES = ("Retrying request", "Encountered", "Raising")
# chuẩn hoá khi so must_include: bỏ in đậm / nghiêng, "10 kg" → "10kg", "07" → "7" (không đụng "12:00", "1.000")
EMPHASIS = re.compile(r"[*_]+")
KG_SPACE = re.compile(r"(\d)\s*kg\b")
LEADING_ZEROS = re.compile(r"(?<![\d:.,])0+(?=\d)")
SPACES = re.compile(r"\s+")
MAX_SHORT_SENTENCES = 3
POLICY_GROUPS = {"policy_1_airline", "policy_2_airlines", "policy_missing_airline"}
RULES = ("mode_ok", "length_ok", "no_false_not_found", "airlines_covered", "prewritten_kept", "table_ok",
         "table_no_repeat", "table_headers_unique", "blank_line_after_table", "no_leak", "sources_ok",
         "inline_links_ok", "must_include_ok", "numbers_grounded", "faithful")
TABLE_PRICE = re.compile(r"\d{1,3}(?:\.\d{3})+đ")
TABLE_TIME = re.compile(r"\b\d{2}:\d{2}\b")
AIRLINE_HEADINGS = {"VN": re.compile(r"^#{2,4}\s*\**Vietnam Airlines", re.MULTILINE),
                    "VJ": re.compile(r"^#{2,4}\s*\**Vietjet", re.MULTILINE)}
# số trong câu (numbers_grounded): giờ, ngày, số (dấu chấm nghìn / phẩy thập phân)
TIME_TOKEN = re.compile(r"\b(\d{1,2}):(\d{2})\b")
DATE_TOKEN = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b")
NUMBER_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")
# nhóm nghìn bằng dấu chấm (19.000) HOẶC dấu phẩy (19,000 — dữ liệu hãng / context viết kiểu Anh): trước 29/11/2026 chỉ
# nhận dấu chấm → "19,000" thành 19.000 (thập phân) ≠ "19.000" của câu trả lời → báo nhầm "không có căn cứ" (lần chạy
# 1405, ca real-06 / real-08). Phẩy + 1–2 chữ số ("2,5 kg") vẫn là thập phân
THOUSANDS = re.compile(r"^\d{1,3}(?:(?:\.\d{3})+|(?:,\d{3})+)$")
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
# viết tắt có dấu chấm không kết thúc câu ("TP. Hồ Chí Minh")
ABBREVIATIONS = ("TP. ", "Tp. ")
FALSE_NOT_FOUND = re.compile(r"không tìm thấy|chưa có chuyến|không có chuyến", re.IGNORECASE)
SYSTEM_TAG = re.compile(r"\[[A-ZÀ-ỸĐ][A-ZÀ-ỸĐ /…\.]{3,}\]")         # [KIẾN THỨC NGHIỆP VỤ …], [GIAO DIỆN …]
REF_CODE = re.compile(r"\b(?:VN|VJ)-\d+\b")
URL = re.compile(r"https?://")
AIRLINE_MENTIONS = {"VN": re.compile(r"Vietnam Airlines|\bVN\b|Vietnam", re.IGNORECASE),
                    "VJ": re.compile(r"Vietjet|\bVJ\b", re.IGNORECASE)}
MARKDOWN_NOISE = re.compile(r"[*_\s]+")
# câu code viết khi sinh theo hãng (graph/policy_by_airline.intro_sentence / missing_sentence) — bỏ khỏi phần giám khảo
# chấm; không gọi thẳng 2 hàm vì cần chủ đề (topic) mà ca eval không lưu
PER_AIRLINE_INTRO = re.compile(r"^(?:Dạ, )?[Qq]uy định .*của từng hãng như sau:$")
PER_AIRLINE_MISSING = re.compile(r"^Hiện mình chưa có thông tin về .+ của [^.]+\.$")
JUDGE_PROMPT = """Bạn chấm câu trả lời của chatbot vé máy bay. Chỉ dựa vào DỮ LIỆU HỆ THỐNG dưới đây.

<trang_thai>
{state}
</trang_thai>

<du_lieu>
{data}
</du_lieu>

<cau_tra_loi>
{answer}
</cau_tra_loi>

Liệt kê MỌI khẳng định trong câu trả lời KHÔNG có căn cứ trong <trang_thai> hoặc <du_lieu>: con số (giá, kg, giờ,
ngày, số chuyến), số hiệu chuyến, quy định, điều kiện, tên chương trình. KHÔNG tính: câu chào / xã giao, lời mời xem
màn hình / chọn trên giao diện, gợi ý chung (vd "bạn thử ngày khác"), câu nói hệ thống chưa có thông tin, cách diễn
đạt lại tương đương. Coi là CÓ căn cứ: "đ" = "VND"; dấu "~" trước giá = giá trung bình mỗi người; số chuyến / chuyến rẻ
nhất / bộ lọc lấy từ <trang_thai> (dòng flight_search, "Rẻ nhất", "Bộ lọc đang áp dụng"); "danh sách vé đã hết hạn" =
"phiên tìm kiếm hết hạn"; phép tính ĐÚNG từ số liệu có sẵn (vd chênh lệch giá, chênh thời gian bay) — tự kiểm tra phép
tính, sai mới tính là không có căn cứ.
Trả JSON: {{"unsupported": ["<trích câu không có căn cứ>", ...]}} (rỗng nếu không có)."""


@dataclass
class CaseResult:
    id: str
    group: str
    version: str
    model: str
    mode: str
    latency_ms: int
    text: str
    llm_output: str | None
    cited_codes: list[str] | None
    modules: list[str] = field(default_factory=list)
    prompt_tokens: int = 0
    output_tokens: int = 0
    checks: dict = field(default_factory=dict)
    unsupported: list[str] = field(default_factory=list)
    openai_events: list[str] = field(default_factory=list)    # log timeout / retry của client OpenAI trong ca này
    llm_calls: int = 0              # số lần gọi LLM (sinh chính sách riêng từng hãng: số hãng có dữ liệu)
    judged_text: str = ""           # đoạn đưa giám khảo faithful (mặc định: chỉ phần LLM viết — judged_text())

    @property
    def slow(self) -> bool:
        return self.latency_ms > SLOW_CASE_MS


class OpenAIEventLog(logging.Handler):
    """Gom log của client OpenAI ("Encountered a timeout exception", "Retrying request in … (retry 1 of 2)") trong lúc
    chạy 1 ca — các ca chạy tuần tự nên xoá danh sách trước mỗi ca là đủ."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.events: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if message.startswith(OPENAI_EVENT_PREFIXES):
            self.events.append(message)


OPENAI_EVENTS = OpenAIEventLog()


def capture_openai_events() -> None:
    logger = logging.getLogger(OPENAI_LOGGER)
    logger.setLevel(logging.DEBUG)
    logger.addHandler(OPENAI_EVENTS)
    logger.propagate = False                          # chỉ gom, không in log DEBUG của openai ra màn hình


def main() -> None:
    args = _parse_args()
    # eval gọi LLM hàng trăm lần → KHÔNG đẩy trace LangSmith (lần chạy 22/11/2026 làm hết hạn mức "monthly unique
    # traces" của project). Chỉ tắt trong tiến trình này, .env giữ nguyên cho chatbot thật
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    capture_openai_events()
    cases = load_cases(args.data, args.ids)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    # 1 vòng lặp sự kiện cho mọi phiên bản: client OpenAI (llm_setup.llm dùng chung) gắn với vòng lặp đầu tiên —
    # asyncio.run lần 2 → "Event loop is closed"
    results = asyncio.run(run_all(cases, args.runs, stamp, args.repeat, llm_only=not args.judge_all))
    report = report_markdown(cases, results)
    report_path = OUT_DIR / f"final_eval_report_{stamp}.md"
    report_path.write_text(report, encoding="utf-8")
    print(report)
    print(f"Báo cáo: {report_path}")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Đánh giá final_response theo phiên bản × model (GỌI OPENAI THẬT)")
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--runs", nargs="+", help="tổ hợp <phiên bản>:<model>, vd final-v2:gpt-5.6-luna")
    parser.add_argument("--versions", nargs="+", choices=VERSIONS, help="dùng cùng --model (mặc định FINAL_MODEL)")
    parser.add_argument("--model", help="model câu trả lời cho --versions")
    parser.add_argument("--ids", nargs="*", help="chỉ chạy các ca này")
    parser.add_argument("--repeat", type=int, default=1, help="chạy mỗi tổ hợp N lần (so độ dao động)")
    parser.add_argument("--judge-all", action="store_true",
                        help="giám khảo faithful chấm cả câu code viết (soạn sẵn, câu mẫu, lời mời form) — mặc định chỉ "
                             "chấm phần LLM viết")
    args = parser.parse_args()
    if args.versions:
        args.runs = [f"{version}:{args.model or FINAL_MODEL}" for version in args.versions]
    elif not args.runs:
        args.runs = list(DEFAULT_RUNS)
    for run in args.runs:
        version = run.split(":", 1)[0]
        if version not in VERSIONS or ":" not in run:
            parser.error(f"--runs sai: {run} (dạng <{'|'.join(VERSIONS)}>:<model>)")
    return args


def load_cases(path: Path, ids: list[str] | None) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [case for case in cases if not ids or case["id"] in ids]


def case_state(case: dict) -> dict:
    """State đưa vào compose_reply (giống state LangGraph lúc tới final_response)."""
    return {**case["state"], "node_results": case["node_results"], "ui_actions": case["ui_actions"],
            "chat_history": {"messages": case["history"]}, "user_message": case["question"], "language": "vi",
            "_group": case["group"]}                  # chỉ để luật chấm biết nhóm ca (node bỏ qua khoá lạ)


# ── chạy ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def run_all(cases: list[dict], runs: list[str], stamp: str, repeat: int = 1,
                  llm_only: bool = True) -> dict[str, list[CaseResult]]:
    """runs: "<phiên bản>:<model>" → kết quả theo nhãn "<phiên bản>@<model>" (repeat > 1: thêm "#<lần>")."""
    # dựng theo dòng model như chatbot (llm_setup.openai_chat): model suy luận → reasoning_effort "none" + temperature 0
    # (gpt-6-luna / gpt-5.6: temperature 0 thiếu reasoning_effort → 400, đo 29/11/2026)
    judge = llm_setup.openai_chat(JUDGE_MODEL, temperature=0, reasoning_effort=JUDGE_REASONING_EFFORT, timeout=60,
                                  max_retries=2)
    results: dict[str, list[CaseResult]] = {}
    for run in runs:
        version, model = run.split(":", 1)
        client = llm_setup.chat_model(model)
        print(f"── {version}@{model}: {len(cases)} ca × {repeat} lần (client: temperature {client.temperature}, "
              f"timeout {client.request_timeout} s, max_retries {client.max_retries})")
        for attempt in range(1, repeat + 1):
            label = f"{version}@{model}" + (f"#{attempt}" if repeat > 1 else "")
            results[label] = await run_version(cases, version, model, judge, llm_only)
            suffix = f"_{attempt}" if repeat > 1 else ""
            _write_jsonl(OUT_DIR / f"final_eval_{version}_{model}_{stamp}{suffix}.jsonl", results[label])
    return results


async def run_version(cases: list[dict], version: str, model: str, judge: ChatOpenAI,
                      llm_only: bool = True) -> list[CaseResult]:
    results = []
    for case in cases:                                      # tuần tự: latency mỗi ca không bị các ca khác làm chậm
        results.append(await run_case(case, version, model))
        flag = f"  ← timeout/retry: {'; '.join(results[-1].openai_events) or 'không có log retry'}" \
            if results[-1].slow else ""
        print(f"   {case['id']:<16} {results[-1].mode:<8} {results[-1].latency_ms:>6} ms{flag}")
    semaphore = asyncio.Semaphore(JUDGE_CONCURRENCY)

    async def judged(case: dict, result: CaseResult) -> None:
        if result.mode == ERROR_MODE:
            return
        if not llm_only:
            result.judged_text = result.text
        if not result.judged_text:              # ca TEMPLATE: toàn câu code viết → không chấm (faithful = không áp dụng)
            return
        async with semaphore:
            try:
                result.unsupported = await judge_faithful(judge, case, result.judged_text)
            except Exception as error:  # noqa: BLE001 — judge lỗi mạng: bỏ chấm faithful ca này
                print(f"   judge lỗi {case['id']}: {type(error).__name__}")
                return
        result.checks["faithful"] = not result.unsupported
    await asyncio.gather(*(judged(case, result) for case, result in zip(cases, results)))
    return results


async def run_case(case: dict, version: str, model: str) -> CaseResult:
    state = case_state(case)
    OPENAI_EVENTS.events = []
    for attempt in range(1, CASE_ATTEMPTS + 1):
        started = time.perf_counter()
        try:
            reply = await final_response_node.compose_reply(state, version, model)
            break
        except Exception as error:  # noqa: BLE001 — lỗi mạng / API tạm thời
            if attempt == CASE_ATTEMPTS:
                return CaseResult(case["id"], case["group"], version, model, ERROR_MODE, 0,
                                  f"(lỗi sau {CASE_ATTEMPTS} lần: {type(error).__name__}: {error})", None, None)
            await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)
    latency = int((time.perf_counter() - started) * 1000)
    usage = (getattr(reply.message, "usage_metadata", None) or {}) if reply.message else {}
    result = CaseResult(case["id"], case["group"], version, model, reply.mode, latency, reply.text, reply.llm_output,
                        reply.cited_codes, reply.modules, int(usage.get("input_tokens", 0)),
                        int(usage.get("output_tokens", 0)), openai_events=list(OPENAI_EVENTS.events),
                        llm_calls=reply.llm_calls)
    result.checks = rule_checks(case, state, reply, version)
    result.judged_text = judged_text(state, reply)
    return result


def judged_text(state: dict, reply) -> str:
    """Phần LLM viết trong câu khách thấy (đã gắn link nguồn): bỏ câu soạn sẵn / bảng ở đầu, lời mời form ở cuối, câu
    dẫn + câu "chưa có thông tin" của sinh theo hãng. Ca TEMPLATE → "" (không có phần LLM)."""
    if reply.mode != response_templates.MODE_LLM:
        return ""
    text = _llm_part(reply)
    for form in reversed(response_templates.plan_response(state).forms):
        text = text.removesuffix(form).rstrip()
    if reply.per_airline:
        lines = [line for line in text.split("\n") if not _per_airline_template(line)]
        text = "\n".join(lines)
    return text.strip()


def _per_airline_template(line: str) -> bool:
    stripped = line.strip()
    return bool(PER_AIRLINE_INTRO.match(stripped) or PER_AIRLINE_MISSING.match(stripped))


async def judge_faithful(judge: ChatOpenAI, case: dict, answer: str) -> list[str]:
    state = case_state(case)
    data = "\n\n".join(case["node_results"]) or "(không có)"
    prompt = JUDGE_PROMPT.format(state=turn_facts.facts_text(state), data=data, answer=answer)
    message = await judge.bind(response_format={"type": "json_object"}).ainvoke(prompt)
    try:
        return list(json.loads(message.content).get("unsupported") or [])
    except (json.JSONDecodeError, AttributeError):
        return [f"(judge trả JSON lỗi: {message.content[:200]})"]


# ── luật ──────────────────────────────────────────────────────────────────────────────────────────────────────

def rule_checks(case: dict, state: dict, reply, version: str) -> dict:
    expect, group, text = case["expect"], case["group"], reply.text
    is_v2 = version == FINAL_PROMPT_VERSION
    shown = MARKDOWN_LINK.sub(r"\1", text)             # link nguồn v2 → chỉ còn tên hãng khi soát lộ URL / mã
    checks = {
        "mode_ok": reply.mode == expect["mode"],
        "length_ok": _length_ok(state, reply),
        "no_false_not_found": _no_false_not_found(state, text),
        "airlines_covered": _airlines_covered(expect, group, text),
        "prewritten_kept": _prewritten_kept(state, reply, version),
        "table_ok": _table_ok(case, text),
        "no_leak": not (SYSTEM_TAG.search(shown) or REF_CODE.search(shown) or URL.search(shown)
                        or STRAY_AIRLINE_NOTE.search(text)),
        "sources_ok": _sources_ok(state, reply) if group in POLICY_GROUPS and not is_v2 else None,
        "inline_links_ok": _inline_links_ok(state, text) if group in POLICY_GROUPS and is_v2 else None,
    }
    coverage = must_include_coverage(expect, text)
    if coverage is not None:
        checks["must_include_ok"] = not coverage[1]
        checks["_coverage"], checks["_missing"] = coverage
    if expect.get("analyze_table"):
        tables = _markdown_tables(text)
        checks["table_no_repeat"] = _table_no_repeat(case, reply)
        checks["table_headers_unique"] = bool(tables) and all(_headers_unique(table) for table in tables)
        checks["blank_line_after_table"] = _blank_line_after_tables(text)
    ungrounded = ungrounded_numbers(case, state, reply)
    checks["numbers_grounded"] = not ungrounded
    checks["_ungrounded"] = ungrounded
    return checks


def _length_ok(state: dict, reply) -> bool | None:
    """Độ dài theo module của lượt (cùng cách chọn như final-v2, áp cho mọi phiên bản để so sánh công bằng)."""
    if case_group(state) == "multi":                  # nhiều yêu cầu (vd tìm vé + câu ưu đãi) → không chấm độ dài
        return None
    if reply.mode == response_templates.MODE_TEMPLATE:
        return _sentence_count(reply.text) <= MAX_SHORT_SENTENCES
    modules = set(compose.select_modules(response_templates.plan_response(state).llm_parts))
    llm_part = _llm_part(reply)
    if "MULTI" in modules:
        return None
    if "POLICY" in modules and getattr(reply, "per_airline", False):
        return len(llm_part.split()) <= PER_AIRLINE_MAX_WORDS * reply.llm_calls
    if "POLICY" in modules:
        return len(llm_part.split()) <= POLICY_MAX_WORDS
    if "FLIGHT_ANALYSIS" in modules:
        return len(llm_part.split()) <= ANALYSIS_MAX_WORDS
    if modules & SHORT_MODULES:
        return _sentence_count(llm_part) <= MAX_SHORT_SENTENCES
    return None


def case_group(state: dict) -> str:
    return state.get("_group", "")


def _llm_part(reply) -> str:
    """Phần LLM viết (bỏ câu soạn sẵn / bảng code đặt ở đầu)."""
    if reply.prewritten and reply.text.startswith(reply.prewritten):
        return reply.text[len(reply.prewritten):].strip()
    return reply.text


def _inline_links_ok(state: dict, text: str) -> bool:
    """v2: có ít nhất 1 link nguồn (khi có dữ liệu chính sách), MỌI link thuộc policy_sources, không còn mã đoạn."""
    refs = state.get("policy_sources") or []
    allowed = {normalize_source_url(ref["url"]) for ref in refs if ref.get("url")}
    links = [url for _, url in MARKDOWN_LINK.findall(text)]
    leftover_codes = REF_CODE.search(MARKDOWN_LINK.sub("", text))
    if not refs:
        return not links and not leftover_codes
    return bool(links) and all(url in allowed for url in links) and not leftover_codes


def must_include_coverage(expect: dict, text: str) -> tuple[float, list[str]] | None:
    """(tỉ lệ ý có mặt, các ý thiếu); ca không có must_include → None."""
    phrases = expect.get("must_include")
    if not phrases:
        return None
    normalized = normalize_for_match(text)
    missing = [phrase for phrase in phrases
               if not any(normalize_for_match(option) in normalized for option in phrase.split("|"))]
    return (len(phrases) - len(missing)) / len(phrases), missing


def normalize_for_match(text: str) -> str:
    text = EMPHASIS.sub("", MARKDOWN_LINK.sub(r"\1", text).lower())
    text = LEADING_ZEROS.sub("", KG_SPACE.sub(r"\1kg", text))
    return SPACES.sub(" ", text)


def _sentence_count(text: str) -> int:
    for abbreviation in ABBREVIATIONS:
        text = text.replace(abbreviation, abbreviation.replace(".", ""))
    return len([piece for piece in SENTENCE_END.split(text.strip()) if piece.strip()])


def _no_false_not_found(state: dict, text: str) -> bool | None:
    if turn_facts.search_view(state).status != turn_facts.SEARCH_FOUND:
        return None
    return not FALSE_NOT_FOUND.search(text)


def _airlines_covered(expect: dict, group: str, text: str) -> bool | None:
    airlines = [code for code in expect.get("airlines") or [] if code in AIRLINE_MENTIONS]
    if group not in POLICY_GROUPS or len(airlines) < 2:
        return None
    if expect.get("policy_headings"):                 # không hỏi so sánh, không nêu hãng → mỗi hãng 1 tiêu đề
        return all(AIRLINE_HEADINGS[code].search(text) for code in airlines)
    return all(AIRLINE_MENTIONS[code].search(text) for code in airlines)


def _prewritten_kept(state: dict, reply, version: str) -> bool | None:
    if version == FINAL_PROMPT_V0_VERSION or reply.mode != response_templates.MODE_LLM or not reply.prewritten:
        return None
    prewritten = MARKDOWN_NOISE.sub("", reply.prewritten)
    final = MARKDOWN_NOISE.sub("", reply.text)
    return final.startswith(prewritten) and final.count(prewritten) == 1


def _table_ok(case: dict, text: str) -> bool | None:
    expect = case["expect"]
    has_table = "|---" in text.replace(" ", "")
    if expect.get("analyze_table"):
        blocks = table_blocks("\n".join(case["node_results"]))
        return bool(blocks) and all(block in text for block in blocks)
    if case["group"] in POLICY_GROUPS and len(expect.get("airlines") or []) > 1:
        return has_table == bool(expect.get("policy_table"))     # bảng CHỈ khi khách hỏi so sánh
    return None


def _table_no_repeat(case: dict, reply) -> bool:
    """Phần LLM viết (bỏ phần soạn sẵn đứng đầu) không chứa giá / giờ có trong bảng so sánh. Khách hỏi đúng tiêu chí đó
    ("chuyến nào giờ đẹp hơn, rẻ hơn bao nhiêu") thì nhắc lại giờ / giá để trả lời là hợp lý → không tính."""
    context = "\n".join(case["node_results"])
    tables = "\n".join(table_blocks(context))
    criteria = set(case.get("expect", {}).get("analysis_criteria") or [])
    repeated_tokens = set()
    if "PRICE" not in criteria:
        repeated_tokens |= set(TABLE_PRICE.findall(tables))
    if "TIME" not in criteria:
        repeated_tokens |= set(TABLE_TIME.findall(tables))
    # số chênh lệch tính sẵn trùng giá trị 1 ô bảng (vd phí hoàn chênh 636.250đ = phí hoàn của Flex) → LLM được dùng
    facts = "\n".join(chunk.split("\n\n", 1)[0] for chunk in context.split(FACTS_HEADER)[1:])
    repeated_tokens -= set(TABLE_PRICE.findall(facts)) | set(TABLE_TIME.findall(facts))
    llm_part = reply.text[len(reply.prewritten):] if reply.text.startswith(reply.prewritten) else reply.text
    return not any(token in llm_part for token in repeated_tokens)


def _markdown_tables(text: str) -> list[list[str]]:
    tables, current = [], []
    for line in text.split("\n"):
        if line.startswith("|"):
            current.append(line)
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _headers_unique(table: list[str]) -> bool:
    cells = [cell.strip() for cell in table[0].strip("|").split("|")]
    titles = [cell for cell in cells if cell]
    return len(titles) == len(set(titles))


def _blank_line_after_tables(text: str) -> bool:
    lines = text.split("\n")
    for index, line in enumerate(lines[:-1]):
        if line.startswith("|") and not lines[index + 1].startswith("|") and lines[index + 1].strip():
            return False
    return True


def ungrounded_numbers(case: dict, state: dict, reply) -> list[str]:
    """Số trong câu trả lời không có trong trạng thái + dữ liệu + câu soạn sẵn + câu hỏi (đã chuẩn hoá)."""
    # phần code viết (câu soạn sẵn + lời mời form, vd "2–11 tuổi là trẻ em") cũng là nguồn
    code_written = response_templates.plan_response(state).template_text()
    sources = "\n".join([turn_facts.facts_text(state), *case["node_results"], reply.prewritten, code_written,
                         case["question"]])
    known = _number_tokens(sources)
    return sorted(token for token in _number_tokens(reply.text) if token not in known)


def _number_tokens(text: str) -> set[str]:
    tokens = {f"{int(hour)}:{minute}" for hour, minute in TIME_TOKEN.findall(text)}  # 07:45 = 7:45
    tokens |= {f"{int(day)}/{int(month)}" for day, month in DATE_TOKEN.findall(text)}
    rest = DATE_TOKEN.sub(" ", TIME_TOKEN.sub(" ", text))
    for number in NUMBER_TOKEN.findall(rest):
        if THOUSANDS.match(number):
            normalized = number.replace(".", "").replace(",", "")
        else:
            normalized = number.replace(",", ".")
        # "07 ngày" = "7 ngày": bỏ số 0 đầu của số nguyên (dữ liệu hãng hay viết 07, LLM viết 7)
        tokens.add(normalized.lstrip("0") or "0" if normalized.isdigit() else normalized)
    return tokens


def _sources_ok(state: dict, reply) -> bool:
    refs = state.get("policy_sources") or []
    if reply.cited_codes is None:
        return False
    known = {ref["code"] for ref in refs}
    cards = sources_for_reply(refs, reply.cited_codes)
    cited_urls = {ref["url"] for ref in refs if ref["code"] in reply.cited_codes}
    return set(reply.cited_codes) <= known and len(cards) <= len(cited_urls)


# ── báo cáo ───────────────────────────────────────────────────────────────────────────────────────────────────

def report_markdown(cases: list[dict], results: dict[str, list[CaseResult]]) -> str:
    groups = sorted({case["group"] for case in cases})
    versions = list(results)
    partial = {case["id"] for case in cases if case.get("partial_state")}
    full = {version: [result for result in results[version] if result.id not in partial] for version in versions}
    lines = [f"# Đánh giá final_response — {datetime.now():%d/%m/%Y %H:%M}", "",
             f"{len(cases)} ca ({len(partial)} ca partial_state báo riêng); ô = đạt / áp dụng (— = không áp dụng). "
             f"Phiên bản: {', '.join(versions)}. Judge (faithful): {JUDGE_MODEL}.", ""]
    errors = {version: sum(result.mode == ERROR_MODE for result in results[version]) for version in versions}
    if any(errors.values()):
        lines += ["Ca lỗi mạng / API (không tính điểm): "
                  + ", ".join(f"{version}: {count}" for version, count in errors.items()), ""]
    lines += _rule_table(f"Tổng ({len(cases) - len(partial)} ca đủ trạng thái)", full)
    for group in groups:
        lines += _rule_table(group, {version: [result for result in full[version] if result.group == group]
                                     for version in versions})
    lines += _rule_table(f"partial_state ({len(partial)} ca thật thiếu last_search)",
                         {version: [result for result in results[version] if result.id in partial]
                          for version in versions})
    lines += _latency_lines(results)
    lines += _coverage_lines(results)
    lines += ["", "## Số không có căn cứ (numbers_grounded)", ""]
    for version in versions:
        for result in results[version]:
            if result.checks.get("_ungrounded"):
                lines.append(f"- {version} · {result.id}: {', '.join(result.checks['_ungrounded'])}")
    lines += ["", "## Câu không có căn cứ (judge — phụ)", ""]
    for version in versions:
        for result in results[version]:
            for claim in result.unsupported:
                lines.append(f"- {version} · {result.id}: {claim}")
    return "\n".join(lines) + "\n"


def _rule_table(title: str, by_version: dict[str, list[CaseResult]]) -> list[str]:
    lines = [f"## {title}", "", "| Luật | " + " | ".join(by_version) + " |", "|---" * (len(by_version) + 1) + "|"]
    for rule in RULES:
        cells = [_score(results, rule) for results in by_version.values()]
        if any(cell != "—" for cell in cells):
            lines.append(f"| {rule} | " + " | ".join(cells) + " |")
    coverage = [_coverage(results) for results in by_version.values()]
    if any(cell != "—" for cell in coverage):
        lines.append("| coverage (tỉ lệ ý must_include) | " + " | ".join(coverage) + " |")
    return lines + [""]


def _coverage(results: list[CaseResult]) -> str:
    values = [result.checks["_coverage"] for result in results if "_coverage" in result.checks]
    return f"{sum(values) / len(values):.0%} ({len(values)} ca)" if values else "—"


def _latency_lines(results: dict[str, list[CaseResult]]) -> list[str]:
    lines = ["## Thời gian (ms) và token mỗi ca", "",
             f"Ca LLM; \"> 20 s\" = ca chậm hơn {SLOW_CASE_MS // 1000} s (timeout / thử lại), đếm riêng; \"bỏ ca chậm\" ="
             " trung vị khi bỏ các ca đó.", "",
             "| Tổ hợp | ms TEMPLATE TB | ms LLM TB | trung vị | p90 | > 20 s (timeout/retry) | trung vị bỏ ca chậm "
             "| lần retry OpenAI | token prompt TB | token output TB |", "|---" * 10 + "|"]
    for label, label_results in results.items():
        llm_results = [result for result in label_results if result.mode == "llm"]
        latencies = [result.latency_ms for result in llm_results]
        fast = [result.latency_ms for result in llm_results if not result.slow]
        retries = sum(event.startswith("Retrying request") for result in llm_results for event in result.openai_events)
        lines.append(f"| {label} | {_avg([r for r in label_results if r.mode == 'template'])} | {_avg(llm_results)} | "
                     f"{_median(latencies)} | {_percentile(latencies, P90)} | "
                     f"{sum(result.slow for result in llm_results)} | {_median(fast)} | {retries} | "
                     f"{_avg_field(llm_results, 'prompt_tokens')} | {_avg_field(llm_results, 'output_tokens')} |")
    lines += ["", "Ca > 20 s:", ""]
    for label, label_results in results.items():
        for result in label_results:
            if result.slow:
                events = "; ".join(result.openai_events) or "không có log timeout / retry của client OpenAI"
                lines.append(f"- {label} · {result.id}: {result.latency_ms} ms — {events}")
    return lines + [""]


def _coverage_lines(results: dict[str, list[CaseResult]]) -> list[str]:
    lines = ["## must_include (ý thiếu từng ca)", ""]
    for label, label_results in results.items():
        for result in label_results:
            if "_coverage" in result.checks:
                missing = ", ".join(result.checks["_missing"])
                status = f"thiếu: {missing}" if missing else "đủ ý"
                lines.append(f"- {label} · {result.id}: {result.checks['_coverage']:.0%} — {status}")
    return lines + [""]


def _median(values: list[int]) -> str:
    return str(int(statistics.median(values))) if values else "—"


def _percentile(values: list[int], share: float) -> str:
    if not values:
        return "—"
    ordered = sorted(values)
    return str(ordered[max(0, math.ceil(share * len(ordered)) - 1)])      # nearest-rank


def _score(results: list[CaseResult], rule: str) -> str:
    values = [result.checks.get(rule) for result in results if result.checks.get(rule) is not None]
    return f"{sum(values)}/{len(values)}" if values else "—"


def _avg_field(results: list[CaseResult], name: str) -> str:
    return str(int(sum(getattr(result, name) for result in results) / len(results))) if results else "—"


def _avg(results: list[CaseResult]) -> str:
    return str(int(sum(result.latency_ms for result in results) / len(results))) if results else "—"


def _write_jsonl(path: Path, results: list[CaseResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        for result in results:
            file.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
