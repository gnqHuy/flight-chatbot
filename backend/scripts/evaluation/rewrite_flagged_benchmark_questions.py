"""
scripts/evaluation/rewrite_flagged_benchmark_questions.py — BƯỚC 2.2b rag_eval_v2: gắn cờ lại 537 câu theo tiêu chí overlap mới, viết lại các câu
còn cờ + TOÀN BỘ câu sai_chinh_ta (A, B) bằng gpt-5.6-terra, rồi dựng lại mẫu duyệt / danh sách sửa tay / báo cáo.

    python -m scripts.evaluation.rewrite_flagged_benchmark_questions reflag   # CHỈ tính cờ mới + ước chi phí chạy lại (không gọi API)
    python -m scripts.evaluation.rewrite_flagged_benchmark_questions rerun    # GỌI OPENAI (RERUN_MODEL) nếu ước tính < MAX_AUTO_COST_USD

Tiêu chí cờ (người dùng 30/11/2026): overlap từ đơn > 0,7 HOẶC overlap bigram > 0,5 — sau cùng chuẩn hoá (bỏ dấu, chữ
thường, bỏ tên hãng / sản phẩm, bỏ từ dừng; bigram = 2 từ liên tiếp còn lại); sai kiểu dấu; A / B thiếu hãng, C nêu đúng
1 hãng; biến thể B gần trùng nhau. sai_chinh_ta: model trả {question, ban_dung}; code kiểm (a) khác nhau 1–3 từ, (b) bỏ
dấu gần như giống hệt (chỉ sai dấu / gõ nhầm), (c) ban_dung qua kiểm như câu co_dau. Sai → gọi lại tối đa 2 lần.
LLM chỉ thấy câu gốc, tên hãng, kiểu viết (+ biến thể khác của cùng câu B để tránh trùng) — không thấy câu trả lời / chunk.
Đọc: rag_eval_v2_draft.jsonl, rag_eval_v2_plan.json. Ghi: rag_eval_v2_draft.jsonl (cập nhật), review_sample.md (seed 43),
needs_manual.md, rewrite_report.md, rewrite_usage.json.
"""
import argparse
import asyncio
import difflib
import json
import random
import statistics
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel

from scripts.evaluation import build_retrieval_benchmark as base

RERUN_MODEL = "gpt-5.6-terra"        # người dùng chọn 30/11/2026 cho câu còn cờ + mọi câu sai_chinh_ta
RERUN_EFFORT = "none"                # mức thấp nhất gpt-5.6-terra nhận ("minimal" bị từ chối — core/llm_models, 27/11/2026)
FIRST_MODEL = base.REWRITE_MODEL
# lượt đầu (gpt-5.6-luna, 30/11/2026) — số liệu lấy từ rewrite_report.md của lượt đó (run_rewrite chưa ghi file usage)
FIRST_RUN_USAGE = {"model": FIRST_MODEL, "step": "viết lại lần đầu", "calls": 97, "tokens_in": 160562,
                   "tokens_out": 38010}
USAGE_FILE = base.OUT_DIR / "rewrite_usage.json"
DRAFT = base.OUT_DIR / "rag_eval_v2_draft.jsonl"

WORD_OVERLAP_MAX = 0.7
BIGRAM_OVERLAP_MAX = 0.5
TYPO_MIN_WORDS, TYPO_MAX_WORDS = 1, 3        # câu sai chính tả khác bản đúng 1–3 từ
TYPO_FOLD_SIMILAR = 0.9                      # bỏ dấu 2 bản giống ≥ 0,9 → chỉ sai dấu / gõ nhầm, không đổi từ
MAX_AUTO_COST_USD = 1.0                      # người dùng: ước tính < $1 → chạy không cần hỏi
RETRY_SHARE_ESTIMATE = 0.6                   # ước ~60 % mục phải gọi lại (sai_chinh_ta có 3 điều kiện)
OUTPUT_TOKENS_PER_ITEM = 70                  # câu + bản đúng + vỏ JSON
REVIEW_SEED = 43
HISTOGRAM_BINS = 10

