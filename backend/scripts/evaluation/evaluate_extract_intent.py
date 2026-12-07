"""
Chấm bước extract_intent trên bộ câu dạng dev.json — so các phiên bản prompt trên CHAT_MODEL (gpt-5.6-luna), hoặc
model đã finetune chạy local qua llama-server. --provider openai GỌI OPENAI (tốn token); không ghi DB. Chạy trong
thư mục backend:

    python -m scripts.evaluation.evaluate_extract_intent --prompt v4
    python -m scripts.evaluation.evaluate_extract_intent --prompt v4 --set test
    python -m scripts.evaluation.evaluate_extract_intent --prompt old --ids D001 D014
    python -m scripts.evaluation.evaluate_extract_intent --prompt v1 --limit 10 --concurrency 2
    python -m scripts.evaluation.evaluate_extract_intent --provider llamacpp --label ft-v1-q4 --set test
    python -m scripts.evaluation.evaluate_extract_intent --prompt v4 --set test --model gpt-6-luna --reasoning-effort none --label luna-fc

--model / --reasoning-effort / --method (openai): thử model khác mà không đổi .env — bản sao llm_setup.extract_llm của node
(cùng timeout / retry / temperature), chỉ đổi model, reasoning_effort; không cờ = đúng extract_llm + EXTRACTION_METHOD của node.
Đổi một trong 3 cờ thì bắt buộc --label (khỏi ghi đè kết quả của model mặc định). Thử gpt-6-luna 27/11/2026: bịa giá trị cho
mọi entity (entity_f1 0.30) → không dùng.

--provider llamacpp: POST {LLAMACPP_URL}/completion (core/config.py, mặc định http://127.0.0.1:8080). Prompt thô + body
dựng ĐÚNG như lúc train và như node chạy thật: ai_orchestrator/llm/local_extract (render_chatml(EXTRACT_PROMPT_FT,
phần user), completion_body) — phần user = extract_intent_node.build_user_text với
USER_TEMPLATE của node, giống hệt extract_model/04_build_base_dataset.py. Không ràng buộc json_schema (đo đúng khả năng model);
JSON lỗi / sai schema → lỗi parse như provider openai. Chạy tuần tự, latency = thời gian HTTP thật. Bắt buộc --label
(tên file ra, vd ft-v1-q4); không dùng --prompt. --llama-prompt mini (30/11/2026): system = prompt đầy đủ của model API
(EXTRACT_PROMPT_MINI, extract-v4) thay EXTRACT_PROMPT_FT — chấm model GỐC chưa finetune; cổng riêng đặt bằng biến môi trường
LLAMACPP_URL trên dòng lệnh, vd LLAMACPP_URL=http://127.0.0.1:8081 … --provider llamacpp --llama-prompt mini --label qwen35-2b-base-q4.

--prompt: old = prompt cũ (old_extract_prompt.py); v1, v2 = bản sao v<N>_extract_prompt.py; bản node đang dùng =
graph/prompts/extract_prompt.py, tên lấy từ PROMPT_VERSION (extract-v4 → v4). Thử bản mới: chép bản đang dùng thành
v<N>_extract_prompt.py + thêm vào PROMPT_COPIES rồi mới sửa extract_prompt.py; quay lại bản cũ thì bỏ bản đó khỏi
PROMPT_COPIES (không được trùng tên với bản node đang dùng — script báo lỗi).
Mỗi mẫu dựng tin nhắn ĐÚNG như node (extract_intent_node.build_messages / history_text / filters_text) với
current_time của mẫu; bản sao dùng system prompt + USER_TEMPLATE của chính nó. old: dựng như node cũ (ChatPromptTemplate: prompt cũ + chat_history + current_filters trong system, câu
khách ở human) nhưng CÙNG đầu vào (thời gian, bộ lọc JSON, 4 lượt lịch sử) để chỉ khác ở prompt. Mọi bản dùng chung
schema ExtractionOutput hiện tại, cùng client + cách gọi của node (extract_llm, method=EXTRACTION_METHOD —
function_calling không strict).

Điểm (dự đoán so với expected_output, intent không phân biệt hoa thường):
  parsed_ok   model trả JSON đúng schema
  qc_ok       mọi query_context dự đoán là đoạn con của user_message SAU khi bỏ dấu, chữ thường, gom khoảng trắng (vietnamese_accents.fold)
              — prompt v4 viết lại có dấu nên không còn so nguyên văn
  qc_accent_word_acc  (chính) tỉ lệ từ của query_context có dấu (nhãn query_context_accented) mà dự đoán viết đúng dấu: gióng
              2 câu theo từ đã bỏ dấu, từ thiếu = sai; dự đoán chép nguyên văn không dấu chỉ đúng các từ vốn không dấu.
              Chỉ câu có nhãn (câu gõ không dấu); nhóm không có câu như vậy → "-"
  qc_accent_em  (phụ) tỉ lệ task có query_context trùng hẳn nhãn có dấu (bỏ qua hoa thường, dấu câu, kiểu đặt dấu thanh)
  intent_f1   micro, theo multiset intent mỗi câu
  entity_f1   micro, tập (intent, trường, giá trị) bỏ query_context và topic_keyword (cách diễn đạt tự do, chấm riêng
              ở topic_ok); ngày so SAU normalize_date (today = ngày của current_time); danh sách so không theo thứ tự
  frame_em    toàn bộ task khớp (bỏ query_context, topic_keyword; không theo thứ tự task)
  state_em    state SAU khi ghi: merge_dicts(current_filters, new_filters) của dự đoán == của expected (đã giải
              replace_value và CLEAR) + action_targets; bỏ khoá False / None / [] ở cả 2 bên trước khi so
  topic_ok    tỉ lệ task policy/promo trong expected có topic_keyword mà task dự đoán cùng intent có topic_keyword
              Jaccard từ (chữ thường, bỏ dấu) ≥ TOPIC_JACCARD_MIN; nhóm không có task như vậy → "-"
  extra_fields  số trường thừa TB mỗi câu: (intent, trường) model ghi mà expected không có — kể cả ghi false / rỗng

Đọc: --set dev = data/eval/dev.json (mặc định, dùng khi sửa prompt), --set test =
data/finetune/test/golden_test.json (finetune/paths.py; cùng định dạng, chấm chốt); --data <file> thay cho --set.
Ghi: data/eval/out/<tên>_<set>.jsonl (mỗi câu 1 dòng) + <tên>_<set>_summary.json (điểm tổng, theo group,
15 câu sai đầu tiên); <tên> = --label nếu có, không thì --prompt; --data → <tên>_<tên file>.
"""
import argparse
import asyncio
import json
import math
import re
import statistics
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from pydantic import ValidationError

