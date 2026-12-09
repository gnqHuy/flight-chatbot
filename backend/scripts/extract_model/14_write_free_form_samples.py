"""
scripts/extract_model/14_write_free_form_samples.py — C2 / C3: câu VIẾT TỰ DO cho 7_final (train B ~230 câu viết, val tự do ~165).

  python -m scripts.extract_model.14_write_free_form_samples --split train --n 230 [--limit 10] [--budget 3.5]
  python -m scripts.extract_model.14_write_free_form_samples --split val --n 165

  1. spec   code chọn chủ đề + bẫy + kiểu gõ (4 kiểu chia đều) + state (khi chủ đề cần) — KHÔNG có hints giá trị
  2. write  gemini-3.1-pro-preview (nhiệt độ cao, thinking low) viết user_message + message_accented (lô 10)
  3. label  nhãn CHÍNH gemini-3.1-pro-preview + training_label_prompt.md: phải qua label_rules + check_golden_test + query_context là
            chuỗi con nguyên văn; lỗi → gán lại (từng câu, kèm lỗi) tối đa 2 lần, vẫn lỗi → bỏ (đếm).
            Nhãn ĐỐI CHIẾU gpt-5.6-terra (reasoning_effort low) + cùng prompt (chốt 01/12/2026, thay Luna — Luna sai đúng
            các câu bẫy cần dạy nên lọc đồng thuận với Luna đẩy dữ liệu về câu dễ).
  4. judge  khớp (frame + state theo evaluate_extract_intent, query_context so sau bỏ dấu) → nhận; lệch → KHÔNG bỏ, ghi b_review.md
            (train) / val_review.md (val) để duyệt, tạm dùng nhãn Gemini.
Cache theo id ở data/finetune/v4/free_{split}/ (prompt đổi → viết / gán lại); trần chi phí --budget (USD, tính cả lần trước).
"""
import importlib
import argparse
import asyncio
import json
import re
from collections import Counter
from datetime import datetime

from dotenv import load_dotenv

from app.core import llm_setup
from app.core.llm_models import MODEL_PRICES
from app.schemas.chat_state import ExtractionOutput
from scripts import vietnamese_accents
from scripts.evaluation import evaluate_extract_intent
base = importlib.import_module("scripts.extract_model.01_generate_scenarios")
from scripts.extract_model import dataset_utils, label_rules
build_golden_test_set = importlib.import_module("scripts.extract_model.11_build_golden_test_set")
generate_scenario_samples = importlib.import_module("scripts.extract_model.13_generate_scenario_samples")
from scripts.extract_model import golden_and_training_paths
from scripts.paths import BACKEND

GEMINI = build_golden_test_set.GEMINI_MODEL
TERRA = "gpt-5.6-terra"
TERRA_EFFORT = "low"
WRITE_TEMPERATURE = 1.3              # "nhiệt độ cao" (người dùng 01/12/2026) — câu đa dạng hơn bản kịch bản
BATCH = 10
MAX_ATTEMPTS = 3                     # 1 lần đầu + 2 lần gán lại / viết lại
# oos_train / oos_val: bộ mẫu ngoài phạm vi (17_write_out_of_scope_samples, 09/12/2026) — dùng chung Store / judge của file này
SEEDS = {"train": 4101, "val": 4102, "oos_train": 4201, "oos_val": 4202}
PREFIX = {"train": "B", "val": "VF", "oos_train": "O", "oos_val": "VO"}
REVIEW_FILE = {"train": "b_review.md", "val": "val_review.md", "oos_train": "oos_train_review.md",
               "oos_val": "oos_val_review.md"}