PROBLEM_TEXT = {**base.PROBLEM_TEXT,
                "overlap_tu": "trùng quá nhiều từ với câu gốc (> 70 %)",
                "overlap_bigram": "lặp lại nhiều cụm 2 từ của câu gốc (> 50 %), hãy đổi cách diễn đạt",
                "typo_so_tu": "câu sai chính tả phải khác bản đúng 1–3 từ",
                "typo_doi_tu": "câu sai chính tả chỉ được sai dấu / gõ nhầm, không đổi từ so với bản đúng",
                "ban_dung_loi": "bản đúng chưa đạt yêu cầu như câu co_dau (dấu / hãng / trùng từ câu gốc)"}
SAI_CHINH_TA_RULE = ('Kiểu sai_chinh_ta: trả 2 trường — "question": câu có 1–3 lỗi nhẹ tự nhiên (gõ nhầm 1 chữ cái, sai dấu '
                     'thanh, thiếu dấu một chữ), "ban_dung": ĐÚNG câu đó viết đúng chính tả. Hai bản chỉ khác ở các lỗi '
                     "đó, không đổi từ ngữ. Kiểu khác: chỉ trả \"question\", \"ban_dung\" để rỗng.")
OUTPUT_RULE = 'Chỉ trả về JSON đúng schema: {"items": [{"id": "...", "question": "...", "ban_dung": "..."}]}.'


class RerunItem(BaseModel):
    id: str
    question: str
    ban_dung: str = ""


class RerunBatch(BaseModel):
    items: list[RerunItem]


@dataclass
class Usage:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    parse_errors: int = 0

    def cost(self) -> float:
        from app.core import llm_models
        return llm_models.cost_usd(RERUN_MODEL, self.tokens_in, self.tokens_out)


@dataclass
class RerunState:
    row: dict
    siblings: list[dict]                     # biến thể khác của cùng câu B (tránh trùng)
    attempts: int = 0
    passed: bool = False
    previous: str = ""
    problems: list[str] = field(default_factory=list)


def main() -> None:
    args = argparse.ArgumentParser(description="rag_eval_v2 bước 2.2b: gắn cờ lại + viết lại bằng terra")
    args.add_argument("command", choices=("reflag", "rerun"))
    command = args.parse_args().command
    rows = [json.loads(line) for line in DRAFT.open(encoding="utf-8")]
    before = sum(row["needs_manual"] for row in rows)
    reflag(rows)
    after = sum(row["needs_manual"] for row in rows)
    targets = rerun_targets(rows)
    estimate = estimate_cost(rows, targets)
    print(f"cờ cũ {before} → cờ mới {after} (gỡ {before - after}); chạy lại {len(targets)} câu "
          f"({Counter(target_reason(row) for row in targets)}); ước tính ${estimate['cost_usd']:.4f}")
    if command == "reflag":
        return
    if estimate["cost_usd"] >= MAX_AUTO_COST_USD:
        raise SystemExit(f"Ước tính ${estimate['cost_usd']:.2f} ≥ ${MAX_AUTO_COST_USD} — dừng, hỏi người dùng")
    stats = {"flag_before": before, "flag_after_reflag": after, "targets": len(targets),
             "target_reasons": dict(Counter(target_reason(row) for row in targets)), "estimate": estimate}
    usage = asyncio.run(rerun(rows, targets))
    reflag(rows)
    stats["flag_final"] = sum(row["needs_manual"] for row in rows)
    write_outputs(rows, stats, usage)
    print(f"Xong: còn cờ {stats['flag_final']}; terra {usage.calls} lần gọi, ${usage.cost():.4f}")


# ── 1. gắn cờ theo tiêu chí mới ──────────────────────────────────────────────────────────────────────────────

def content_tokens(text: str) -> list[str]:
    """Như base.content_words nhưng giữ THỨ TỰ (để lấy bigram): bỏ số mục, tên hãng / sản phẩm, bỏ dấu, từ dừng."""
    text = base.AIRLINE_WORDS.sub(" ", base.strip_numbering(unicodedata.normalize("NFC", text).lower()))
    stop = {base.fold(word) for word in base.STOPWORDS}
    return [word for word in base.WORD.findall(base.fold(text)) if word not in stop and len(word) > 1]


