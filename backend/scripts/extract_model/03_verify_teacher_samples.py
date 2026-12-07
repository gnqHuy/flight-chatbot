"""
scripts/extract_model/03_verify_teacher_samples.py — bước 3 của dữ liệu finetune extract_intent: kiểm câu teacher viết có đúng kịch bản không.

  scenarios.py (kịch bản + nhãn) → 02_generate_gemini_batches.py (teacher viết câu: realized.jsonl) → verify.py → build.py

Đọc data/finetune/1_scenarios/scenarios.jsonl + data/finetune/2_gemini/realized.jsonl ({id, user_message, spans}). Ghi (nối thêm)
data/finetune/3_verified/verified.jsonl (đường dẫn: paths.py): mọi
trường của kịch bản + user_message + expected_output (query_context = span, theo thứ tự task) + verified + reason.
Không ghi DB. GỌI OPENAI (JUDGE_MODEL trong .env, mặc định ở core/config.py) cho mẫu đã qua luật.

  python -m scripts.extract_model.03_verify_teacher_samples                    # chấm hết mẫu chưa chấm
  python -m scripts.extract_model.03_verify_teacher_samples --limit 20         # thử 20 mẫu
  python -m scripts.extract_model.03_verify_teacher_samples --rules-only       # chỉ chạy luật, KHÔNG gọi API, không ghi file
  python -m scripts.extract_model.03_verify_teacher_samples --stats            # chỉ in thống kê verified.jsonl hiện có
  python -m scripts.extract_model.03_verify_teacher_samples --fresh            # chấm lại từ đầu (verified.jsonl cũ → data/finetune/archive/)

Kiểm theo thứ tự, sai ở bước nào thì dừng ở bước đó (luật sai → không tốn lượt judge):
  a) số spans == số task; mỗi span là chuỗi con của user_message, các span đúng thứ tự xuất hiện;
  b) nhãn ngày dd/mm[/yyyy] → câu chứa đủ số ngày và số tháng đó; nhãn reset departure_date → câu không có dạng dd/mm;
  c) judge chấm theo KỊCH BẢN (không theo nhãn): system = JUDGE_PROMPT, user = JSON {style, context, parts, user_message,
     spans} — style / context / parts đúng như teacher đã nhận (02_generate_gemini_batches.compact), KHÔNG gửi expected_output;
     temperature 0, response_format json_object → {"ok", "reason"}.
Chạy lại được: bỏ qua id đã có trong verified.jsonl. Mẫu judge lỗi (hết lượt thử) KHÔNG ghi → lần sau chấm lại.
Hết credit OpenAI (429 insufficient_quota / "no credits") → huỷ mọi task còn lại, giữ các dòng đã ghi, thoát mã 1;
429 vượt tốc độ thì thử lại như lỗi thường.
"""
import importlib
import argparse
import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import openai
from openai import AsyncOpenAI

from app.core.config import JUDGE_MODEL, OPENAI_API_KEY
from scripts.extract_model import paths
generate_gemini_batches = importlib.import_module("scripts.extract_model.02_generate_gemini_batches")
from scripts.extract_model.prompts.teacher_prompts import JUDGE_PROMPT

SCENARIOS_PATH = paths.SCENARIOS
REALIZED_PATH = paths.REALIZED
VERIFIED_PATH = paths.VERIFIED
ARCHIVE_DIR = paths.ARCHIVE_DIR

DEFAULT_CONCURRENCY = 5
JUDGE_RETRIES = 2                 # thử lại khi lỗi mạng / JSON hỏng → tối đa 1 + 2 lượt gọi
JUDGE_TIMEOUT_SECONDS = 60
RETRY_DELAY_SECONDS = 2
# 429 hết tiền: thử lại không bao giờ được → dừng cả lượt (429 vượt tốc độ thì vẫn thử lại như thường)
OUT_OF_CREDIT_CODE = "insufficient_quota"
OUT_OF_CREDIT_TEXT = "no credits"
TOP_REASONS = 10
REASON_MAX_CHARS = 120            # lý do của judge viết tự do → cắt ngắn khi gộp đếm
RULE_PREFIX = "rule: "            # lý do loại do luật (a, b) — tách với lý do của judge khi thống kê

DATE_FIELDS = ("departure_date", "return_date")
DAY_MONTH_LABEL = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/\d{4})?$")
# "25/11", "05 / 12" — chỉ dấu "/": "12-17h" là khung giờ, không phải ngày; "ngày 5 tháng 3" không tính (judge bắt)
DAY_MONTH_IN_TEXT = re.compile(r"(?<!\d)\d{1,2}\s*/\s*\d{1,2}(?!\d)")
NUMBER_IN_TEXT = re.compile(r"\d+")