TYPINGS = ("có dấu", "không dấu", "viết tắt / teencode", "có dấu nhưng gõ sai")
WRITE_PROMPT = golden_and_training_paths.PROMPTS_DIR / "free_form_write_prompt.md"
LABEL_PROMPT_V4 = golden_and_training_paths.PROMPTS_DIR / "training_label_prompt.md"
# Quy ước bổ sung nối sau prompt gán nhãn — rỗng cho train / val (prompt_sha không đổi → cache cũ còn dùng được);
# 17_write_out_of_scope_samples đặt qua use_label_addendum.
label_addendum = ""
# T145 tách "ưu tiên lọc buổi sáng" khỏi câu tìm vé mới — trái quy ước 6 của training_label_prompt → thay bằng T146
FEW_SHOT_V4 = tuple("T146" if example == "T145" else example for example in build_golden_test_set.FEW_SHOT_IDS)
# (nhóm, chủ đề, bẫy, loại state, trọng số) — điểm yếu c0 + danh sách người dùng + nhóm chung
SPECS = [
    ("search_single", "tìm vé một chiều", "ngày viết bằng chữ hoặc 'mùng N tháng M'", None, 6),
    ("date", "tìm vé", "ngày chỉ nói 'ngày N', không nói tháng", None, 5),
    ("date", "tìm vé khứ hồi", "ngày về nói tương đối ('về sau đó vài hôm', 'ở chơi 4 ngày')", None, 4),
    ("search_passengers", "tìm vé cho cả nhà", "trẻ ở ranh giới tuổi (bé 2 tuổi, con 12 tuổi, bé 23 tháng, bé tròn 1 tuổi)", None, 7),
    ("search_passengers", "tìm vé có trẻ em", "có 1 trẻ chưa nói tuổi bên cạnh trẻ đã rõ tuổi", None, 4),
    ("search_single", "tìm vé", "chỉ muốn bay hãng X hoặc hãng Y (cả hai đều được)", None, 5),
    ("search_single", "tìm vé", "nói hướng 'ra Hà Nội', 'vào Sài Gòn', 'ra Đà Nẵng' thay cho tên điểm đến thông thường", None, 4),
    ("filter_sort", "lọc kết quả đang có", "khung giờ: sáng sớm / buổi trưa / đêm khuya / ban ngày", "search", 5),
    ("filter_sort", "lọc kết quả đang có", "giờ cụ thể: 'sau 8h tối', 'trước 9h sáng'", "search", 4),
    ("multi_turn_reset", "đổi hãng trên kết quả đang có (đang lọc 1 hãng)", "câu ngắn kiểu 'thôi đổi qua …'", "airline", 6),
    ("multi_turn_reset", "bỏ điều kiện đang lọc", "câu ngắn: 'hãng nào cũng được' hoặc 'nối chuyến cũng được'", "airline_nonstop", 5),
    ("multi_turn_delta", "thay đổi yêu cầu tìm vé", "thêm N người lớn nữa", "search", 5),
    ("multi_turn_delta", "đổi ngày bay", "so với ngày đang tìm: 'ngày hôm sau', 'lùi 2 ngày', 'sớm hơn 1 hôm'", "search", 5),
    ("multi_turn_delta", "đổi hạng ghế", "nói kiểu 'xem vé hạng …'", "search", 3),
    ("analyze", "nhờ tư vấn chọn chuyến", "'nên chọn chuyến nào … tốt nhất' (không phải yêu cầu sắp xếp)", "search", 6),
    ("analyze", "so sánh hai hãng", "'VN hay VJ thì dễ đổi vé / hành lý tốt / dịch vụ tốt hơn'", "search", 5),
    ("policy", "hỏi quy định / chính sách của hãng", "chủ đề: {policy}", None, 14),
    ("promo", "hỏi khuyến mãi", "'vé 0 đồng', mã giảm giá, săn vé rẻ theo chặng", None, 5),
    ("out_of_scope", "hỏi dịch vụ chatbot không hỗ trợ", "taxi / làm visa hộ / đổi tiền / thuê xe / khách sạn", None, 6),
    ("multi_intent_2", "2 yêu cầu trong 1 tin", "nối bằng 'và', 'với', 'tiện thể'; một vế là chính sách hoặc khuyến mãi", None, 8),
    ("multi_intent_3_4", "3–4 yêu cầu trong 1 tin", "tìm vé (có thể kèm lọc trong cùng vế) + chính sách / khuyến mãi / ngoài phạm vi", None, 8),
    ("vague", "muốn mua vé nhưng nói chung chung", "lời chào đi kèm yêu cầu mơ hồ", None, 3),
]


