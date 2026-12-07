"""
In top-k truy vấn kho tri thức của bộ câu hỏi ra file text để đọc tay. CHỈ ĐỌC (Qdrant), không ghi gì,
không gọi LLM. Chạy trong thư mục backend:

    python -m scripts.evaluation.dump_retrieval_topk --group VN
    python -m scripts.evaluation.dump_retrieval_topk --ids GENERAL-29 --top-k 10 --candidates 50

Mỗi câu: chạy ĐÚNG quy trình node chính sách (rag/retrieval.retrieve: hybrid → bỏ trùng → rerank → chọn chunk,
lọc hãng theo file, category như node, scope = detect_scope(câu hỏi)). Để biết điểm từng thành phần, chạy thêm
riêng truy vấn dense và sparse (BM25) với CÙNG bộ lọc, tra điểm + hạng của từng chunk trong 2 danh sách đó.
Model embed + rerank nạp lần đầu dùng, các câu sau dùng lại (embeddings.py giữ model trong bộ nhớ).
Đọc: file câu hỏi JSON, Qdrant. Ghi: 1 file .txt (mặc định data/eval/topk/topk_<group>_<giờ>.txt).
"""
import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from app.ai_orchestrator.rag import kb_search, retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE
from scripts.evaluation import paths as eval_paths

# trước 23/11/2026 trỏ nhầm eval/eval_questions_90.json (file nằm ở eval/data/) → phải truyền --file
QUESTIONS_FILE = eval_paths.QUESTIONS
SEPARATOR = "=" * 66
INDENT = "    "


@dataclass
class Ranking:
    """Điểm + hạng (1 = cao nhất) của chunk trong 1 danh sách tìm kiếm riêng (dense hoặc sparse)."""
    scores: dict[str, float]
    ranks: dict[str, int]

    def describe(self, chunk_id: str, digits: int) -> str:
        if chunk_id not in self.ranks:
            return "- (hạng -)"
        return f"{self.scores[chunk_id]:.{digits}f} (hạng {self.ranks[chunk_id]})"

    def rank_of(self, chunk_id: str) -> str:
        return str(self.ranks.get(chunk_id, "-"))


@dataclass
class QuestionDump:
    question: dict
    result: object                   # retrieval.RetrievalResult
    dense: Ranking
    sparse: Ranking
    settings: retrieval.RetrievalSettings
    detected_scope: str | None


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    settings = _settings(retrieval.current_settings(), args)
    questions = _select(json.loads(Path(args.file).read_text(encoding="utf-8")), args.group, args.ids)
    if not questions:
        print("Không có câu hỏi nào khớp --group / --ids.")
        return 1
    out = Path(args.out) if args.out else eval_paths.TOPK_DIR / f"topk_{'ids' if args.ids else args.group}_{datetime.now():%Y%m%d_%H%M}.txt"
    started = time.perf_counter()
    dumps = asyncio.run(_run_all(questions, settings))
    seconds = time.perf_counter() - started
    text = "\n".join(format_question(dump) for dump in dumps)
    text += f"\n{SEPARATOR}\nĐã chạy {len(dumps)} câu trong {seconds:.1f} giây.\n"
    out.write_text(text, encoding="utf-8")
    print(f"\nĐã ghi {out}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.evaluation.dump_retrieval_topk",
                                     description="In top-k truy vấn kho tri thức ra file text (chỉ đọc)")
    parser.add_argument("--file", default=str(QUESTIONS_FILE))
    parser.add_argument("--group", default="all", choices=["all", "VN", "VJ", "GENERAL"])
    parser.add_argument("--ids", help="vd VN-01,VJ-05")
    parser.add_argument("--top-k", type=int, help="mặc định = RAG_TOP_K chatbot đang dùng")
    parser.add_argument("--candidates", type=int, help="mặc định = RAG_CANDIDATES chatbot đang dùng")
    parser.add_argument("--out", help="file kết quả (mặc định data/eval/topk/topk_<group>_<giờ>.txt)")
    return parser