from app.ai_orchestrator.graph.nodes import extract_intent_node as extract_mod
from app.ai_orchestrator.llm import extract_health, local_extract
from app.ai_orchestrator.graph.prompts.extract_prompt import EXTRACT_PROMPT_FT, EXTRACT_PROMPT_MINI, PROMPT_VERSION
from app.core.config import CHAT_MODEL, EXTRACT_REASONING_EFFORT
from app.core import llm_setup
from app.schemas.chat_state import ExtractionOutput
from scripts import vietnamese_accents
from scripts.evaluation import paths as eval_paths
from scripts.evaluation.extract_prompt_versions import v1 as v1_extract_prompt, v2 as v2_extract_prompt
from scripts.evaluation.extract_prompt_versions.original import EXTRACT_SYSTEM_PROMPT
from scripts.extract_model import paths as finetune_paths
from app.utils.helpers import merge_dicts, normalize_date


# dev: chỉnh prompt; test: bộ golden riêng (finetune/paths.GOLDEN_TEST) — chỉ chấm chốt, không sửa prompt theo nó
DATA_SETS = {"dev": eval_paths.DEV_SET,
             "test": finetune_paths.GOLDEN_TEST}
OUT_DIR = eval_paths.OUT_DIR
# bản sao các phiên bản đã thay — module có PROMPT_VERSION, USER_TEMPLATE, EXTRACT_PROMPT_MINI
# v4 = bản node đang dùng (v3 thử 16/11/2026, kết quả kém → bỏ)
PROMPT_COPIES = {"v1": v1_extract_prompt, "v2": v2_extract_prompt}
CURRENT_PROMPT = PROMPT_VERSION.removeprefix("extract-")      # prompt node đang dùng, vd "v4"
assert CURRENT_PROMPT not in PROMPT_COPIES, f"{PROMPT_VERSION} trùng tên một bản sao trong PROMPT_COPIES"
PROMPT_CHOICES = ("old", *PROMPT_COPIES, CURRENT_PROMPT)
PROMPT_LABEL = {"old": "extract-old", **{key: copy.PROMPT_VERSION for key, copy in PROMPT_COPIES.items()},
                CURRENT_PROMPT: PROMPT_VERSION}
DEFAULT_CONCURRENCY = 3          # request song song mặc định
MAX_CONCURRENCY = 5              # trần — tránh vượt rate limit OpenAI
WRONG_EXAMPLES = 15              # số câu sai đầu tiên ghi vào summary
MAX_CAUSE_DEPTH = 5              # lần ngược chuỗi __cause__ tìm ValidationError (langchain bọc 1–2 lớp)
EMPTY_VALUES = (None, "", [])    # model ghi trường rỗng = coi như không ghi
DATE_FIELDS = ("departure_date", "return_date")
METRIC_COLUMNS = ("parsed_ok", "qc_ok", "qc_accent_word_acc", "qc_accent_em", "intent_f1", "entity_f1", "frame_em",
                  "state_em", "topic_ok", "extra_fields")
FREE_TEXT_FIELDS = frozenset({"topic_keyword"})          # không chấm khớp tuyệt đối — xem topic_ok
TOPIC_INTENTS = frozenset({"policy_question", "promo_search"})
TOPIC_JACCARD_MIN = 0.5            # ≥ nửa số từ chung: "hành lý xách tay" ~ "quy định hành lý xách tay"
LATENCY_P90 = 90
COLUMN_WIDTH = 20               # đủ cho tên cột dài nhất (qc_accent_word_acc) + khoảng cách

PROVIDERS = ("openai", "llamacpp")
STRUCTURED_METHODS = ("function_calling", "json_schema")
NO_REASONING = "none"              # reasoning_effort tắt suy luận — vẫn nhận temperature 0
LLAMACPP_TIMEOUT_SECONDS = 120    # 1 câu; GPU yếu / chạy CPU prefill prompt ~1,5k token mất vài giây
FT_PROMPT_LABEL = "extract-ft"    # summary: model finetune dùng EXTRACT_PROMPT_FT
# --llama-prompt (llamacpp): system prompt đặt trong ChatML. ft (mặc định) = EXTRACT_PROMPT_FT như lúc train + node chạy
# thật; mini = prompt đầy đủ của model API (EXTRACT_PROMPT_MINI, extract-v4) — chấm model GỐC chưa finetune (zero-shot,
# chưa học quy ước của prompt rút gọn), 30/11/2026. Cách dựng phần user / body / chấm điểm không đổi
LLAMA_PROMPTS = {"ft": (EXTRACT_PROMPT_FT, FT_PROMPT_LABEL), "mini": (EXTRACT_PROMPT_MINI, PROMPT_VERSION)}
DEFAULT_LLAMA_PROMPT = "ft"
LABEL_PATTERN = re.compile(r"^[\w.-]+$")      # --label thành tên file


