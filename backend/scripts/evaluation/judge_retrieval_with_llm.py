"""
scripts/evaluation/judge_retrieval_with_llm.py — giám khảo LLM cho đánh giá truy xuất (28/11/2026, người dùng duyệt). Đọc kết quả rag_eval
(--out-dir của từng kho), CHỈ ĐỌC Qdrant để lấy văn bản chunk; gọi gpt-5.6-terra (JUDGE_MODEL), không ghi DB.

    JUDGE_MODEL=gpt-5.6-terra LANGSMITH_TRACING=false KB_DIR=data/kb python -m scripts.evaluation.judge_retrieval_with_llm

Mỗi câu dev có đáp án, mỗi kho: 1 lần gọi với các ý bắt buộc (kèm hãng) + top-10 chunk được dùng (đúng văn bản đưa
LLM: parent_text hoặc text, kèm tiêu đề / mục) → mỗi ý: có chunk nào nêu được ý đó không (đúng nghĩa, không cần
đúng chữ; chunk phải đúng hãng của ý) + chunk nào. Chỉ số theo giám khảo: Hit@1 / Hit@5 (chunk hạng 1 / top-5 nêu
được ≥ 1 ý), Recall@10 ý. Hiệu chỉnh trên v1: đồng thuận giám khảo ↔ chấm từ khoá theo từng (câu, ý) trong top-10.
Lượt chấm lưu dần ở <out-dir>/judge.jsonl (chạy lại chỉ gọi câu chưa chấm).
Ghi data/kb_stats/2026-11-28/e6_eval.md (bảng từ khoá + giám khảo, tách nhóm có / không nhãn support/faq) và
e6_judge_samples.md (30 lượt chấm ngẫu nhiên, seed cố định).
"""
import asyncio
import glob
import json
import os
import random
import statistics
import sys

from pydantic import BaseModel, Field

from scripts.paths import DATA

# lần chạy: E6_RUN (thư mục con của data/eval/out, mỗi kho 1 thư mục con), E6_REPORT (tiền tố tên báo cáo),
# E6_REUSE (các lần chạy trước, cách nhau dấu phẩy — dùng lại lượt chấm khi top-10 chunk giống hệt)
RUN_NAME = os.getenv("E6_RUN", "e6_20261128")
RUN_DIR = DATA / "eval" / "out" / RUN_NAME
REPORT_PREFIX = os.getenv("E6_REPORT", "e6")
REUSE_DIRS = [name for name in os.getenv("E6_REUSE", "").split(",") if name and name != RUN_NAME]
REPORT_TITLE = os.getenv("E6_TITLE", "E5 lần 2 — tập dev: v1 so với v2-b (FAQ VN đã khôi phục)")
QUERY_NOTE = os.getenv("E6_QUERY_NOTE", "câu thô của bộ eval (không qua extract)")
UNACCENTED_GROUP = "không dấu"
# mốc Recall@10 nhóm không dấu (dev, chấm từ khoá) của các lần đo trước — người dùng cung cấp 28/11/2026
OLD_UNACCENTED_MARKS = {"restore": 0.60, "oracle": 0.75}
EVAL = DATA / "eval" / "rag_eval.jsonl"
REPORT = DATA / "kb_stats" / "2026-11-28" / f"{REPORT_PREFIX}_eval.md"
SAMPLES = DATA / "kb_stats" / "2026-11-28" / f"{REPORT_PREFIX}_judge_samples.md"
RUNS = {"airline_kb_vi": "v1 (cấu hình B)", "airline_kb_vi_v2_b": "v2-b (min_chunk_words 0, gộp content_hash)"}
# E6_RUNS="<collection>:<nhãn>,…" (đợt 3, 28/11/2026: D0 / D1 / D2 trên v2_d) — giữ CALIBRATION_RUN trong danh sách
if os.getenv("E6_RUNS"):
    RUNS = dict(item.split(":", 1) for item in os.environ["E6_RUNS"].split(",") if ":" in item)
CALIBRATION_RUN = "airline_kb_vi"
MODEL = os.getenv("JUDGE_MODEL", "gpt-5.6-terra")
JUDGE_REASONING = "low"            # chấm nghĩa cần suy luận một chút; "none" hay nhận nhầm ý gần đúng
DEPTH = 10
CHUNK_MAX_CHARS = 1800
CONCURRENCY = 8
SAMPLE_SEED = 20261128
SAMPLE_SIZE = 30
FAQ_MARK = "support/faq"