def _settings(base: retrieval.RetrievalSettings, args: argparse.Namespace) -> retrieval.RetrievalSettings:
    overrides = {"top_k": args.top_k, "candidates": args.candidates}
    return replace(base, **{key: value for key, value in overrides.items() if value is not None})


def _select(questions: list[dict], group: str, ids: str | None) -> list[dict]:
    chosen = [q for q in questions if group == "all" or q["group"] == group]
    if ids:
        wanted = set(ids.split(","))
        chosen = [q for q in chosen if q["id"] in wanted]
    return chosen


# ── chạy truy vấn ─────────────────────────────────────────────────────────────────────────────────────────────

async def _run_all(questions: list[dict], settings: retrieval.RetrievalSettings) -> list[QuestionDump]:
    dumps = []
    for number, question in enumerate(questions, 1):
        started = time.perf_counter()
        dump = await dump_question(question, settings)
        used = sum(1 for candidate in dump.result.candidates if candidate.used)
        print(f"[{number}/{len(questions)}] {question['id']} · {len(dump.result.candidates)} ứng viên · "
              f"{used} được dùng · {time.perf_counter() - started:.1f} s")
        dumps.append(dump)
    return dumps


async def dump_question(question: dict, settings: retrieval.RetrievalSettings) -> QuestionDump:
    query, airlines = question["question"], question.get("airlines") or []
    detected = detect_scope(query)
    result = await retrieval.retrieve(query, POLICY_CATEGORIES, airlines, detected, settings=settings)
    # retrieve() có thể bỏ lọc phạm vi khi không ra kết quả → dense / sparse dùng đúng phạm vi đã dùng cuối cùng
    query_filter = kb_search.build_filter(POLICY_CATEGORIES, airlines, result.scope)
    limit = max(retrieval.MIN_PREFETCH, settings.candidates)      # = số điểm mỗi nhánh trước khi gộp RRF
    dense = await dense_ranking(query, query_filter, limit)
    sparse = await sparse_ranking(query, query_filter, limit)
    return QuestionDump(question=question, result=result, dense=dense, sparse=sparse, settings=settings,
                        detected_scope=detected)


async def dense_ranking(query: str, query_filter, limit: int) -> Ranking:
    vector = await kb_search.aembed_query(query)
    points = (await kb_search.get_async_client().query_points(
        COLLECTION_NAME, query=vector, using=DENSE, query_filter=query_filter, limit=limit, with_payload=False)).points
    return _ranking(points)


async def sparse_ranking(query: str, query_filter, limit: int) -> Ranking:
    indices, values = kb_search.query_sparse(query)
    if not indices:                                   # câu hỏi không ra từ khoá BM25 nào → không gọi Qdrant
        return Ranking(scores={}, ranks={})
    vector = kb_search.models.SparseVector(indices=indices, values=values)
    points = (await kb_search.get_async_client().query_points(
        COLLECTION_NAME, query=vector, using=SPARSE, query_filter=query_filter, limit=limit, with_payload=False)).points
    return _ranking(points)


def _ranking(points: list) -> Ranking:
    return Ranking(scores={str(point.id): float(point.score) for point in points},
                   ranks={str(point.id): rank for rank, point in enumerate(points, 1)})


# ── định dạng ─────────────────────────────────────────────────────────────────────────────────────────────────