@dataclass
class RunInfo:
    """Lượt chấm đang chạy — ghi vào summary + tên file ra."""
    name: str                  # tiền tố tên file: --label, không thì --prompt
    prompt: str                # nhãn prompt (PROMPT_LABEL / extract-ft)
    model: str
    method: str
    strict: bool | None        # None: không áp dụng (llamacpp không dùng structured output)
    endpoint: str | None = None
    reasoning_effort: str | None = None

# node cũ (trước extract-v1): prompt + lịch sử + bộ lọc trong system, câu khách ở human
OLD_TEMPLATE = ChatPromptTemplate.from_messages([
    ("system", EXTRACT_SYSTEM_PROMPT + "\n<chat_history>\n{chat_history}\n</chat_history>\n"
               "<current_filters>\n{current_filters}\n</current_filters>"),
    ("human", "{query}"),
])


@dataclass
class Sample:
    id: str
    group: str
    noisy: bool
    moment: datetime                 # current_time của mẫu
    turns: list[str]                 # "User: …\nBot: …" như final_response lưu
    current_filters: dict
    user_message: str
    expected: ExtractionOutput
    accented: list[str] | None = None     # query_context có dấu theo thứ tự task; None = câu không chấm dấu

    @property
    def today(self) -> date:
        return self.moment.date()


@dataclass
class Prediction:
    parsed: ExtractionOutput | None = None
    raw_text: str = ""
    error: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0           # phần tokens_in đọc từ prompt cache (giá rẻ hơn) — để ước chi phí
    tokens_reasoning: int = 0        # phần tokens_out là suy luận (model suy luận)
    latency_ms: int = 0


@dataclass
class SampleScore:
    parsed_ok: bool
    qc_ok: bool
    intent_tp: int
    intent_pred: int
    intent_gold: int
    entity_tp: int
    entity_pred: int
    entity_gold: int
    frame_em: bool
    state_em: bool
    extra_fields: int
    topic_total: int                   # task policy/promo trong expected có topic_keyword
    topic_hits: int                    # trong số đó, có topic dự đoán Jaccard ≥ TOPIC_JACCARD_MIN
    accent_words: int                  # số từ của các nhãn query_context_accented (0 = câu không chấm dấu)
    accent_word_hits: int
    accent_tasks: int
    accent_exact: int
    failed: list[str] = field(default_factory=list)


def main() -> None:
    args = _parse_args()
    data_path, data_name = _data_source(args)
    samples = load_samples(data_path, args.ids, args.limit)
    run = _run_info(args)
    print(f"Chấm {len(samples)} câu ({data_name}) — prompt {run.prompt}, model {run.model}, method {run.method}, "
          f"song song {args.concurrency}" + (f", {run.endpoint}" if run.endpoint else ""))
    if args.provider == "llamacpp":
        problem = extract_health.require_llama_health(always=True)
        if problem:
            raise SystemExit(f"DỪNG: {problem}")
        predictions = predict_all_llamacpp(samples, run.endpoint, LLAMA_PROMPTS[args.llama_prompt][0])
    else:
        chain = make_chain(run.model, run.reasoning_effort, run.method)
        predictions = asyncio.run(predict_all(samples, args.prompt, args.concurrency, chain))
    scores = [score_sample(sample, prediction) for sample, prediction in zip(samples, predictions)]
    stem = f"{run.name}_{data_name}"
    summary = build_summary(run, data_name, samples, predictions, scores)
    jsonl_path, summary_path = write_outputs(stem, samples, predictions, scores, summary)
    print(summary_table(summary))
    print(f"\nĐã ghi: {jsonl_path}\n        {summary_path}")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chấm extract_intent trên bộ câu dev (openai: GỌI OPENAI; "
                                                 "llamacpp: model finetune qua llama-server)")
    parser.add_argument("--provider", choices=PROVIDERS, default="openai",
                        help="openai (mặc định) = CHAT_MODEL + --prompt; llamacpp = llama-server tại "
                             f"{local_extract.completion_url()} (LLAMACPP_URL), prompt EXTRACT_PROMPT_FT, cần --label")
    parser.add_argument("--prompt", choices=PROMPT_CHOICES,
                        help=f"(openai, bắt buộc) old = prompt cũ, {', '.join(PROMPT_COPIES)} = bản sao, "
                             f"{CURRENT_PROMPT} = prompt node đang dùng")
    parser.add_argument("--label", help="tên file ra data/eval/out/<label>_<set>.jsonl, vd ft-v1-q4 (bắt buộc với llamacpp; "
                                        "openai: mặc định = --prompt)")
    parser.add_argument("--set", choices=tuple(DATA_SETS), default="dev",
                        help="dev = data/eval/dev.json (mặc định), test = data/finetune/test/golden_test.json")
    parser.add_argument("--data", help="file JSON dạng dev.json, thay cho --set")
    parser.add_argument("--ids", nargs="*", help="chỉ chấm các id này")
    parser.add_argument("--limit", type=int, help="chỉ chấm N câu đầu")
    parser.add_argument("--model", help=f"(openai) model tách ý, mặc định CHAT_MODEL = {CHAT_MODEL}")
    parser.add_argument("--reasoning-effort", help="(openai) gửi reasoning_effort cho model suy luận, vd none; "
                                                   "mặc định không gửi (như node)")
    parser.add_argument("--method", choices=STRUCTURED_METHODS,
                        help=f"(openai) structured output, mặc định {extract_mod.EXTRACTION_METHOD} như node")
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY,
                        help=f"số request song song (openai; mặc định {DEFAULT_CONCURRENCY}, tối đa {MAX_CONCURRENCY}"
                             "; llamacpp luôn 1)")
    parser.add_argument("--llama-prompt", choices=tuple(LLAMA_PROMPTS), default=DEFAULT_LLAMA_PROMPT,
                        help="(llamacpp) system prompt: ft = EXTRACT_PROMPT_FT (mặc định, model finetune); mini = prompt "
                             "đầy đủ của model API (model gốc chưa finetune)")
    args = parser.parse_args()
    _check_provider_args(parser, args)
    args.concurrency = 1 if args.provider == "llamacpp" else max(1, min(args.concurrency, MAX_CONCURRENCY))
    return args