def main() -> None:
    dataset_utils.setup_console()
    load_dotenv(BACKEND / ".env")
    parser = argparse.ArgumentParser(description="Câu viết tự do + nhãn Gemini (chính) / Terra (đối chiếu) — gọi API thật")
    parser.add_argument("--split", choices=("train", "val"), required=True)
    parser.add_argument("--n", type=int, required=True)
    parser.add_argument("--limit", type=int, help="chỉ N mục đầu (chạy thử)")
    parser.add_argument("--budget", type=float, default=3.5, help="trần USD cho split này (tính cả lần trước)")
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    store = Store(args.split)
    specs = build_specs(args.split, args.n)[: args.limit or None]
    asyncio.run(run(specs, store, args.budget, args.concurrency))
    stats = judge_all(specs, store, args.split)
    print(f"{len(specs)} mục · khớp (nhận) {stats['agree']} · lệch (chờ duyệt, tạm nhãn Gemini) {stats['disagree']} · "
          f"bỏ {stats['dropped']} {dict(stats['drop_reasons'])} · chi phí {store.spent():.4f} / {args.budget} USD")
    print("chi tiết chi phí:", store.costs())


# ── lưu trữ + chi phí ────────────────────────────────────────────────────────────────────────────────────────

class BudgetExceeded(RuntimeError):
    pass


class Store:
    """Cache jsonl theo id cho từng khâu + nhật ký token (data/finetune/v4/free_{split}/)."""

    def __init__(self, split: str) -> None:
        self.dir = golden_and_training_paths.V4_DATA / f"free_{split}"
        self.split = split

    def path(self, name: str):
        return self.dir / f"{name}.jsonl"

    def latest(self, name: str) -> dict[str, dict]:
        return dataset_utils.latest_by_id(dataset_utils.read_jsonl(self.path(name)))

    def append(self, name: str, row: dict) -> None:
        dataset_utils.append_jsonl(self.path(name), row)

    def log_usage(self, stage: str, model: str, tokens_in: int, tokens_out: int, cached: int, items: int) -> None:
        self.append("usage", {"id": f"{stage}-{datetime.now().isoformat()}", "stage": stage, "model": model,
                              "in": tokens_in, "out": tokens_out, "cached": cached, "items": items})

    def costs(self) -> dict[str, float]:
        usage = dataset_utils.Usage()
        for row in dataset_utils.read_jsonl(self.path("usage")):
            usage.add(f"{row['stage']}:{row['model']}", row["in"], row["out"], row["cached"])
        prices = {key: (MODEL_PRICES | {GEMINI: build_golden_test_set.GEMINI_PRICE})[key.split(":")[1]] for key in usage.by_model}
        return usage.cost(prices) if usage.by_model else {"tổng": 0.0}

    def spent(self) -> float:
        return self.costs()["tổng"]


# ── 1. spec ──────────────────────────────────────────────────────────────────────────────────────────────────

def build_specs(split: str, total: int) -> list[dict]:
    """Chủ đề theo trọng số SPECS, kiểu gõ xoay vòng 4 kiểu, chủ đề chính sách xoay vòng 24 nhóm golden_v2."""
    base.R.seed(SEEDS[split])
    weights = [weight for *_, weight in SPECS]
    chosen = base.R.choices(SPECS, weights=weights, k=total)
    cycle = generate_scenario_samples.PolicyCycle()
    specs = []
    for index, (group, topic, trap, state_kind, _) in enumerate(chosen, 1):
        now = base.current_time()
        state, history = make_state(state_kind, now.date())
        if "{policy}" in trap:
            trap = trap.format(policy=cycle.next_group())
        specs.append({"id": f"{PREFIX[split]}{index:04d}", "group": group, "topic": topic, "trap": trap,
                      "typing": TYPINGS[index % len(TYPINGS)], "current_time": now.strftime("%Y-%m-%dT%H:%M:00+07:00"),
                      "current_filters": state, "chat_history": history})
    return specs


def make_state(kind: str | None, today) -> tuple[dict, list]:
    if kind is None:
        return {}, []
    if kind == "airline":
        return generate_scenario_samples.state_with(today, **{base.pick(list(label_rules.AIRLINE_FIELDS)): [base.pick(["VN", "VJ"])]})
    if kind == "airline_nonstop":
        return generate_scenario_samples.state_with(today, preferred_airlines=[base.pick(["VN", "VJ"])], non_stop=True)
    return base.state_after_search(today)