class QuotaExhausted(Exception):
    """Hết credit OpenAI — dừng cả lượt chạy. args[0] (nếu có) = số mẫu đã ghi."""


@dataclass
class Candidate:
    scenario: dict
    user_message: str
    spans: list[str]


@dataclass
class Verdict:
    verified: bool
    reason: str


def main() -> None:
    args = _parse_args()
    if args.stats:
        print(stats_text(_read_jsonl(VERIFIED_PATH)))
        return
    if args.rules_only:      # không ghi gì → --fresh chỉ có nghĩa "xét cả id đã chấm", không đổi tên file
        candidates = load_candidates(args.ids, args.limit, skip_done=not args.fresh)
        print(f"{len(candidates)} mẫu")
        rows = [to_row(candidate, rule_verdict(candidate) or Verdict(True, "")) for candidate in candidates]
        print(stats_text(rows, title="Chỉ luật a, b (chưa judge, không ghi file)"))
        return
    _check_judge_prompt()    # trước --fresh: prompt cũ thì dừng khi verified.jsonl còn nguyên
    if args.fresh:
        _archive_verified()
    candidates = load_candidates(args.ids, args.limit)
    print(f"{len(candidates)} mẫu chưa chấm (đã bỏ id có trong {VERIFIED_PATH.name})")
    try:
        written, failed = asyncio.run(verify_all(candidates, args.concurrency))
    except QuotaExhausted as stop:
        print(f"Hết credit OpenAI – đã lưu {stop.args[0]} mẫu, chạy lại (không --fresh) để chấm tiếp")
        sys.exit(1)
    print(f"Đã ghi {written} mẫu → {VERIFIED_PATH}; judge lỗi {failed} mẫu (chạy lại để chấm tiếp)")
    print(stats_text(_read_jsonl(VERIFIED_PATH)))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kiểm câu teacher viết đúng kịch bản (luật + judge OpenAI)")
    parser.add_argument("--limit", type=int, help="chỉ chấm N mẫu đầu (chưa chấm)")
    parser.add_argument("--ids", nargs="*", help="chỉ chấm các id này")
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--rules-only", action="store_true", help="chỉ chạy luật a, b — không gọi API, không ghi")
    parser.add_argument("--stats", action="store_true", help="chỉ in thống kê verified.jsonl")
    parser.add_argument("--fresh", action="store_true",
                        help="chuyển verified.jsonl hiện có vào data/finetune/archive/ và chấm lại từ đầu")
    return parser.parse_args()


def _archive_verified() -> None:
    """--fresh: chuyển vào data/finetune/archive/ thay vì xoá — kết quả judge cũ tốn token, giữ lại để so / khôi phục (tự xoá tay khi không cần)."""
    if not VERIFIED_PATH.exists():
        return
    backup = paths.ensure_dir(ARCHIVE_DIR) / f"verified.{datetime.now():%Y%m%d_%H%M%S}.bak.jsonl"
    VERIFIED_PATH.rename(backup)
    print(f"--fresh: {VERIFIED_PATH.name} → {backup}, chấm lại từ đầu")


def _check_judge_prompt() -> None:
    """Judge mới chấm theo parts / hints; JUDGE_PROMPT cũ (chấm theo NHÃN) mà gặp input này sẽ chấm sai hàng loạt."""
    if "hints" not in JUDGE_PROMPT:
        raise SystemExit("JUDGE_PROMPT trong teacher_prompts.py vẫn là bản chấm theo nhãn (không nhắc 'hints') — "
                         "lưu bản mới rồi chạy lại.")


# ── dữ liệu ───────────────────────────────────────────────────────────────────────────────────────────────────────

def load_candidates(ids: list[str] | None = None, limit: int | None = None,
                    skip_done: bool = True) -> list[Candidate]:
    """Kịch bản đã có câu (realized) và (skip_done) chưa có trong verified.jsonl, theo thứ tự scenarios.jsonl."""
    scenarios = _read_jsonl(SCENARIOS_PATH)
    # 02_generate_gemini_batches merge NỐI THÊM → 1 id có thể có nhiều dòng; lấy dòng cuối (lần dán lại mới nhất)
    realized = {row["id"]: row for row in _read_jsonl(REALIZED_PATH)}
    done = {row["id"] for row in _read_jsonl(VERIFIED_PATH)} if skip_done else set()
    wanted = set(ids) if ids else None
    candidates = []
    for scenario in scenarios:
        sid = scenario["id"]
        if sid in done or sid not in realized or (wanted is not None and sid not in wanted):
            continue
        realized_row = realized[sid]
        candidates.append(Candidate(scenario, realized_row["user_message"], list(realized_row.get("spans") or [])))
    return candidates[:limit] if limit else candidates