def _check_provider_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """--prompt chỉ có nghĩa với openai; llamacpp bắt buộc --label (khỏi ghi đè data/eval/out/<prompt>_<set> cũ)."""
    if args.provider == "openai" and not args.prompt:
        parser.error("--provider openai cần --prompt")
    if args.provider == "llamacpp":
        if args.prompt:
            parser.error("--provider llamacpp luôn dùng EXTRACT_PROMPT_FT — bỏ --prompt")
        if not args.label:
            parser.error("--provider llamacpp cần --label (vd ft-v1-q4)")
    elif args.llama_prompt != DEFAULT_LLAMA_PROMPT:
        parser.error("--llama-prompt chỉ dùng với --provider llamacpp")
    overrides = [flag for flag, value in (("--model", args.model), ("--reasoning-effort", args.reasoning_effort),
                                          ("--method", args.method)) if value]
    if overrides and args.provider == "llamacpp":
        parser.error(f"{', '.join(overrides)} chỉ dùng với --provider openai")
    if overrides and not args.label:
        parser.error(f"{', '.join(overrides)} cần --label (khỏi ghi đè kết quả của model mặc định)")
    if args.label is None:
        return
    if not LABEL_PATTERN.match(args.label):
        parser.error("--label chỉ gồm chữ, số, '_', '-', '.'")
    if args.provider == "llamacpp" and args.label in PROMPT_CHOICES:
        parser.error(f"--label {args.label} trùng tên kết quả của prompt OpenAI — đặt tên khác")


def _run_info(args: argparse.Namespace) -> RunInfo:
    if args.provider == "llamacpp":
        return RunInfo(name=args.label, prompt=LLAMA_PROMPTS[args.llama_prompt][1], model=args.label,
                       method="llamacpp-completion",
                       strict=None, endpoint=local_extract.completion_url())
    return RunInfo(name=args.label or args.prompt, prompt=PROMPT_LABEL[args.prompt], model=args.model or CHAT_MODEL,
                   method=args.method or extract_mod.EXTRACTION_METHOD, strict=False,
                   reasoning_effort=args.reasoning_effort)


def _data_source(args: argparse.Namespace) -> tuple[Path, str]:
    """(file dữ liệu, tên dùng trong tên file ra + summary): --data nếu có, không thì bộ --set."""
    if args.data:
        data_path = Path(args.data)
        return data_path, data_path.stem
    return DATA_SETS[args.set], args.set


# ── dữ liệu ───────────────────────────────────────────────────────────────────────────────────────────────────

def load_samples(path: Path, ids: list[str] | None = None, limit: int | None = None) -> list[Sample]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if ids:
        wanted = set(ids)
        rows = [row for row in rows if row["id"] in wanted]
    if limit:
        rows = rows[:limit]
    return [_sample(row) for row in rows]


def _sample(row: dict) -> Sample:
    turns = [f"User: {turn['user']}\nBot: {turn['bot']}" for turn in row.get("chat_history") or []]
    return Sample(id=row["id"], group=row.get("group", ""), noisy=bool(row.get("noisy")),
                  moment=_parse_moment(row["current_time"]), turns=turns,
                  current_filters=row.get("current_filters") or {}, user_message=row["user_message"],
                  expected=ExtractionOutput.model_validate(row["expected_output"]), accented=_accented_labels(row))


def _accented_labels(row: dict) -> list[str] | None:
    """query_context_accented (golden_test cũ: expected_output giữ nguyên văn) hoặc, bộ viết theo luật v4, chính
    query_context đã có dấu của câu gõ không dấu. Câu có dấu / chưa có nhãn → None."""
    if row.get("query_context_accented"):
        return row["query_context_accented"]
    contexts = [task["query_context"] for task in row["expected_output"]["tasks"]]
    plain_message = not vietnamese_accents.has_mark(row["user_message"])
    return contexts if plain_message and any(map(vietnamese_accents.has_mark, contexts)) else None


def _parse_moment(raw: str) -> datetime:
    """ISO ('2026-11-27T20:40:00+07:00') hoặc dạng hiển thị ('2026-11-19 (Thứ Năm) 09:30')."""
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        day_part, _, rest = raw.partition(" (")
        clock = rest.partition(") ")[2] or "00:00"
        return datetime.fromisoformat(f"{day_part}T{clock}")


# ── gọi model ─────────────────────────────────────────────────────────────────────────────────────────────────

def make_chain(model: str = CHAT_MODEL, reasoning_effort: str | None = None,
               method: str = extract_mod.EXTRACTION_METHOD):
    """Mặc định: đúng client + method của node; include_raw: lấy cả tin nhắn gốc (output thô, số token) lẫn kết quả parse."""
    return extract_model(model, reasoning_effort).with_structured_output(ExtractionOutput, method=method,
                                                                         include_raw=True)