def bigrams(tokens: list[str]) -> set[tuple[str, str]]:
    return set(zip(tokens, tokens[1:]))


def word_overlap(question: str, originals: list[str]) -> float:
    words = set(content_tokens(question))
    if not words:
        return 0.0
    return max(len(words & set(content_tokens(original))) / len(words) for original in originals)


def bigram_overlap(question: str, originals: list[str]) -> float:
    pairs = bigrams(content_tokens(question))
    if not pairs:
        return 0.0
    return max(len(pairs & bigrams(content_tokens(original))) / len(pairs) for original in originals)


def reflag(rows: list[dict]) -> None:
    """Tính lại overlap + cờ cho mọi câu (giữ nguyên câu); B: kiểm biến thể gần trùng trong cùng câu gốc."""
    for row in rows:
        row["overlap_word"] = round(word_overlap(row["question"], row["faq_questions"]), 3)
        row["overlap_bigram"] = round(bigram_overlap(row["question"], row["faq_questions"]), 3)
        row["heading_overlap"] = row["overlap_word"]
        row["manual_reasons"] = question_problems(row, row["question"], row["style"], row.get("ban_dung"))
    for siblings in b_groups(rows).values():
        for later in range(1, len(siblings)):
            for earlier in range(later):
                if too_similar(siblings[earlier]["question"], siblings[later]["question"]):
                    siblings[later]["manual_reasons"] = sorted(set(siblings[later]["manual_reasons"]) | {"trung_bien_the"})
    for row in rows:
        row["needs_manual"] = bool(row["manual_reasons"])


def question_problems(row: dict, question: str, style: str, correct: str | None) -> list[str]:
    """Lỗi của 1 câu theo tiêu chí mới. sai_chinh_ta có bản đúng → kiểm (a) (b) (c); chưa có (lượt luna) → chỉ kiểm dấu."""
    if not question.strip():
        return ["rong"]
    problems = []
    checked = correct if (style == "sai_chinh_ta" and correct) else question
    problems += overlap_problems(row, checked)
    if style in ("co_dau", "sai_chinh_ta") and not base.has_diacritics(question):
        problems.append("co_dau_thieu_dau")
    if style == "khong_dau" and base.has_diacritics(question):
        problems.append("khong_dau_con_dau")
    problems += airline_problems(row, checked)
    if style == "sai_chinh_ta" and correct:
        problems += typo_problems(question, correct)
    return sorted(set(problems))


def overlap_problems(row: dict, question: str) -> list[str]:
    if row["part"] == "D":                           # câu D do Claude soạn, không có chunk đáp án → không kiểm overlap
        return []
    problems = []
    if word_overlap(question, row["faq_questions"]) > WORD_OVERLAP_MAX:
        problems.append("overlap_tu")
    if bigram_overlap(question, row["faq_questions"]) > BIGRAM_OVERLAP_MAX:
        problems.append("overlap_bigram")
    return problems


def airline_problems(row: dict, question: str) -> list[str]:
    mentioned = base.mentioned_airlines(question)
    if row["part"] in ("A", "B") and row["airlines"][0] not in mentioned:
        return ["thieu_hang"]
    if row["part"] == "C" and len(mentioned) == 1:
        return ["c_neu_mot_hang"]
    return []


def typo_problems(question: str, correct: str) -> list[str]:
    """(a) khác bản đúng 1–3 từ; (b) bỏ dấu 2 bản giống ≥ 0,9 (chỉ sai dấu / gõ nhầm, không đổi từ); (c) bản đúng có dấu."""
    problems = []
    if not TYPO_MIN_WORDS <= differing_words(question, correct) <= TYPO_MAX_WORDS:
        problems.append("typo_so_tu")
    if base.similarity(base.fold(question), base.fold(correct)) < TYPO_FOLD_SIMILAR:
        problems.append("typo_doi_tu")
    if not base.has_diacritics(correct):
        problems.append("ban_dung_loi")
    return problems