def to_row(candidate: Candidate, verdict: Verdict) -> dict:
    """Dòng verified.jsonl: kịch bản + câu + expected_output có query_context (thứ tự khoá như ví dụ trong prompt)."""
    row = dict(candidate.scenario)
    row["user_message"] = candidate.user_message
    row["expected_output"] = {"tasks": _tasks_with_context(candidate)}
    row["verified"] = verdict.verified
    row["reason"] = verdict.reason
    return row


def _tasks_with_context(candidate: Candidate) -> list[dict]:
    tasks = []
    for index, task in enumerate(candidate.scenario["expected_output"]["tasks"]):
        span = candidate.spans[index] if index < len(candidate.spans) else ""
        labeled = {"intent": task["intent"], "query_context": span}
        if task.get("entities"):
            labeled["entities"] = task["entities"]
        tasks.append(labeled)
    return tasks


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


# ── a, b: luật ────────────────────────────────────────────────────────────────────────────────────────────────────

def rule_verdict(candidate: Candidate) -> Verdict | None:
    """None = qua luật; Verdict(False, …) = loại, không cần judge."""
    reason = _span_problem(candidate) or _date_problem(candidate)
    return Verdict(False, RULE_PREFIX + reason) if reason else None


def _span_problem(candidate: Candidate) -> str | None:
    task_count = len(candidate.scenario["expected_output"]["tasks"])
    if len(candidate.spans) != task_count:
        return f"số spans ({len(candidate.spans)}) khác số task ({task_count})"
    cursor = 0
    for span in candidate.spans:
        if not span or span not in candidate.user_message:
            return "span không phải chuỗi con của user_message"
        position = candidate.user_message.find(span, cursor)
        if position < 0:
            return "spans sai thứ tự"
        cursor = position + len(span)
    return None


def _date_problem(candidate: Candidate) -> str | None:
    numbers = {int(number) for number in NUMBER_IN_TEXT.findall(candidate.user_message)}
    for task in candidate.scenario["expected_output"]["tasks"]:
        entities = task.get("entities") or {}
        for field in DATE_FIELDS:
            match = DAY_MONTH_LABEL.match(str(entities.get(field, "")))
            if match and not {int(match.group(1)), int(match.group(2))} <= numbers:
                return f"{field} {match.group(0)}: câu thiếu số ngày / tháng"
        if "departure_date" in (entities.get("reset_params") or []) and DAY_MONTH_IN_TEXT.search(candidate.user_message):
            return "reset departure_date nhưng câu có ngày dạng dd/mm"
    return None


# ── c: judge ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def verify_all(candidates: list[Candidate], concurrency: int) -> tuple[int, int]:
    """Luật → judge; ghi từng dòng ngay khi xong (dừng giữa chừng không mất kết quả). → (số dòng ghi, số judge lỗi).
    Hết credit (QuotaExhausted) → huỷ mọi task còn lại rồi raise QuotaExhausted(số dòng đã ghi)."""
    client = AsyncOpenAI(api_key=OPENAI_API_KEY, timeout=JUDGE_TIMEOUT_SECONDS, max_retries=0)
    semaphore = asyncio.Semaphore(max(1, concurrency))
    counts = Counter()
    paths.ensure_parent(VERIFIED_PATH)
    out_of_credit = False
    credit_gone = asyncio.Event()
    with VERIFIED_PATH.open("a", encoding="utf-8") as output:

        async def handle(candidate: Candidate) -> None:
            verdict = rule_verdict(candidate)
            if verdict is None:
                async with semaphore:
                    # task chờ chỗ được vào ngay lúc task khác vừa hết credit (trước khi TaskGroup kịp huỷ) → không gọi
                    if credit_gone.is_set():
                        return
                    try:
                        verdict = await judge(client, candidate)
                    except QuotaExhausted:
                        credit_gone.set()
                        raise
            if verdict is None:
                counts["failed"] += 1
                return
            output.write(json.dumps(to_row(candidate, verdict), ensure_ascii=False) + "\n")
            output.flush()
            counts["written"] += 1
            if counts["written"] % 50 == 0:
                print(f"  … {counts['written']}/{len(candidates)}")

        # TaskGroup: 1 task raise → huỷ các task còn lại (đang chờ semaphore / đang gọi API). Ghi file là đoạn đồng bộ
        # sau await → task bị huỷ không để lại dòng ghi dở; mẫu bị huỷ chưa ghi → lần chạy sau chấm lại
        try:
            async with asyncio.TaskGroup() as group:
                for candidate in candidates:
                    group.create_task(handle(candidate))
        except* QuotaExhausted:
            out_of_credit = True
    if out_of_credit:
        raise QuotaExhausted(counts["written"])
    return counts["written"], counts["failed"]