def extract_model(model: str, reasoning_effort: str | None):
    """llm_setup.extract_llm của node, hoặc client dựng ĐÚNG như node (llm_setup.openai_chat — cùng timeout, retry) cho
    model khác: model suy luận → reasoning_effort (không cờ → EXTRACT_REASONING_EFFORT của .env), temperature 0 chỉ khi
    effort "none" (effort khác → API chỉ nhận temperature mặc định — đo 29/11/2026); model thường → temperature 0, bỏ qua
    reasoning_effort."""
    if model == CHAT_MODEL and reasoning_effort is None:
        return llm_setup.extract_llm
    return llm_setup.openai_chat(model, reasoning_effort=reasoning_effort or EXTRACT_REASONING_EFFORT,
                                 timeout=llm_setup.EXTRACT_TIMEOUT_SECONDS)


async def predict_all(samples: list[Sample], prompt: str, concurrency: int, chain=None) -> list[Prediction]:
    chain = chain or make_chain()
    semaphore = asyncio.Semaphore(concurrency)

    async def predict_one(sample: Sample) -> Prediction:
        async with semaphore:
            return await predict(chain, build_messages(sample, prompt))

    return await asyncio.gather(*(predict_one(sample) for sample in samples))


def build_messages(sample: Sample, prompt: str) -> list:
    state = _node_state(sample)
    current_time = extract_mod.format_current_time(sample.moment)
    if prompt == CURRENT_PROMPT:
        return extract_mod.build_messages(state, current_time)
    if prompt in PROMPT_COPIES:
        return _copy_messages(PROMPT_COPIES[prompt], state, current_time)
    return OLD_TEMPLATE.format_messages(current_time=current_time, chat_history=extract_mod.history_text(state),
                                        current_filters=extract_mod.filters_text(sample.current_filters),
                                        query=sample.user_message)


def _node_state(sample: Sample) -> dict:
    """Các khoá state node đọc khi dựng tin nhắn (chat_history: "User: …\\nBot: …" như final_response lưu)."""
    return {"search_filters": sample.current_filters, "chat_history": {"messages": sample.turns},
            "user_message": sample.user_message}


def _copy_messages(copy, state: dict, current_time: str) -> list:
    """Như node.build_messages nhưng với system prompt + USER_TEMPLATE của bản sao (đầu vào dựng bằng cùng hàm node)."""
    user_text = extract_mod.build_user_text(state, current_time, copy.USER_TEMPLATE)
    return [SystemMessage(copy.EXTRACT_PROMPT_MINI), HumanMessage(user_text)]


async def predict(chain, messages: list) -> Prediction:
    started = time.perf_counter()
    try:
        result = await chain.ainvoke(messages)
    except Exception as error:  # noqa: BLE001 — lỗi API của 1 câu không dừng cả lượt chấm
        return Prediction(error=_error_text(error), latency_ms=_ms_since(started))
    raw = result.get("raw")
    usage = getattr(raw, "usage_metadata", None) or {}
    parsing_error = result.get("parsing_error")
    return Prediction(parsed=result.get("parsed"), raw_text=_raw_text(raw),
                      error=f"parse: {_error_text(parsing_error)}" if parsing_error else None,
                      tokens_in=int(usage.get("input_tokens", 0)), tokens_out=int(usage.get("output_tokens", 0)),
                      tokens_cached=int((usage.get("input_token_details") or {}).get("cache_read") or 0),
                      tokens_reasoning=int((usage.get("output_token_details") or {}).get("reasoning") or 0),
                      latency_ms=_ms_since(started))


def _error_text(error: BaseException) -> str:
    """Lỗi Pydantic (kể cả bọc trong OutputParserException) → nguyên văn từng lỗi "loc: msg"; lỗi khác → tên + nội dung."""
    validation = _find_validation_error(error)
    if validation is None:
        return f"{type(error).__name__}: {str(error)[:300]}"
    details = [f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in validation.errors()]
    return f"ValidationError ({len(details)}): " + "; ".join(details)


def _find_validation_error(error: BaseException | None) -> ValidationError | None:
    seen = 0
    while error is not None and seen < MAX_CAUSE_DEPTH:
        if isinstance(error, ValidationError):
            return error
        error = error.__cause__ or error.__context__
        seen += 1
    return None


def _raw_text(raw) -> str:
    """Tin nhắn gốc: nội dung JSON (json_schema) hoặc tham số tool call (function_calling)."""
    if raw is None:
        return ""
    if getattr(raw, "content", None):
        return raw.content if isinstance(raw.content, str) else json.dumps(raw.content, ensure_ascii=False)
    tool_calls = getattr(raw, "tool_calls", None) or []
    return json.dumps([call.get("args") for call in tool_calls], ensure_ascii=False)


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


# ── model finetune qua llama-server ───────────────────────────────────────────────────────────────────────────

def predict_all_llamacpp(samples: list[Sample], endpoint: str, system: str = EXTRACT_PROMPT_FT) -> list[Prediction]:
    """Tuần tự: llama-server 1 GPU xử lý từng request — song song chỉ làm latency đo được lẫn thời gian chờ hàng."""
    predictions = []
    for index, sample in enumerate(samples, 1):
        try:
            predictions.append(predict_llamacpp(endpoint, llamacpp_prompt(sample, system)))
        except urllib.error.URLError as error:
            if not predictions:          # câu đầu đã không kết nối được → server chưa chạy, dừng luôn
                raise SystemExit(f"Không kết nối được llama-server tại {endpoint}: {error.reason}") from error
            predictions.append(Prediction(error=f"URLError: {error.reason}"))
        print(f"  {index}/{len(samples)}", end="\r", flush=True)
    print()
    return predictions