# ── 2–3. gọi API ─────────────────────────────────────────────────────────────────────────────────────────────

async def run(specs: list[dict], store: Store, budget: float, concurrency: int) -> None:
    client = build_golden_test_set.gemini_client()
    semaphore = asyncio.Semaphore(concurrency)
    try:
        await write_all(specs, store, client, budget, semaphore)
        await label_gemini_all(specs, store, client, budget, semaphore)
        await label_terra_all(specs, store, budget, semaphore)
    except BudgetExceeded as error:
        print(f"DỪNG: {error}")


def ensure_budget(store: Store, budget: float) -> None:
    if store.spent() >= budget:
        raise BudgetExceeded(f"đã tiêu {store.spent():.4f} ≥ trần {budget} USD")


def chunks(items: list, size: int) -> list[list]:
    return [items[start:start + size] for start in range(0, len(items), size)]


async def write_all(specs: list[dict], store: Store, client, budget: float, semaphore) -> None:
    system = WRITE_PROMPT.read_text(encoding="utf-8")
    version = build_golden_test_set.text_sha(system)

    async def write_batch(batch: list[dict], written: dict) -> None:
        payload = [{key: spec[key] for key in ("id", "topic", "trap", "typing", "current_time", "current_filters",
                                               "chat_history")} for spec in batch]
        async with semaphore:
            ensure_budget(store, budget)
            parsed, error = await call_gemini(client, system, payload, store, "write", WRITE_TEMPERATURE)
        items = build_golden_test_set.by_id(parsed)
        for spec in batch:
            store.append("written", written_row(spec, items.get(spec["id"]), error, written.get(spec["id"]), version))

    for attempt in range(MAX_ATTEMPTS):
        written = store.latest("written")
        pending = [spec for spec in specs if write_needed(written.get(spec["id"]), version)]
        if not pending:
            return
        print(f"[write] lượt {attempt + 1}: {len(pending)} mục")
        await asyncio.gather(*(write_batch(batch, written) for batch in chunks(pending, BATCH)))


def write_needed(row: dict | None, version: str) -> bool:
    """Chưa viết / viết bằng prompt cũ (sha khác) / lỗi mà chưa hết lượt."""
    if row is None or row.get("prompt_sha") != version:
        return True
    return not row["ok"] and row["attempt"] < MAX_ATTEMPTS


def written_row(spec: dict, item: dict | None, error: str | None, previous: dict | None, version: str) -> dict:
    same_prompt = previous is not None and previous.get("prompt_sha") == version
    row = {"id": spec["id"], "attempt": previous["attempt"] + 1 if same_prompt else 1, "model": GEMINI,
           "prompt_sha": version}
    if not item or not isinstance(item.get("user_message"), str):
        return {**row, "ok": False, "problem": error or "thiếu trong kết quả"}
    message, accented = item["user_message"].strip(), str(item.get("message_accented") or "").strip()
    if vietnamese_accents.has_mark(message):
        accented = message                      # câu có dấu: bản có dấu không dùng (như golden_v2)
    ok = bool(message) and build_golden_test_set.same_letters(message, accented)
    return {**row, "ok": ok, "problem": None if ok else "bỏ dấu message_accented ≠ user_message",
            "user_message": message, "message_accented": accented}


def label_prompt() -> tuple[str, str]:
    system = build_golden_test_set.label_system_prompt(LABEL_PROMPT_V4, FEW_SHOT_V4) + label_addendum
    return system, build_golden_test_set.text_sha(system)


def use_label_addendum(text: str) -> None:
    """Nối quy ước bổ sung vào prompt gán nhãn (cả nhãn Gemini lẫn Terra) cho lần chạy này."""
    global label_addendum
    label_addendum = text