async def judge(client: AsyncOpenAI, candidate: Candidate) -> Verdict | None:
    """None = hết lượt thử vẫn lỗi (không ghi, lần chạy sau chấm lại)."""
    messages = [{"role": "system", "content": JUDGE_PROMPT},
                {"role": "user", "content": judge_input(candidate)}]
    for attempt in range(1 + JUDGE_RETRIES):
        try:
            response = await client.chat.completions.create(
                model=JUDGE_MODEL, messages=messages, temperature=0, response_format={"type": "json_object"})
            return parse_judge_reply(response.choices[0].message.content)
        except Exception as error:  # noqa: BLE001 — lỗi mạng / 429 tạm thời / JSON hỏng đều thử lại
            if is_out_of_credit(error):
                raise QuotaExhausted() from error
            if attempt == JUDGE_RETRIES:
                print(f"  judge lỗi {candidate.scenario['id']}: {type(error).__name__}: {str(error)[:120]}")
                return None
            await asyncio.sleep(RETRY_DELAY_SECONDS * (attempt + 1))
    return None


def is_out_of_credit(error: Exception) -> bool:
    """429 do hết tiền (thử lại vô ích) — khác 429 do vượt tốc độ (thử lại được)."""
    if not isinstance(error, openai.RateLimitError):
        return False
    return error.code == OUT_OF_CREDIT_CODE or OUT_OF_CREDIT_TEXT in str(error.message).lower()


def judge_input(candidate: Candidate) -> str:
    """Kịch bản đúng như teacher đã nhận (02_generate_gemini_batches.compact: style, parts, context nếu có state) + câu đã viết.
    Không gửi expected_output: judge so câu với kịch bản, nhãn do code sinh từ kịch bản nên đúng sẵn."""
    brief = generate_gemini_batches.compact(candidate.scenario)
    payload = {"style": brief["style"]}
    if "context" in brief:
        payload["context"] = brief["context"]
    payload.update(parts=brief["parts"], user_message=candidate.user_message, spans=candidate.spans)
    return json.dumps(payload, ensure_ascii=False)


def parse_judge_reply(content: str | None) -> Verdict:
    reply = json.loads(content or "")
    if not isinstance(reply.get("ok"), bool):
        raise ValueError(f"judge trả thiếu 'ok' kiểu bool: {str(content)[:80]}")
    reason = str(reply.get("reason") or "").strip()
    return Verdict(reply["ok"], "" if reply["ok"] else reason or "judge: không ghi lý do")


# ── thống kê ──────────────────────────────────────────────────────────────────────────────────────────────────────

def stats_text(rows: list[dict], title: str = "Thống kê verified.jsonl") -> str:
    by_group: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        by_group[row["group"]].append(bool(row["verified"]))
    lines = [f"\n{title}", f"{'group':<20}{'n':>6}{'loại':>7}{'tỉ lệ loại':>12}"]
    for group, flags in sorted(by_group.items()):
        rejected = flags.count(False)
        lines.append(f"{group:<20}{len(flags):>6}{rejected:>7}{_percent(rejected, len(flags)):>12}")
    total_rejected = sum(not row["verified"] for row in rows)
    lines.append(f"{'TỔNG':<20}{len(rows):>6}{total_rejected:>7}{_percent(total_rejected, len(rows)):>12}")
    reasons = Counter(_reason_key(row["reason"]) for row in rows if not row["verified"])
    lines.append(f"\n{TOP_REASONS} lý do loại phổ biến:")
    lines.extend(f"{count:>5}  {reason}" for reason, count in reasons.most_common(TOP_REASONS))
    return "\n".join(lines)


def _reason_key(reason: str) -> str:
    """Gộp lý do gần giống: chữ thường, gom khoảng trắng; số trong lý do luật (số spans / ngày) thay bằng N."""
    key = " ".join(reason.lower().split())[:REASON_MAX_CHARS]
    return NUMBER_IN_TEXT.sub("N", key) if key.startswith(RULE_PREFIX) else key


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


if __name__ == "__main__":
    main()