def llamacpp_prompt(sample: Sample, system: str = EXTRACT_PROMPT_FT) -> str:
    """Prompt thô khớp từng ký tự với lúc train + node chạy thật: local_extract.render_chatml + EXTRACT_PROMPT_FT
    (system khác chỉ khi --llama-prompt mini)."""
    return local_extract.render_chatml(system, user_text(sample))


def user_text(sample: Sample) -> str:
    """Phần user như extract_model/04_build_base_dataset.user_content: cùng build_user_text, USER_TEMPLATE mặc định của node."""
    return extract_mod.build_user_text(_node_state(sample), extract_mod.format_current_time(sample.moment))


def predict_llamacpp(endpoint: str, prompt: str) -> Prediction:
    """1 câu. Lỗi HTTP (4xx/5xx, quá giờ) → ghi lỗi cho câu đó; mất kết nối (URLError) để caller xử lý."""
    body = local_extract.completion_body(prompt)
    request = urllib.request.Request(endpoint, json.dumps(body).encode("utf-8"),
                                     {"Content-Type": "application/json"})
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=LLAMACPP_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        return Prediction(error=f"HTTP {error.code}: {detail}", latency_ms=_ms_since(started))
    except TimeoutError:
        return Prediction(error=f"Timeout > {LLAMACPP_TIMEOUT_SECONDS}s", latency_ms=_ms_since(started))
    latency_ms = _ms_since(started)
    raw = payload.get("content", "")
    usage = {"tokens_in": int(payload.get("tokens_evaluated", 0)),
             "tokens_out": int(payload.get("tokens_predicted", 0)), "latency_ms": latency_ms}
    try:
        parsed = ExtractionOutput.model_validate_json(raw.strip())
    except ValidationError as error:        # JSON hỏng (json_invalid) hoặc sai schema — như parsing_error của openai
        return Prediction(raw_text=raw, error=f"parse: {_error_text(error)}", **usage)
    return Prediction(parsed=parsed, raw_text=raw, **usage)


# ── chấm ──────────────────────────────────────────────────────────────────────────────────────────────────────

def score_sample(sample: Sample, prediction: Prediction) -> SampleScore:
    gold_tasks = sample.expected.tasks
    parsed_ok = prediction.parsed is not None and prediction.error is None
    pred_tasks = prediction.parsed.tasks if parsed_ok else []

    pred_intents, gold_intents = _intent_counts(pred_tasks), _intent_counts(gold_tasks)
    pred_facts, gold_facts = _facts(pred_tasks, sample.today), _facts(gold_tasks, sample.today)
    score = SampleScore(
        parsed_ok=parsed_ok,
        qc_ok=parsed_ok and all(vietnamese_accents.fold(task.query_context) in vietnamese_accents.fold(sample.user_message)
                                for task in pred_tasks),
        intent_tp=sum((pred_intents & gold_intents).values()),
        intent_pred=sum(pred_intents.values()), intent_gold=sum(gold_intents.values()),
        entity_tp=len(pred_facts & gold_facts), entity_pred=len(pred_facts), entity_gold=len(gold_facts),
        frame_em=parsed_ok and _frames(pred_tasks, sample.today) == _frames(gold_tasks, sample.today),
        state_em=parsed_ok and _state(pred_tasks, sample) == _state(gold_tasks, sample),
        extra_fields=_extra_field_count(pred_tasks, gold_tasks),
        topic_total=len(_topic_tasks(gold_tasks)),
        topic_hits=_topic_hits(pred_tasks, gold_tasks),
        **_accent_scores(sample, pred_tasks),
    )
    score.failed = _failed_metrics(score)
    return score


def _accent_scores(sample: Sample, pred_tasks: list) -> dict:
    """Ghép mỗi task nhãn với task dự đoán cùng intent (chưa dùng) đúng nhiều từ nhất; không có → mọi từ sai."""
    words = hits = exact = 0
    labels = sample.accented or []
    unused = list(pred_tasks)
    for gold, label in zip(sample.expected.tasks, labels):
        words += len(vietnamese_accents.accent_words(label))
        candidates = [task for task in unused if _intent(task) == _intent(gold)]
        if not candidates:
            continue
        best = max(candidates, key=lambda task: vietnamese_accents.accent_word_hits(task.query_context, label)[0])
        hits += vietnamese_accents.accent_word_hits(best.query_context, label)[0]
        exact += vietnamese_accents.same_accented_text(best.query_context, label)
        unused.remove(best)
    return {"accent_words": words, "accent_word_hits": hits, "accent_tasks": len(labels), "accent_exact": exact}


def _intent_counts(tasks: list) -> Counter:
    return Counter(_intent(task) for task in tasks)


def _intent(task) -> str:
    return str(getattr(task.intent, "value", task.intent)).lower()


def _facts(tasks: list, today: date) -> set[tuple]:
    """Tập (intent, trường, giá trị đã chuẩn hoá) của mọi task."""
    facts = set()
    for task in tasks:
        for field_name, value in _entity_items(task, today):
            facts.add((_intent(task), field_name, value))
    return facts


def _frames(tasks: list, today: date) -> Counter:
    """Mỗi task = (intent, tập entity) — so dạng multiset nên không phụ thuộc thứ tự task."""
    return Counter((_intent(task), frozenset(_entity_items(task, today))) for task in tasks)