async def label_gemini_all(specs: list[dict], store: Store, client, budget: float, semaphore) -> None:
    """Nhãn chính: lần đầu theo lô; lỗi kiểm → gán lại từng câu kèm lỗi lần trước, tối đa MAX_ATTEMPTS lần."""
    system, version = label_prompt()
    written = store.latest("written")
    ready = {spec["id"]: spec for spec in specs if (written.get(spec["id"]) or {}).get("ok")}

    async def label_batch(batch: list[dict], latest: dict) -> None:
        payload = [build_golden_test_set.label_input(spec, written[spec["id"]]["user_message"]) for spec in batch]
        extra = ""
        previous = latest.get(batch[0]["id"])
        if len(batch) == 1 and same_label(previous, written[batch[0]["id"]], version):
            extra = "\n\nLần gán trước của câu này bị lỗi kiểm tra: " + "; ".join(previous["errors"]) + \
                    "\nHãy gán lại đúng quy tắc."
        async with semaphore:
            ensure_budget(store, budget)
            parsed, error = await call_gemini(client, system, payload, store, "label_gemini", None, extra)
        items = build_golden_test_set.by_id(parsed)
        for spec in batch:
            store.append("label_gemini", gemini_label_row(spec, written[spec["id"]], items.get(spec["id"]), error,
                                                          latest.get(spec["id"]), version))

    for attempt in range(MAX_ATTEMPTS):
        latest = store.latest("label_gemini")
        pending = [spec for spec_id, spec in ready.items() if label_needed(latest.get(spec_id), written[spec_id], version)]
        if not pending:
            return
        print(f"[label_gemini] lượt {attempt + 1}: {len(pending)} mục")
        first = [spec for spec in pending if not same_label(latest.get(spec["id"]), written[spec["id"]], version)]
        retry = [spec for spec in pending if spec not in first]
        await asyncio.gather(*(label_batch(batch, latest) for batch in chunks(first, BATCH) + [[spec] for spec in retry]))


def same_label(row: dict | None, written: dict, version: str) -> bool:
    return row is not None and row.get("prompt_sha") == version and row.get("user_message") == written["user_message"]


def label_needed(row: dict | None, written: dict, version: str) -> bool:
    if not same_label(row, written, version):
        return True
    return not row["ok"] and row["attempt"] < MAX_ATTEMPTS


def gemini_label_row(spec: dict, written: dict, item: dict | None, error: str | None, previous: dict | None,
                     version: str) -> dict:
    attempt = previous["attempt"] + 1 if same_label(previous, written, version) else 1
    row = {"id": spec["id"], "attempt": attempt, "prompt_sha": version, "user_message": written["user_message"],
           "model": GEMINI}
    if not item or not isinstance(item.get("expected_output"), dict):
        return {**row, "ok": False, "errors": [error or "thiếu / sai JSON"]}
    errors = label_problems(spec, written, item["expected_output"])
    return {**row, "ok": not errors, "errors": errors, "expected_output": item["expected_output"]}


def label_problems(spec: dict, written: dict, expected_output: dict) -> list[str]:
    try:
        ExtractionOutput.model_validate(expected_output)
    except ValueError as error:
        return [f"sai schema: {str(error).splitlines()[0]}"]
    row = golden_row(spec, written, expected_output)
    problems = build_golden_test_set.label_errors(row)
    not_verbatim = [task["query_context"] for task in expected_output.get("tasks") or []
                    if task.get("query_context", "") not in written["user_message"]]
    if not_verbatim:
        problems.append(f"query_context không phải chuỗi con nguyên văn: {not_verbatim}")
    return problems