SYSTEM_PROMPT = """Bạn là giám khảo đánh giá hệ thống TÌM KIẾM tài liệu cho chatbot hãng bay (Vietnam Airlines = VN, \
Vietjet = VJ). Với 1 câu hỏi, bạn nhận danh sách Ý BẮT BUỘC (câu trả lời đúng phải nêu) và các ĐOẠN tài liệu hệ thống \
đã tìm được (đánh số [1], [2]…, kèm hãng).

Với MỖI ý: xác định những đoạn nêu được ý đó.
- "Nêu được" = đoạn chứa thông tin đủ để người đọc rút ra đúng ý đó (đúng nghĩa; không cần đúng chữ, chấp nhận diễn đạt \
khác, viết tắt, đơn vị viết khác như "7kg" / "7 kg").
- Đoạn chỉ nói chung chung, chỉ nhắc chủ đề, hoặc nêu một phần nhỏ không đủ để trả lời ý → KHÔNG tính.
- Đoạn phải đúng hãng của ý (ý của VN thì đoạn VN; đoạn văn bản pháp luật áp dụng mọi hãng thì tính cho cả hai nếu \
nội dung khớp).
- Số liệu phải khớp (mức phí, số kg, thời hạn…); số khác → KHÔNG tính.
Trả về cho mọi ý: số thứ tự ý, covered (true/false), danh sách số thứ tự các đoạn nêu được ý (rỗng nếu không)."""


class PointVerdict(BaseModel):
    point: int = Field(description="Số thứ tự ý (bắt đầu từ 1)")
    covered: bool
    chunks: list[int] = Field(description="Số thứ tự các đoạn nêu được ý; rỗng nếu không có")


class Verdict(BaseModel):
    points: list[PointVerdict]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    return asyncio.run(run())


async def run() -> int:
    cases = {row["id"]: row for row in map(json.loads, open(EVAL, encoding="utf-8")) if row["split"] == "dev"}
    judge = Judge()
    results: dict[str, dict[str, dict]] = {}
    details: dict[str, dict[str, dict]] = {}
    for collection in RUNS:
        details[collection] = read_details(collection)
        results[collection] = await judge_run(judge, collection, cases, details[collection])
    write_report(cases, details, results, judge)
    write_samples(cases, details, results)
    print(f"xong — {judge.usage_text()}")
    return 0


def _latest(collection: str) -> str:
    files = sorted(glob.glob(str(RUN_DIR / collection / "rag_eval_dev_*.jsonl")))
    if not files:
        raise SystemExit(f"Chưa có kết quả rag_eval cho {collection}")
    return files[-1]


def read_details(collection: str) -> dict[str, dict]:
    return {row["id"]: row for row in map(json.loads, open(_latest(collection), encoding="utf-8"))}


def answerable(case: dict) -> bool:
    return bool(case.get("answerable_airlines")) and bool(case.get("must_include"))


# ── chấm ───────────────────────────────────────────────────────────────────────────────────────────────────────

class Judge:
    def __init__(self):
        # import trong hàm khởi tạo: chỉ nạp LangChain / OpenAI khi thật sự chấm
        from langchain_openai import ChatOpenAI

        from app.services.data_pipeline.steps.formatter import LLM_MAX_RETRIES, LLM_TIMEOUT_S
        from app.services.data_pipeline.steps.image_filter import is_reasoning_model
        options = {"reasoning_effort": JUDGE_REASONING} if is_reasoning_model(MODEL) else {"temperature": 0}
        llm = ChatOpenAI(model=MODEL, max_retries=LLM_MAX_RETRIES, timeout=LLM_TIMEOUT_S, **options)
        self.chain = llm.with_structured_output(Verdict, method="json_schema", include_raw=True)
        self.usage = {"calls": 0, "in": 0, "cached": 0, "out": 0, "reasoning": 0}
        self.errors: list[str] = []
        self.reused = 0                       # lượt chấm lấy lại từ lần chạy trước (REUSE_DIRS)

    async def verdict(self, prompt: str) -> Verdict | None:
        try:
            result = await self.chain.ainvoke([("system", SYSTEM_PROMPT), ("user", prompt)])
        except Exception as error:            # lỗi mạng / JSON → bỏ câu đó, ghi báo cáo
            self.errors.append(str(error)[:200])
            return None
        usage = getattr(result["raw"], "usage_metadata", None) or {}
        self.usage["calls"] += 1
        self.usage["in"] += int(usage.get("input_tokens", 0))
        self.usage["out"] += int(usage.get("output_tokens", 0))
        self.usage["cached"] += int((usage.get("input_token_details") or {}).get("cache_read", 0))
        self.usage["reasoning"] += int((usage.get("output_token_details") or {}).get("reasoning", 0))
        return result.get("parsed")

    def cost(self) -> float:
        from app.services.data_pipeline.config import MODEL_PRICES
        price_in, price_out = MODEL_PRICES.get(MODEL, (0.0, 0.0))
        uncached = self.usage["in"] - self.usage["cached"]
        return (uncached + 0.1 * self.usage["cached"]) / 1e6 * price_in + self.usage["out"] / 1e6 * price_out

    def usage_text(self) -> str:
        return (f"{MODEL} (reasoning {JUDGE_REASONING}): {self.usage['calls']} lần gọi, vào {self.usage['in']} "
                f"(cache {self.usage['cached']}), ra {self.usage['out']} (suy luận {self.usage['reasoning']}), "
                f"≈ ${self.cost():.3f}")