def _entity_items(task, today: date) -> list[tuple]:
    entities = task.entities.model_dump(mode="json", exclude_none=True) if task.entities else {}
    items = []
    for field_name, value in entities.items():
        if value in EMPTY_VALUES or field_name in FREE_TEXT_FIELDS:
            continue
        items.append((field_name, _normalize_value(field_name, value, today)))
    return items


def _normalize_value(field_name: str, value, today: date):
    if field_name in DATE_FIELDS:
        return normalize_date(value, today) or f"invalid:{value}"
    if isinstance(value, list):
        return tuple(sorted(str(item) for item in value))
    return value


def _state(tasks: list, sample: Sample) -> tuple[dict, dict]:
    """State SAU khi ghi như graph: merge_dicts giải replace_value / CLEAR → 2 cách viết cùng kết quả coi là bằng nhau
    (vd ghi lại giá trị đang có, hay reset + giá trị mới so với chỉ giá trị mới)."""
    new_filters, new_targets = extract_mod.apply_extraction(tasks, sample.current_filters, sample.today)
    merged = merge_dicts(sample.current_filters, new_filters)
    return _without_empty(merged), _without_empty(new_targets)


def _without_empty(values: dict) -> dict:
    """Bỏ khoá False / None / [] (state_em không phạt cách viết khác nhau của cùng một trạng thái)."""
    return {key: value for key, value in values.items() if not _is_empty_state_value(value)}


def _is_empty_state_value(value) -> bool:
    return value is False or value is None or value == []      # dùng `is`: 0 là giá trị thật, không phải False


def _topic_tasks(tasks: list) -> list:
    return [task for task in tasks if _intent(task) in TOPIC_INTENTS and _topic(task)]


def _topic(task) -> str:
    return (task.entities.topic_keyword or "") if task.entities else ""


def _topic_hits(pred_tasks: list, gold_tasks: list) -> int:
    """Mỗi task nhãn ghép với 1 task dự đoán cùng intent (chưa dùng) có topic giống nhất; đạt khi Jaccard ≥ ngưỡng."""
    unused = list(_topic_tasks(pred_tasks))
    hits = 0
    for gold in _topic_tasks(gold_tasks):
        candidates = [pred for pred in unused if _intent(pred) == _intent(gold)]
        if not candidates:
            continue
        best = max(candidates, key=lambda pred: _jaccard(_topic(pred), _topic(gold)))
        if _jaccard(_topic(best), _topic(gold)) >= TOPIC_JACCARD_MIN:
            hits += 1
            unused.remove(best)
    return hits


def _jaccard(left: str, right: str) -> float:
    left_words, right_words = _words(left), _words(right)
    union = left_words | right_words
    return len(left_words & right_words) / len(union) if union else 0.0