def differing_words(left: str, right: str) -> int:
    left_words = base.WORD.findall(unicodedata.normalize("NFC", left).lower())
    right_words = base.WORD.findall(unicodedata.normalize("NFC", right).lower())
    matcher = difflib.SequenceMatcher(None, left_words, right_words, autojunk=False)
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal")


def too_similar(left: str, right: str) -> bool:
    return base.similarity(base.fold(left), base.fold(right)) >= base.VARIANT_SIMILAR


def b_groups(rows: list[dict]) -> dict[str, list[dict]]:
    groups = defaultdict(list)
    for row in rows:
        if row["part"] == "B":
            groups[row["id"].rsplit("-", 1)[0]].append(row)
    return {key: sorted(items, key=lambda item: item["id"]) for key, items in groups.items()}


def rerun_targets(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row["needs_manual"] or (row["style"] == "sai_chinh_ta" and row["part"] in "AB")]


def target_reason(row: dict) -> str:
    return "còn cờ" if row["needs_manual"] else "sai_chinh_ta (không cờ)"


# ── 2. viết lại bằng terra ───────────────────────────────────────────────────────────────────────────────────

def system_prompt(part: str) -> str:
    """Prompt lượt đầu (gồm 3 thay đổi đã duyệt) + luật 2 trường của sai_chinh_ta; dòng schema thay cho bản 1 trường."""
    prompt = base.system_prompt(part)
    schema_start = prompt.index("Chỉ trả về JSON")
    return prompt[:schema_start] + SAI_CHINH_TA_RULE + "\n" + OUTPUT_RULE


def user_prompt(states: list[RerunState]) -> str:
    lines = ["Mỗi mục viết 1 câu theo đúng kiểu được giao.", ""]
    for state in states:
        row = state.row
        item = {"id": row["id"], "hang": " / ".join(base.AIRLINE_NAMES.get(code, code) for code in row["airlines"])}
        if row["part"] == "C":
            item["cau_goc_vietjet"], item["cau_goc_vietnam_airlines"] = map(base.strip_numbering, row["faq_questions"])
        else:
            item["cau_goc"] = base.strip_numbering(row["faq_questions"][0])
        item["kieu"] = row["style"]
        if state.siblings:
            item["tranh_trung_voi"] = [sibling["question"] for sibling in state.siblings]
        if state.previous:
            item["ghi_chu"] = state.previous
        lines.append(json.dumps(item, ensure_ascii=False))
    return "\n".join(lines)


def make_states(rows: list[dict], targets: list[dict]) -> list[RerunState]:
    groups = b_groups(rows)
    states = []
    for row in targets:
        siblings = []
        if row["part"] == "B":
            siblings = [other for other in groups[row["id"].rsplit("-", 1)[0]] if other is not row]
        states.append(RerunState(row=row, siblings=siblings))
    return states


def batch_states(states: list[RerunState]) -> list[list[RerunState]]:
    by_part = defaultdict(list)
    for state in states:
        by_part[state.row["part"]].append(state)
    return [items[start:start + base.BATCH_SIZE] for part in "ABCD" for items in [by_part[part]]
            for start in range(0, len(items), base.BATCH_SIZE)]


def estimate_cost(rows: list[dict], targets: list[dict]) -> dict:
    import tiktoken                                  # import trong hàm: chỉ ước tính cần
    from app.core import llm_models
    encoder = tiktoken.get_encoding("o200k_base")
    groups = batch_states(make_states(rows, targets))
    tokens_in = sum(len(encoder.encode(system_prompt(group[0].row["part"]))) + len(encoder.encode(user_prompt(group)))
                    for group in groups)
    tokens_out = len(targets) * OUTPUT_TOKENS_PER_ITEM
    factor = 1 + RETRY_SHARE_ESTIMATE * 1.5
    total_in, total_out = round(tokens_in * factor), round(tokens_out * factor)
    return {"model": RERUN_MODEL, "batches": len(groups), "items": len(targets), "tokens_in": total_in,
            "tokens_out": total_out, "cost_usd": llm_models.cost_usd(RERUN_MODEL, total_in, total_out)}