async def judge_run(judge: Judge, collection: str, cases: dict, details: dict) -> dict[str, dict]:
    cache_path = RUN_DIR / collection / "judge.jsonl"
    done = {}
    if cache_path.exists():
        done = {row["id"]: row for row in map(json.loads, open(cache_path, encoding="utf-8"))}
    reuse_previous(judge, collection, cases, details, done, cache_path)
    todo = [case_id for case_id, case in cases.items() if answerable(case) and case_id not in done]
    texts = fetch_texts(collection, details, todo)
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def one(case_id: str):
        async with semaphore:
            used = details[case_id]["used"][:DEPTH]
            prompt = build_prompt(cases[case_id], used, texts)
            parsed = await judge.verdict(prompt)
        if parsed is None:
            return
        row = {"id": case_id, "points": [item.model_dump() for item in parsed.points],
               "chunk_ids": [chunk["chunk_id"] for chunk in used]}
        done[case_id] = row
        with open(cache_path, "a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")

    await asyncio.gather(*(one(case_id) for case_id in todo))
    print(f"  {collection}: chấm thêm {len(todo)} câu — {judge.usage_text()}", flush=True)
    return done


def reuse_previous(judge: Judge, collection: str, cases: dict, details: dict, done: dict, cache_path) -> None:
    """Câu có top-10 chunk (đúng thứ tự) giống hệt 1 lượt chấm ở REUSE_DIRS → dùng lại kết quả, không gọi LLM."""
    for run_name in REUSE_DIRS:
        path = DATA / "eval" / "out" / run_name / collection / "judge.jsonl"
        if not path.exists():
            continue
        for row in map(json.loads, open(path, encoding="utf-8")):
            case_id = row["id"]
            if case_id in done or case_id not in details or not answerable(cases.get(case_id, {})):
                continue
            current = [chunk["chunk_id"] for chunk in details[case_id]["used"][:DEPTH]]
            if current == row["chunk_ids"]:
                done[case_id] = row
                judge.reused += 1
                with open(cache_path, "a", encoding="utf-8", newline="\n") as file:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")


def fetch_texts(collection: str, details: dict, case_ids: list[str]) -> dict[str, dict]:
    """chunk_id (id point Qdrant) → payload, đọc 1 lần cho mọi câu cần chấm."""
    from app.ai_orchestrator.rag.qdrant_store import get_client

    ids = list({chunk["chunk_id"] for case_id in case_ids for chunk in details[case_id]["used"][:DEPTH]})
    payloads = {}
    for start in range(0, len(ids), 256):
        for point in get_client().retrieve(collection, ids[start:start + 256], with_payload=True):
            payloads[str(point.id)] = point.payload or {}
    return payloads


def chunk_text(payload: dict) -> str:
    parent = payload.get("parent_text")
    body = parent if parent and parent != "None" else payload.get("text") or ""
    return body[:CHUNK_MAX_CHARS]


def build_prompt(case: dict, used: list[dict], texts: dict[str, dict]) -> str:
    lines = [f"CÂU HỎI: {case['question']}", "", "Ý BẮT BUỘC:"]
    for number, point in enumerate(case["must_include"], 1):
        lines.append(f"{number}. [{point['airline']}] {point['point']}")
    lines += ["", "CÁC ĐOẠN TÌM ĐƯỢC:"]
    for number, chunk in enumerate(used, 1):
        payload = texts.get(chunk["chunk_id"], {})
        where = " › ".join(part for part in (payload.get("title"), payload.get("section")) if part)
        lines.append(f"[{number}] Hãng {chunk['airline']} · {where}\n{chunk_text(payload)}\n")
    if not used:
        lines.append("(không có đoạn nào)")
    return "\n".join(lines)