def _words(text: str) -> set[str]:
    """Chữ thường, bỏ dấu (đ → d), tách theo ký tự không phải chữ / số."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    plain = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return set(re.findall(r"[a-z0-9]+", plain))


def _extra_field_count(pred_tasks: list, gold_tasks: list) -> int:
    return len(_field_keys(pred_tasks) - _field_keys(gold_tasks))


def _field_keys(tasks: list) -> set[tuple[str, str]]:
    """(intent, trường) model đã ghi — giữ cả giá trị false / rỗng (đó chính là trường thừa cần đếm)."""
    keys = set()
    for task in tasks:
        entities = task.entities.model_dump(exclude_none=True) if task.entities else {}
        for field_name in entities:
            keys.add((_intent(task), field_name))
    return keys


def _failed_metrics(score: SampleScore) -> list[str]:
    failed = [name for name in ("parsed_ok", "qc_ok", "frame_em", "state_em") if not getattr(score, name)]
    if score.intent_tp != score.intent_pred or score.intent_tp != score.intent_gold:
        failed.append("intent")
    if score.entity_tp != score.entity_pred or score.entity_tp != score.entity_gold:
        failed.append("entity")
    if score.topic_hits < score.topic_total:
        failed.append("topic")
    return failed


# ── tổng hợp + ghi file ───────────────────────────────────────────────────────────────────────────────────────

def summarize(scores: list[SampleScore], predictions: list[Prediction]) -> dict:
    count = len(scores)
    latencies = [prediction.latency_ms for prediction in predictions]
    return {
        "n": count,
        "parsed_ok": _rate(scores, "parsed_ok"),
        "qc_ok": _rate(scores, "qc_ok"),
        "qc_accent_word_acc": _ratio(scores, "accent_word_hits", "accent_words"),
        "qc_accent_em": _ratio(scores, "accent_exact", "accent_tasks"),
        **_prf("intent", scores),
        **_prf("entity", scores),
        "frame_em": _rate(scores, "frame_em"),
        "state_em": _rate(scores, "state_em"),
        "topic_ok": _ratio(scores, "topic_hits", "topic_total"),
        "extra_fields": round(statistics.mean(score.extra_fields for score in scores), 3) if count else 0.0,
        "errors": sum(1 for prediction in predictions if prediction.error),
        "tokens_in_avg": round(statistics.mean(p.tokens_in for p in predictions), 1) if count else 0,
        "tokens_out_avg": round(statistics.mean(p.tokens_out for p in predictions), 1) if count else 0,
        "tokens_in_total": sum(p.tokens_in for p in predictions),
        "tokens_cached_total": sum(p.tokens_cached for p in predictions),
        "tokens_out_total": sum(p.tokens_out for p in predictions),
        "tokens_reasoning_total": sum(p.tokens_reasoning for p in predictions),
        "latency_ms_p90": _percentile_ms(latencies, LATENCY_P90),
        "latency_ms_avg": round(statistics.mean(latencies)) if count else 0,
        "latency_ms_max": max(latencies) if count else 0,
    }


def _percentile_ms(values: list[int], percent: int) -> int:
    """Phân vị kiểu "nearest rank" (đủ cho 200 câu)."""
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(percent / 100 * len(ordered)) - 1))]


def _ratio(scores: list[SampleScore], hits_name: str, total_name: str) -> float | None:
    total = sum(getattr(score, total_name) for score in scores)
    return round(sum(getattr(score, hits_name) for score in scores) / total, 4) if total else None


def _rate(scores: list[SampleScore], name: str) -> float:
    return round(sum(1 for score in scores if getattr(score, name)) / len(scores), 4) if scores else 0.0


def _prf(prefix: str, scores: list[SampleScore]) -> dict:
    true_positive = sum(getattr(score, f"{prefix}_tp") for score in scores)
    predicted = sum(getattr(score, f"{prefix}_pred") for score in scores)
    gold = sum(getattr(score, f"{prefix}_gold") for score in scores)
    precision = true_positive / predicted if predicted else 0.0
    recall = true_positive / gold if gold else 0.0
    f1 = 2 * true_positive / (predicted + gold) if predicted + gold else 1.0
    return {f"{prefix}_p": round(precision, 4), f"{prefix}_r": round(recall, 4), f"{prefix}_f1": round(f1, 4)}


def write_outputs(stem: str, samples: list[Sample], predictions: list[Prediction], scores: list[SampleScore],
                  summary: dict) -> tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jsonl_path = OUT_DIR / f"{stem}.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as file:
        for sample, prediction, score in zip(samples, predictions, scores):
            file.write(json.dumps(_row(sample, prediction, score), ensure_ascii=False) + "\n")
    summary_path = OUT_DIR / f"{stem}_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return jsonl_path, summary_path


def _row(sample: Sample, prediction: Prediction, score: SampleScore) -> dict:
    return {
        "id": sample.id, "group": sample.group, "noisy": sample.noisy,
        "output": {"raw": prediction.raw_text, "parsed": _dump(prediction.parsed), "error": prediction.error},
        "scores": asdict(score),
        "tokens_in": prediction.tokens_in, "tokens_out": prediction.tokens_out, "tokens_cached": prediction.tokens_cached,
        "tokens_reasoning": prediction.tokens_reasoning, "latency_ms": prediction.latency_ms,
    }


def build_summary(run: RunInfo, data_name: str, samples: list[Sample], predictions: list[Prediction],
                  scores: list[SampleScore]) -> dict:
    by_group: dict[str, list[int]] = defaultdict(list)
    for index, sample in enumerate(samples):
        by_group[sample.group].append(index)
    groups = {}
    for group, indexes in sorted(by_group.items()):
        groups[group] = summarize([scores[i] for i in indexes], [predictions[i] for i in indexes])
    wrong = [_wrong_example(sample, prediction, score)
             for sample, prediction, score in zip(samples, predictions, scores) if score.failed]
    header = {"prompt": run.prompt, "data": data_name, "model": run.model, "method": run.method, "strict": run.strict}
    if run.endpoint:
        header["endpoint"] = run.endpoint
    if run.reasoning_effort:
        header["reasoning_effort"] = run.reasoning_effort
    return {**header, "created_at": datetime.now().isoformat(timespec="seconds"),
            "overall": summarize(scores, predictions), "by_group": groups, "wrong_examples": wrong[:WRONG_EXAMPLES]}


def _wrong_example(sample: Sample, prediction: Prediction, score: SampleScore) -> dict:
    return {"id": sample.id, "group": sample.group, "user_message": sample.user_message, "failed": score.failed,
            "expected": _dump(sample.expected), "predicted": _dump(prediction.parsed), "error": prediction.error}


def _dump(output: ExtractionOutput | None) -> dict | None:
    return output.model_dump(mode="json", exclude_none=True) if output is not None else None


def summary_table(summary: dict) -> str:
    header = f"{'group':<20}{'n':>4}" + "".join(f"{name:>{COLUMN_WIDTH}}" for name in METRIC_COLUMNS)
    strict = "" if summary["strict"] is None else f" (strict={summary['strict']})"
    title = f"\nPrompt {summary['prompt']} trên {summary['data']} — model {summary['model']}, method {summary['method']}{strict}"
    lines = [title, header, "-" * len(header)]
    for group, values in summary["by_group"].items():
        lines.append(_table_row(group, values))
    lines.append("-" * len(header))
    overall = summary["overall"]
    lines.append(_table_row("TỔNG", overall))
    lines.append(f"\nintent P/R {overall['intent_p']:.3f}/{overall['intent_r']:.3f} · entity P/R "
                 f"{overall['entity_p']:.3f}/{overall['entity_r']:.3f} · lỗi gọi/parse {overall['errors']} · "
                 f"token TB {overall['tokens_in_avg']:.0f} vào / {overall['tokens_out_avg']:.0f} ra · "
                 f"latency TB {overall['latency_ms_avg']} ms (p90 {overall['latency_ms_p90']}, max {overall['latency_ms_max']})")
    return "\n".join(lines)


def _table_row(name: str, values: dict) -> str:
    return f"{name:<20}{values['n']:>4}" + "".join(_cell(values[metric]) for metric in METRIC_COLUMNS)


def _cell(value: float | None) -> str:
    """None (vd topic_ok của nhóm không có câu policy / promo) → "-"."""
    return f"{'-':>{COLUMN_WIDTH}}" if value is None else f"{value:>{COLUMN_WIDTH}.3f}"


if __name__ == "__main__":
    main()