async def rerun(rows: list[dict], targets: list[dict]) -> Usage:
    from app.core.llm_setup import openai_chat      # import trong hàm: reflag không dựng client
    llm = openai_chat(RERUN_MODEL, reasoning_effort=RERUN_EFFORT, timeout=base.REWRITE_TIMEOUT_S).with_structured_output(
        RerunBatch, method="json_schema", strict=False, include_raw=True)
    states = make_states(rows, targets)
    usage = Usage()
    semaphore = asyncio.Semaphore(base.CONCURRENCY)
    pending = states
    for attempt in range(1, base.MAX_RETRIES + 2):
        groups = batch_states(pending)
        print(f"lượt {attempt}: {len(groups)} lô, {len(pending)} câu", flush=True)
        await asyncio.gather(*(call_batch(llm, group, attempt, usage, semaphore) for group in groups))
        pending = [state for state in states if not state.passed]
        if not pending:
            break
    for state in states:
        state.row["rewrite_attempts_terra"] = state.attempts
    return usage


async def call_batch(llm, group: list[RerunState], attempt: int, usage: Usage, semaphore: asyncio.Semaphore) -> None:
    async with semaphore:
        messages = [("system", system_prompt(group[0].row["part"])), ("human", user_prompt(group))]
        response = await llm.ainvoke(messages)
        usage.calls += 1
        metadata = getattr(response["raw"], "usage_metadata", None) or {}
        usage.tokens_in += metadata.get("input_tokens", 0)
        usage.tokens_out += metadata.get("output_tokens", 0)
        parsed = response.get("parsed")
        if parsed is None:
            usage.parse_errors += 1
        items = {item.id: item for item in parsed.items} if parsed else {}
        for state in group:
            apply_result(state, items.get(state.row["id"]), attempt)
        print(f"  {group[0].row['id']}… ({len(group)} câu) lượt {attempt} — ${usage.cost():.4f}", flush=True)


def apply_result(state: RerunState, item: RerunItem | None, attempt: int) -> None:
    """Ghi câu mới vào dòng nếu đạt; chưa đạt → vẫn ghi (lần cuối) + lỗi, lần sau gửi kèm ghi chú."""
    state.attempts = attempt
    row = state.row
    if item is None or not item.question.strip():
        state.problems, state.previous = ["thieu_cau"], PROBLEM_TEXT["thieu_cau"]
        return
    question, correct = item.question.strip(), item.ban_dung.strip()
    problems = question_problems(row, question, row["style"], correct or None)
    if row["style"] == "sai_chinh_ta" and not correct:
        problems.append("ban_dung_loi")
    if any(too_similar(question, sibling["question"]) for sibling in state.siblings):
        problems.append("trung_bien_the")
    state.problems = sorted(set(problems))
    if state.passed:
        return
    row.update(question=question, rewrite_model=RERUN_MODEL, rewritten_by_terra=True)
    if correct:
        row["ban_dung"] = correct
    state.passed = not state.problems
    if not state.passed:
        problem = "; ".join(PROBLEM_TEXT.get(name, name) for name in state.problems)
        state.previous = base.RETRY_NOTE.format(previous=question, problem=problem)


# ── 3. ghi file ──────────────────────────────────────────────────────────────────────────────────────────────

def write_outputs(rows: list[dict], stats: dict, usage: Usage) -> None:
    with DRAFT.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    usages = [FIRST_RUN_USAGE, {"model": RERUN_MODEL, "step": "chạy lại câu có cờ + sai_chinh_ta", "calls": usage.calls,
                                "tokens_in": usage.tokens_in, "tokens_out": usage.tokens_out,
                                "parse_errors": usage.parse_errors}]
    USAGE_FILE.write_text(json.dumps(usages, ensure_ascii=False, indent=1), encoding="utf-8")
    (base.OUT_DIR / "review_sample.md").write_text(review_sample(rows), encoding="utf-8")
    (base.OUT_DIR / "needs_manual.md").write_text(needs_manual(rows), encoding="utf-8")
    plan = json.loads(base.PLAN.read_text(encoding="utf-8"))
    (base.OUT_DIR / "rewrite_report.md").write_text(report(rows, plan, stats, usages), encoding="utf-8")