async def label_terra_all(specs: list[dict], store: Store, budget: float, semaphore) -> None:
    system, version = label_prompt()
    written = store.latest("written")
    done = store.latest("label_terra")
    pending = [spec for spec in specs if (written.get(spec["id"]) or {}).get("ok")
               and not same_label(done.get(spec["id"]), written[spec["id"]], version)]
    print(f"[label_terra] {len(pending)} mục")
    llm = llm_setup.openai_chat(TERRA, reasoning_effort=TERRA_EFFORT, timeout=300, max_retries=0)

    async def label_batch(batch: list[dict]) -> None:
        payload = [build_golden_test_set.label_input(spec, written[spec["id"]]["user_message"]) for spec in batch]
        messages = [("system", system), ("user", json.dumps(payload, ensure_ascii=False, indent=1))]
        async with semaphore:
            ensure_budget(store, budget)
            response = await dataset_utils.with_retry(lambda: llm.ainvoke(messages), "label_terra")
        meta = response.usage_metadata or {}
        store.log_usage("label_terra", TERRA, meta.get("input_tokens", 0), meta.get("output_tokens", 0),
                        (meta.get("input_token_details") or {}).get("cache_read", 0), len(batch))
        parsed, error = parse_array(response.content)
        items = build_golden_test_set.by_id(parsed)
        for spec in batch:
            item = items.get(spec["id"]) or {}
            store.append("label_terra", {"id": spec["id"], "user_message": written[spec["id"]]["user_message"],
                                         "prompt_sha": version, "expected_output": item.get("expected_output"),
                                         "error": None if item else error, "model": TERRA})

    await asyncio.gather(*(label_batch(batch) for batch in chunks(pending, BATCH)))