# ── chỉ số ─────────────────────────────────────────────────────────────────────────────────────────────────────

def judge_metrics(verdict: dict | None, point_count: int) -> dict | None:
    if verdict is None:
        return None
    covered_ranks = {rank for item in verdict["points"] if item["covered"] for rank in item["chunks"]}
    covered_points = {item["point"] for item in verdict["points"] if item["covered"] and item["chunks"]}
    return {"hit1": float(1 in covered_ranks), "hit5": float(any(rank <= 5 for rank in covered_ranks)),
            "recall": len(covered_points) / max(1, point_count)}


def keyword_metrics(row: dict) -> dict:
    metrics = row["metrics"]
    return {"hit1": metrics.get("hit1"), "hit5": metrics.get("hit5"), "recall": metrics.get("recall"),
            "mrr": metrics.get("mrr"), "precision": metrics.get("precision")}


def is_faq(case: dict) -> bool:
    return any(FAQ_MARK in (item.get("url") or "") for item in case.get("relevant") or [])


def _mean(values: list[float]) -> str:
    values = [value for value in values if value is not None]
    return f"{statistics.fmean(values):.2f} ({len(values)})" if values else "-"


def write_report(cases, details, results, judge: Judge) -> None:
    groups = {"Tất cả": lambda case: True, "Có nhãn support/faq": is_faq,
              "Không nhãn support/faq": lambda case: not is_faq(case),
              "Có dấu (mọi nhóm trừ 'không dấu')": lambda case: case["group"] != UNACCENTED_GROUP,
              "Không dấu": lambda case: case["group"] == UNACCENTED_GROUP,
              "Hãng VN": lambda case: case["airlines"] == ["VN"], "Hãng VJ": lambda case: case["airlines"] == ["VJ"],
              "VN + VJ": lambda case: len(case["airlines"]) > 1}
    lines = [f"# {REPORT_TITLE}\n",
             "- v1 = airline_kb_vi, cấu hình .env (giai đoạn B). v2-b = airline_kb_vi_v2_b, RAG_MIN_CHUNK_WORDS=0, gộp "
             f"content_hash sau rerank. Câu truy vấn: {QUERY_NOTE}.",
             f"- Recall@10 nhóm không dấu — mốc cũ (dev, chấm từ khoá): restore_accents {OLD_UNACCENTED_MARKS['restore']}, "
             f"oracle {OLD_UNACCENTED_MARKS['oracle']} (so với cột \"Recall@10 từ khoá\" dòng \"Không dấu\").",
             f"- Lượt chấm dùng lại (top-10 chunk giống hệt lượt trước ở {', '.join(REUSE_DIRS) or '—'}): {judge.reused}.",
             f"- Giám khảo: {judge.usage_text()}; lỗi gọi {len(judge.errors)}.",
             "- Ô = giá trị trung bình (số câu có đáp án).\n",
             "| Nhóm | Kho | Hit@1 từ khoá | Hit@5 từ khoá | Recall@10 từ khoá | MRR@10 từ khoá | CX context từ khoá | "
             "Hit@1 giám khảo | Hit@5 giám khảo | Recall@10 giám khảo |", "|---|---|---|---|---|---|---|---|---|---|"]
    for group_name, selector in groups.items():
        for collection, label in RUNS.items():
            ids = [case_id for case_id, case in cases.items() if answerable(case) and selector(case)]
            keyword = [keyword_metrics(details[collection][case_id]) for case_id in ids]
            judged = [judge_metrics(results[collection].get(case_id), len(cases[case_id]["must_include"]))
                      for case_id in ids]
            judged = [item for item in judged if item]
            lines.append(f"| {group_name} | {label} | " + " | ".join(
                _mean([item[key] for item in keyword]) for key in ("hit1", "hit5", "recall", "mrr", "precision"))
                + " | " + " | ".join(_mean([item[key] for item in judged]) for key in ("hit1", "hit5", "recall"))
                + " |")
    lines += calibration_lines(cases, details[CALIBRATION_RUN], results[CALIBRATION_RUN])
    lines += no_data_lines(details)
    if judge.errors:
        lines += ["\n## Lỗi gọi giám khảo\n"] + [f"- {error}" for error in judge.errors]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def keyword_points(row: dict) -> set[int]:
    """Ý (đánh số từ 1) được chấm từ khoá là có trong top-10 chunk được dùng."""
    return {index + 1 for chunk in row["used"][:DEPTH] for index in chunk.get("covers") or []}