def review_sample(rows: list[dict]) -> str:
    """60 câu (seed 43) rải đều 4 phần, trong mỗi phần lần lượt từng kiểu viết (như lượt đầu, seed khác)."""
    rng = random.Random(REVIEW_SEED)
    by_part = defaultdict(list)
    for row in rows:
        by_part[row["part"]].append(row)
    quota = base.share_quota({part: len(items) for part, items in by_part.items()}, base.REVIEW_SIZE)
    chosen = []
    for part in sorted(by_part):
        by_style = defaultdict(list)
        for row in sorted(by_part[part], key=lambda item: item["id"]):
            by_style[row["style"]].append(row)
        for items in by_style.values():
            rng.shuffle(items)
        taken = []
        while len(taken) < quota[part] and any(by_style.values()):
            for style in sorted(by_style):
                if by_style[style] and len(taken) < quota[part]:
                    taken.append(by_style[style].pop())
        chosen += sorted(taken, key=lambda item: item["id"])
    lines = [f"# rag_eval_v2 — mẫu duyệt {len(chosen)} câu (seed {REVIEW_SEED}, {date.today():%d/%m/%Y})", "",
             "Cột **Đánh giá**: điền `đạt` / `sửa` / `loại` (sửa → ghi câu đúng vào Ghi chú). ⚠ = còn cờ "
             "(xem needs_manual.md).", "",
             "| # | id | Phần | Kiểu | Câu gốc | Câu mới | Overlap từ / bigram | Đánh giá | Ghi chú |",
             "|---|---|---|---|---|---|---|---|---|"]
    for number, row in enumerate(chosen, 1):
        original = " ‖ ".join(base.strip_numbering(question) for question in row["faq_questions"])
        question = row["question"] + (" (viết lại bằng terra)" if row.get("rewritten_by_terra") else "")
        question += " ⚠" if row["needs_manual"] else ""
        if row.get("ban_dung"):
            question += f" — bản đúng: {row['ban_dung']}"
        lines.append(f"| {number} | {row['id']} | {row['part']} | {row['style']} | {base.cell(original)} | "
                     f"{base.cell(question)} | {row['overlap_word']} / {row['overlap_bigram']} |  |  |")
    return "\n".join(lines) + "\n"


def needs_manual(rows: list[dict]) -> str:
    flagged = [row for row in rows if row["needs_manual"]]
    lines = [f"# rag_eval_v2 — câu còn cờ cần sửa tay ({len(flagged)}, {date.today():%d/%m/%Y})", "",
             f"Tiêu chí: overlap từ > {WORD_OVERLAP_MAX} hoặc bigram > {BIGRAM_OVERLAP_MAX}; sai kiểu dấu; thiếu / thừa "
             "hãng; biến thể B gần trùng; sai_chinh_ta không đạt (a)(b)(c). Sửa trực tiếp cột \"Câu sửa\".", "",
             "| id | Phần | Kiểu | Câu gốc | Câu mới | Lý do | Overlap từ / bigram | Câu sửa |",
             "|---|---|---|---|---|---|---|---|"]
    for row in flagged:
        original = " ‖ ".join(base.strip_numbering(question) for question in row["faq_questions"])
        question = row["question"] + (f" — bản đúng: {row['ban_dung']}" if row.get("ban_dung") else "")
        reasons = "; ".join(PROBLEM_TEXT.get(name, name) for name in row["manual_reasons"])
        lines.append(f"| {row['id']} | {row['part']} | {row['style']} | {base.cell(original)} | {base.cell(question)} | "
                     f"{reasons} | {row['overlap_word']} / {row['overlap_bigram']} |  |")
    return "\n".join(lines) + "\n"