def format_question(dump: QuestionDump) -> str:
    question, result, settings = dump.question, dump.result, dump.settings
    airlines = ", ".join(question.get("airlines") or []) or "không lọc"
    scope = dump.detected_scope or "không"
    if dump.detected_scope and result.scope is None:
        scope += " (không ra kết quả → đã bỏ lọc phạm vi)"
    lines = [SEPARATOR,
             f"[{question['id']}] Lọc hãng: {airlines} | Scope: {scope} | "
             f"candidates={settings.candidates}, top_k={settings.top_k}",
             f"Query: {question['question']}", ""]
    if result.status != "ok":
        lines.append(f"(không có kết quả — {result.status}: {result.context})")
        return "\n".join(lines) + "\n"
    ranked = sorted(result.candidates, key=lambda c: c.rerank if c.rerank is not None else float("-inf"),
                    reverse=True)
    top, rest = ranked[:settings.top_k], ranked[settings.top_k:]
    used_per_url = Counter(candidate.url for candidate in ranked if candidate.used)
    lines.append("Top-k:")
    for number, candidate in enumerate(top, 1):
        lines += _candidate_block(number, candidate, dump, settings, used_per_url)
    lines.append("Các ứng viên còn lại (sau top_k), mỗi cái 1 dòng:")
    for number, candidate in enumerate(rest, settings.top_k + 1):
        used = " | ĐƯỢC DÙNG" if candidate.used else ""
        lines.append(f" {number}. rerank={_score(candidate.rerank)} | dense hạng {dump.dense.rank_of(candidate.chunk_id)}"
                     f" | keyword hạng {dump.sparse.rank_of(candidate.chunk_id)} | {candidate.url} | {_path(candidate)}"
                     f"{used}")
    if not rest:
        lines.append(" (không còn)")
    return "\n".join(lines) + "\n"


def _candidate_block(number: int, candidate, dump: QuestionDump, settings, used_per_url: Counter) -> list[str]:
    header = (f" {number}. rerank={_score(candidate.rerank)} | hybrid(RRF)={candidate.hybrid_score:.4f} | "
              f"dense={dump.dense.describe(candidate.chunk_id, 4)} | "
              f"keyword={dump.sparse.describe(candidate.chunk_id, 2)} | "
              f"{_usage(candidate, settings, used_per_url, _airline_top(dump, candidate.airline))}")
    return [header,
            f"{INDENT}Hãng: {candidate.airline} | Category: {candidate.category} | Chunk: {candidate.chunk_id}",
            f"{INDENT}URL: {candidate.url}",
            f"{INDENT}Path: {_path(candidate)}",
            f"{INDENT}Text:",
            _indented(candidate.text),
            f"{INDENT}Parent text:",
            _indented(candidate.parent_text) if candidate.parent_text else f"{INDENT}(không có)",
            ""]


def _usage(candidate, settings, used_per_url: Counter, airline_top: float) -> str:
    """Vì sao chunk được / không được đưa cho LLM — đúng thứ tự luật của retrieval.choose_chunks / fit_token_budget."""
    if candidate.used:
        return "ĐƯỢC DÙNG"
    if candidate.rerank is None or candidate.rerank < settings.min_rerank:
        return "KHÔNG DÙNG (dưới ngưỡng)"
    if settings.rel_threshold > 0 and candidate.rerank < settings.rel_threshold * airline_top:
        return f"KHÔNG DÙNG (dưới {settings.rel_threshold} × điểm top-1 của hãng)"
    if used_per_url[candidate.url] >= settings.max_per_url:
        return f"KHÔNG DÙNG (trang đã đủ {settings.max_per_url} chunk)"
    return "KHÔNG DÙNG (ngoài top_k hoặc hết ngân sách context)"


def _airline_top(dump: QuestionDump, airline: str | None) -> float:
    """Điểm rerank cao nhất của hãng (retrieval tìm + rerank riêng từng hãng → ngưỡng tương đối tính theo hãng)."""
    return max((c.rerank for c in dump.result.candidates if c.airline == airline and c.rerank is not None), default=0.0)


def _path(candidate) -> str:
    return " > ".join(part for part in (candidate.title, candidate.section) if part) or "-"


def _indented(text: str) -> str:
    return "\n".join(INDENT + line for line in (text or "").splitlines()) or INDENT


def _score(value) -> str:
    return "-" if value is None else f"{value:.4f}"


if __name__ == "__main__":
    sys.exit(main())