def calibration_lines(cases, details, results) -> list[str]:
    agree = total = judge_only = keyword_only = 0
    for case_id, verdict in results.items():
        judged = {item["point"] for item in verdict["points"] if item["covered"] and item["chunks"]}
        keyword = keyword_points(details[case_id])
        for point in range(1, len(cases[case_id]["must_include"]) + 1):
            total += 1
            agree += (point in judged) == (point in keyword)
            judge_only += point in judged and point not in keyword
            keyword_only += point in keyword and point not in judged
    return ["\n## Hiệu chỉnh giám khảo trên v1 (từng câu × ý, top-10)\n",
            f"- Đồng thuận giám khảo ↔ từ khoá: {agree}/{total} = {agree / max(1, total):.2f}",
            f"- Chỉ giám khảo nói có (từ khoá trượt — thường do diễn đạt khác): {judge_only}",
            f"- Chỉ từ khoá nói có (giám khảo cho là chưa đủ ý): {keyword_only}",
            f"- 30 lượt chấm ngẫu nhiên để kiểm tay: {SAMPLES.name}"]


def no_data_lines(details) -> list[str]:
    lines = ["\n## Từ khoá — \"không có dữ liệu\" và độ trễ (từ rag_eval)\n",
             "| Kho | Đúng 'không có DL' | Báo thiếu sai | Latency trung vị (s) |", "|---|---|---|---|"]
    for collection, label in RUNS.items():
        rows = list(details[collection].values())
        no_data = [value for row in rows for value in row["no_data"].values()]
        correct = [not passed for answerable_flag, passed in no_data if not answerable_flag]
        false_missing = [not passed for answerable_flag, passed in no_data if answerable_flag]
        latency = statistics.median(row["seconds"] for row in rows)
        lines.append(f"| {label} | {_mean([float(value) for value in correct])} | "
                     f"{_mean([float(value) for value in false_missing])} | {latency:.2f} |")
    return lines


def write_samples(cases, details, results) -> None:
    rng = random.Random(SAMPLE_SEED)
    pool = [(case_id, point) for case_id, verdict in results[CALIBRATION_RUN].items()
            for point in range(1, len(cases[case_id]["must_include"]) + 1)]
    chosen = rng.sample(pool, min(SAMPLE_SIZE, len(pool)))
    texts = fetch_texts(CALIBRATION_RUN, details[CALIBRATION_RUN], [case_id for case_id, _ in chosen])
    lines = [f"# {len(chosen)} lượt chấm ngẫu nhiên của giám khảo trên v1 (seed {SAMPLE_SEED})\n",
             "Mỗi lượt: câu hỏi, ý bắt buộc, kết luận giám khảo (đoạn nêu được ý), kết luận chấm từ khoá, trích đoạn.\n"]
    for number, (case_id, point) in enumerate(chosen, 1):
        case, row = cases[case_id], details[CALIBRATION_RUN][case_id]
        verdict = next((item for item in results[CALIBRATION_RUN][case_id]["points"] if item["point"] == point), None)
        judged = verdict["chunks"] if verdict and verdict["covered"] else []
        keyword = [rank for rank, chunk in enumerate(row["used"][:DEPTH], 1) if point - 1 in (chunk.get("covers") or [])]
        must = case["must_include"][point - 1]
        lines.append(f"## {number}. {case_id} — ý {point}: [{must['airline']}] {must['point']}")
        lines.append(f"- Câu: {case['question']}")
        lines.append(f"- Giám khảo: {'CÓ, đoạn ' + str(judged) if judged else 'KHÔNG'} · Từ khoá: "
                     f"{'CÓ, đoạn ' + str(keyword) if keyword else 'KHÔNG'} (từ khoá: {must['keywords']})")
        for rank in sorted(set(judged + keyword))[:2]:
            chunk = row["used"][rank - 1]
            payload = texts.get(chunk["chunk_id"], {})
            lines.append(f"  - đoạn {rank}: {payload.get('title')} › {payload.get('section') or '—'}: "
                         f"“{chunk_text(payload)[:400].replace(chr(10), ' / ')}”")
        lines.append("")
    SAMPLES.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