def report(rows: list[dict], plan: dict, stats: dict, usages: list[dict]) -> str:
    from app.core import llm_models
    lines = [f"# rag_eval_v2 — bước 2.2: viết lại câu hỏi (cập nhật {date.today():%d/%m/%Y})", "", "## Thông tin chạy", "",
             "| Bước | Model | Lần gọi | Token vào | Token ra | Chi phí |", "|---|---|---|---|---|---|"]
    total = 0.0
    for usage in usages:
        cost = llm_models.cost_usd(usage["model"], usage["tokens_in"], usage["tokens_out"])
        total += cost
        lines.append(f"| {usage['step']} | {usage['model']} | {usage['calls']} | {usage['tokens_in']:,} | "
                     f"{usage['tokens_out']:,} | ${cost:.4f} |")
    lines += [f"| **Tổng** | | | | | **${total:.4f}** |", "",
              f"- {FIRST_MODEL}: reasoning_effort \"none\", structured output json_schema strict=False, 10 câu / lần gọi.",
              f"- {RERUN_MODEL}: reasoning_effort \"{RERUN_EFFORT}\" (thấp nhất model nhận), structured output "
              f"{{question, ban_dung}}, 10 câu / lần gọi; ước tính ${stats['estimate']['cost_usd']:.4f}.",
              "- LLM chỉ thấy câu gốc, tên hãng, kiểu viết (+ biến thể khác của cùng câu B) — không thấy câu trả lời / "
              "chunk.", "",
              "## Gắn cờ lại và chạy lại", "",
              f"- Tiêu chí mới: overlap từ > {WORD_OVERLAP_MAX} HOẶC bigram > {BIGRAM_OVERLAP_MAX} (+ dấu, hãng, biến thể "
              "B, sai_chinh_ta (a)(b)(c)).",
              f"- Cờ theo tiêu chí cũ: {stats['flag_before']} → theo tiêu chí mới: {stats['flag_after_reflag']} "
              f"(**gỡ {stats['flag_before'] - stats['flag_after_reflag']} câu**).",
              f"- Chạy lại bằng {RERUN_MODEL}: **{stats['targets']} câu** "
              f"({', '.join(f'{key}: {value}' for key, value in stats['target_reasons'].items())}).",
              f"- **Còn cờ sau khi chạy lại: {stats['flag_final']}** — danh sách ở needs_manual.md.", ""]
    lines += base.count_lines(rows)
    lines += histogram_lines(rows)
    lines += reason_lines(rows)
    lines += base.gap_lines(plan)
    lines += base.plan_list_lines(plan)
    return "\n".join(lines) + "\n"


def histogram_lines(rows: list[dict]) -> list[str]:
    lines = ["## Phân bố overlap (sau khi chạy lại; trước viết lại = 1,0)", ""]
    for metric, title in (("overlap_word", "Overlap từ đơn"), ("overlap_bigram", "Overlap bigram")):
        header = " | ".join(f"{index / 10:.1f}–{(index + 1) / 10:.1f}" for index in range(HISTOGRAM_BINS))
        lines += [f"### {title}", "", f"| Phần | TB | Trung vị | {header} |",
                  "|---|---|---|" + "---|" * HISTOGRAM_BINS]
        for part in sorted({row["part"] for row in rows}):
            values = [row[metric] for row in rows if row["part"] == part]
            bins = Counter(min(int(value * HISTOGRAM_BINS), HISTOGRAM_BINS - 1) for value in values)
            cells = " | ".join(str(bins[index]) for index in range(HISTOGRAM_BINS))
            lines.append(f"| {part} | {statistics.mean(values):.3f} | {statistics.median(values):.3f} | {cells} |")
        lines.append("")
    lines += ["Phần D không tính vào cờ overlap (câu gốc do Claude soạn, không có chunk đáp án).", ""]
    return lines


def reason_lines(rows: list[dict]) -> list[str]:
    counts = Counter(reason for row in rows for reason in row["manual_reasons"])
    by_model = Counter(row.get("rewrite_model", FIRST_MODEL) for row in rows)
    lines = ["## Câu còn cờ theo lý do", "", "| Lý do | Câu |", "|---|---|"]
    lines += [f"| {PROBLEM_TEXT.get(reason, reason)} | {number} |" for reason, number in counts.most_common()]
    lines += ["", "## Câu theo model viết", "", "| Model | Câu |", "|---|---|"]
    lines += [f"| {model} | {number} |" for model, number in by_model.most_common()]
    lines.append("")
    return lines


if __name__ == "__main__":
    main()