async def call_gemini(client, system: str, payload: list, store: Store, stage: str, temperature: float | None,
                      extra: str = ""):
    from google.genai import types as genai_types       # import tại chỗ: chỉ khâu gọi Gemini cần
    config = genai_types.GenerateContentConfig(
        system_instruction=system, response_mime_type="application/json", temperature=temperature,
        thinking_config=genai_types.ThinkingConfig(thinking_level=build_golden_test_set.GEMINI_THINKING))
    text = json.dumps(payload, ensure_ascii=False, indent=1) + extra
    response = await dataset_utils.with_retry(
        lambda: client.aio.models.generate_content(model=GEMINI, contents=text, config=config), stage)
    meta = response.usage_metadata
    store.log_usage(stage, GEMINI, meta.prompt_token_count or 0,
                    (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
                    meta.cached_content_token_count or 0, len(payload))
    return parse_array(response.text)


def parse_array(text) -> tuple[list | None, str | None]:
    if isinstance(text, list):                            # langchain trả danh sách khối nội dung với model suy luận
        text = "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in text)
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as error:
        return None, f"JSON lỗi: {error}"
    return (parsed, None) if isinstance(parsed, list) else (None, "JSON không phải mảng")


# ── 4. đối chiếu hai nhãn ────────────────────────────────────────────────────────────────────────────────────

def judge_all(specs: list[dict], store: Store, split: str) -> dict:
    _, version = label_prompt()
    written, by_gemini, by_terra = store.latest("written"), store.latest("label_gemini"), store.latest("label_terra")
    agree, disagree, dropped = [], [], []
    for spec in specs:
        write = written.get(spec["id"])
        gemini = by_gemini.get(spec["id"])
        if not (write and write["ok"]):
            dropped.append({"id": spec["id"], "reason": "viết lỗi"})
            continue
        # kiểm lại theo luật HIỆN TẠI (label_rules sửa sau lần gán — vd "bé tròn 1 tuổi" từng bị báo nhầm), không dùng cờ cũ
        errors = (label_problems(spec, write, gemini["expected_output"]) if gemini and gemini.get("expected_output")
                  else ["không có nhãn"])
        if not (gemini and same_label(gemini, write, version)) or errors:
            dropped.append({"id": spec["id"], "reason": "nhãn Gemini lỗi sau 3 lần", "errors": errors,
                            "user_message": write["user_message"]})
            continue
        row = golden_row(spec, write, gemini["expected_output"])
        terra = by_terra.get(spec["id"])
        differences = compare(row, (terra or {}).get("expected_output")) if terra and same_label(terra, write, version) \
            else ["chưa có nhãn Terra"]
        row["label_source"] = "gemini+terra khớp" if not differences else "gemini (Terra lệch — chờ duyệt)"
        (agree if not differences else disagree).append({"row": row, "terra": (terra or {}).get("expected_output"),
                                                         "differences": differences})
    store.dir.mkdir(parents=True, exist_ok=True)
    dataset_utils.write_json(store.dir / "accepted.json", [item["row"] for item in agree + disagree])
    dataset_utils.write_json(store.dir / "dropped.json", dropped)
    write_review(disagree, store.dir / REVIEW_FILE[split], split)
    stats = {"specs": len(specs), "agree": len(agree), "disagree": len(disagree), "dropped": len(dropped),
             "drop_reasons": Counter(item["reason"] for item in dropped),
             "difference_kinds": Counter(diff.split(":")[0] for item in disagree for diff in item["differences"])}
    dataset_utils.write_json(store.dir / "judge_stats.json", stats)
    return stats


def compare(row: dict, terra_output: dict | None) -> list[str]:
    """Chỗ khác giữa nhãn Gemini (row) và Terra: frame / state theo evaluate_extract_intent + query_context sau bỏ dấu."""
    if not terra_output:
        return ["Terra: thiếu / sai JSON"]
    try:
        terra = ExtractionOutput.model_validate(terra_output)
    except ValueError as error:
        return [f"Terra sai schema: {str(error).splitlines()[0]}"]
    sample = evaluate_extract_intent._sample(row)
    score = evaluate_extract_intent.score_sample(sample, evaluate_extract_intent.Prediction(parsed=terra))
    differences = []
    if not score.frame_em or not score.state_em:
        gold_items = [sorted(evaluate_extract_intent._entity_items(task, sample.today)) for task in sample.expected.tasks]
        terra_items = [sorted(evaluate_extract_intent._entity_items(task, sample.today)) for task in terra.tasks]
        gold_intents = [task.intent.value if hasattr(task.intent, "value") else task.intent for task in sample.expected.tasks]
        terra_intents = [task.intent.value if hasattr(task.intent, "value") else task.intent for task in terra.tasks]
        if gold_intents != terra_intents:
            differences.append(f"intent: {gold_intents} ↔ {terra_intents}")
        for index, (left, right) in enumerate(zip(gold_items, terra_items)):
            if left != right:
                only_gemini = [item for item in left if item not in right]
                only_terra = [item for item in right if item not in left]
                differences.append(f"entity task {index + 1}: Gemini {only_gemini} ↔ Terra {only_terra}")
        if not differences:
            differences.append("frame / state khác")
    gold_contexts = [words(task["query_context"]) for task in row["expected_output"]["tasks"]]
    terra_contexts = [words(task.query_context) for task in terra.tasks]
    if not differences and gold_contexts != terra_contexts:
        differences.append(f"query_context: {[' '.join(c) for c in gold_contexts]} ↔ {[' '.join(c) for c in terra_contexts]}")
    return differences


def golden_row(spec: dict, write: dict, expected_output: dict) -> dict:
    cell = {key: spec[key] for key in ("id", "group", "current_time", "current_filters", "chat_history")}
    cell.update({"noisy": spec["typing"] != "có dấu", "typing": spec["typing"], "topic": spec["topic"], "trap": spec["trap"]})
    return build_golden_test_set.golden_row(cell, write["user_message"], write["message_accented"], expected_output)


def words(text: str) -> list[str]:
    return re.sub(r"[^\w\s/]", " ", vietnamese_accents.fold(text)).split()


def write_review(disagree: list[dict], path, split: str) -> None:
    lines = [f"# Duyệt {'train B' if split == 'train' else 'val tự do'} — nhãn Gemini ↔ Terra lệch", "",
             f"{len(disagree)} câu. KHÔNG bỏ: đang tạm dùng nhãn Gemini (đã qua rules_v4 + check_test + query_context "
             "nguyên văn). Mỗi câu: chọn Gemini / Terra / sửa khác.", ""]
    for item in disagree:
        row = item["row"]
        lines += [f"## {row['id']} · {row['group']} · {row['typing']}", f"- chủ đề / bẫy: {row['topic']} / {row['trap']}",
                  f"- câu: {row['user_message']}"]
        if row["current_filters"]:
            lines.append(f"- state: `{json.dumps(row['current_filters'], ensure_ascii=False)}`")
        lines += [f"- Gemini: `{json.dumps(row['expected_output']['tasks'], ensure_ascii=False)}`",
                  f"- Terra: `{json.dumps((item['terra'] or {}).get('tasks'), ensure_ascii=False)}`"]
        lines += [f"- khác: {difference}" for difference in item["differences"]]
        lines += ["- [ ] Gemini · [ ] Terra · [ ] sửa khác: ", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
