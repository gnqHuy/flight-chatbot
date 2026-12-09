"""
scripts/evaluation/evaluate_retrieval_dev_set.py — đánh giá TRUY XUẤT chính sách trên bộ câu đã duyệt (data/eval/rag_eval.jsonl, do
build_retrieval_dev_set --apply-review ghi). CHỈ ĐỌC Qdrant, NẠP model embed + rerank, KHÔNG gọi LLM, không ghi DB.

    python -m scripts.evaluation.evaluate_retrieval_dev_set                                   # tập dev, cấu hình .env hiện tại
    python -m scripts.evaluation.evaluate_retrieval_dev_set --set test
    python -m scripts.evaluation.evaluate_retrieval_dev_set --rerank-text-only --min-rerank 0.05 --rel-threshold 0   # cấu hình trước 23/11/2026
    python -m scripts.evaluation.evaluate_retrieval_dev_set --use-extract-cache               # câu đã qua extract thật (scripts/evaluation/cache_extract_queries)
    python -m scripts.evaluation.evaluate_retrieval_dev_set --tier-weights policy=1,service=0.9,travel_tip=0.6,airport_guide=0.5
    python -m scripts.evaluation.evaluate_retrieval_dev_set --hide-list data/kb_stats/2026-11-23/03_empty_chunks.csv
    python -m scripts.evaluation.evaluate_retrieval_dev_set --top-k 8 --candidates 40 --min-rerank 0.1      # ghi đè RetrievalSettings

Mỗi câu chạy ĐÚNG retrieval.retrieve như node policy: category chính sách, hãng = `airlines` của câu (nêu hãng →
hãng đó, không → VN + VJ), scope = detect_scope(câu hỏi). Danh sách được chấm = chunk ĐƯỢC DÙNG (context đưa LLM),
xếp theo điểm rerank, tối đa EVAL_DEPTH.
Chỉ số CHÍNH chấm CHỈ bằng từ khoá (quyết định 23/11/2026: chunk_id đổi khi chunk lại → kho v1 và v2 phải so được):
1 chunk "chứa" 1 ý bắt buộc khi chứa ĐỦ mọi từ khoá của ý (so text + parent_text, chữ thường, "7 kg" ≡ "7kg").
Câu có đáp án = answerable_airlines không rỗng.
  - Hit@1 / Hit@5, MRR@10: chunk liên quan = chunk chứa ≥ 1 ý bắt buộc.
  - Recall@10 (ý): tỉ lệ ý bắt buộc có ≥ 1 chunk chứa trong top-10.
  - Độ chính xác context: tỉ lệ chunk được dùng chứa ≥ 1 ý bắt buộc.
Cột PHỤ (chỉ đúng với kho đã dùng để gán nhãn): Recall chứng cứ — ý có mặt khi 1 chunk top-10 là chunk chứng cứ
(chunk_id) của ý; Hit@5 nhãn — chunk trùng chunk_id hoặc cùng URL + mục với "url+mục" đã duyệt.
  - "Không có dữ liệu" đúng: với (câu, hãng) mà hãng KHÔNG có đáp án — đúng khi không chunk nào của hãng đó đạt
    min_rerank (app báo thiếu / chỉ còn chunk dự phòng dưới ngưỡng). Báo thiếu sai: hãng CÓ đáp án mà không chunk
    nào đạt ngưỡng.
  - Latency: thời gian 1 lần retrieve() (embed + Qdrant + rerank), model đã nạp sẵn; "rerank TB" = thời gian riêng
    model rerank mỗi câu (in kèm thiết bị thật của 2 model).
Ghi đè RetrievalSettings (chạy ĐÚNG code app, không monkeypatch): --top-k, --candidates, --min-rerank, --max-per-url,
  --rel-threshold α (0 = tắt), --rerank-with-title / --rerank-text-only (rag/retrieval.rerank_document),
  --backfill-per-url / --no-backfill-per-url (lấy bù chunk bị chặn vì max_per_url).
--use-extract-cache: câu nào có trong data/eval/extract_cache.jsonl → dùng câu truy vấn node policy dựng sau extract
  thật (policy_retrieval_node.build_query = "<topic_keyword>. <query_context>") thay câu thô; hãng vẫn lấy từ bộ eval.
--query-override <jsonl>: dòng {id, normalized | query} → thay câu truy vấn của id đó (ưu tiên hơn extract cache).
Cờ thử nghiệm chỉ thay hàm của retrieval / kb_search TRONG tiến trình script (không sửa code app):
  --tier-weights       nhân điểm rerank theo category (category không ghi → 1.0) — điểm đã nhân dùng cho mọi ngưỡng
  --hide-list <csv>    loại chunk khỏi tìm kiếm (bộ lọc must_not của Qdrant): cột chunk_id / point_id → đúng point;
                       url_id → cả trang; url / source_url + section → đúng mục; chỉ url → cả trang
Ghi: data/eval/out/rag_eval_<tập>_<giờ>.md (bảng) + .jsonl (chi tiết từng câu).
"""
import argparse
import asyncio
import csv
import json
import statistics
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from qdrant_client import models

from app.ai_orchestrator.rag import embeddings, kb_search, retrieval
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope
from app.core import config
from scripts.evaluation import paths as eval_paths
from scripts.evaluation.build_retrieval_dev_set import normalize_text

EVAL_DEPTH = 10                      # Recall@10, MRR@10, độ chính xác context tính trên tối đa 10 chunk được dùng
HIT_DEPTHS = (1, 5)
LABEL_HIT_DEPTH = 5
LATENCY_PERCENTILE = 90
WORST_CASES = 5                      # số câu trượt tệ nhất in kèm top chunk trong báo cáo
WORST_CHUNKS = 5
EXCERPT_CHARS = 160
METRIC_COLUMNS = [("hit1", "Hit@1"), ("hit5", "Hit@5"), ("mrr", "MRR@10"), ("recall", "Recall@10 ý"),
                  ("precision", "CX context"), ("recall_evidence", "phụ: Recall chứng cứ"),
                  ("hit5_label", "phụ: Hit@5 nhãn")]

# hit của nhóm hãng hiện tại sau prune_chunks — arerank (gọi ngay sau, CÙNG task) cần payload để nhân trọng số category
_current_hits: ContextVar[list | None] = ContextVar("rag_eval_current_hits", default=None)
# giây model rerank chạy / số cặp (câu hỏi, chunk) đưa vào rerank trong câu đang chấm (run_all chạy tuần tự → biến mức
# module đủ dùng)
_rerank_seconds: list[float] = []
_rerank_pairs: list[int] = []


@dataclass
class Experiment:
    tier_weights: dict[str, float] = field(default_factory=dict)
    hide_list: str | None = None
    extract_cache: bool = False

    def describe(self) -> str:
        parts = []
        if self.extract_cache:
            parts.append("câu truy vấn từ extract_cache")
        if self.tier_weights:
            parts.append("trọng số " + ", ".join(f"{key}={value}" for key, value in self.tier_weights.items()))
        if self.hide_list:
            parts.append(f"ẩn theo {self.hide_list}")
        return "; ".join(parts) or "không (như app)"


@dataclass
class UsedChunk:
    chunk_id: str
    airline: str
    category: str
    url: str
    title: str
    section: str
    rerank: float | None
    body: str                        # text + parent_text đã chuẩn hoá (so từ khoá)
    excerpt: str                     # đầu đoạn text (in ở mục câu trượt)
    label_match: bool = False        # cột phụ: trùng chunk_id / URL + mục "url+mục" đã duyệt
    covers: list[int] = field(default_factory=list)            # ý bắt buộc chunk chứa ĐỦ từ khoá (chỉ số CHÍNH)
    evidence_of: list[int] = field(default_factory=list)       # ý mà chunk là chunk chứng cứ (cột phụ)


@dataclass
class CaseResult:
    case: dict
    status: str
    seconds: float
    used: list[UsedChunk]
    metrics: dict
    query: str = ""                  # câu thực sự đưa vào retrieve (câu thô / extract_cache / --query-override)
    rerank_seconds: float = 0.0
    rerank_pairs: int = 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    cases = load_cases(Path(args.file), args.set, args.ids)
    if not cases:
        print("Không có câu nào khớp --set / --ids.")
        return 1
    settings = _settings(retrieval.current_settings(), args)
    experiment = Experiment(_weights(args.tier_weights), args.hide_list, args.use_extract_cache)
    if args.use_extract_cache:
        apply_extract_cache(cases, Path(args.extract_cache))
    if args.query_override:
        apply_query_override(cases, Path(args.query_override))
    install_rerank_timer()
    install_experiment(experiment)
    print(f"{len(cases)} câu ({args.set}); cấu hình {settings.as_dict()}; thử nghiệm: {experiment.describe()}")
    embeddings.warm_up()                              # nạp model trước → latency không tính thời gian nạp
    print(device_report())
    results = asyncio.run(run_all(cases, settings))
    stamp = f"{args.set}_{datetime.now():%Y%m%d_%H%M}"
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = build_report(results, settings, experiment, args.set)
    (out_dir / f"rag_eval_{stamp}.md").write_text(report, encoding="utf-8")
    write_details(results, out_dir / f"rag_eval_{stamp}.jsonl")
    print("\n" + report)
    print(f"Đã ghi {out_dir / f'rag_eval_{stamp}.md'} và .jsonl")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.evaluation.evaluate_retrieval_dev_set",
                                     description="Đánh giá truy xuất chính sách (chỉ đọc Qdrant, không gọi LLM)")
    parser.add_argument("--file", default=str(eval_paths.RAG_EVAL))
    parser.add_argument("--set", default="dev", choices=["dev", "test", "all"])
    parser.add_argument("--ids", help="vd rag-001,rag-017")
    parser.add_argument("--top-k", type=int)
    parser.add_argument("--candidates", type=int)
    parser.add_argument("--min-rerank", type=float)
    parser.add_argument("--max-per-url", type=int)
    backfill = parser.add_mutually_exclusive_group()   # lấy bù chunk bị chặn vì max_per_url (RAG_BACKFILL_PER_URL)
    backfill.add_argument("--backfill-per-url", dest="backfill_per_url", action="store_const", const=True)
    backfill.add_argument("--no-backfill-per-url", dest="backfill_per_url", action="store_const", const=False)
    title = parser.add_mutually_exclusive_group()
    title.add_argument("--rerank-with-title", dest="rerank_with_title", action="store_const", const=True)
    title.add_argument("--rerank-text-only", dest="rerank_with_title", action="store_const", const=False)
    parser.add_argument("--rel-threshold", type=float, metavar="α", help="0 = tắt")
    parser.add_argument("--tier-weights", help="vd policy=1,service=0.9,travel_tip=0.6")
    parser.add_argument("--hide-list", metavar="CSV")
    parser.add_argument("--use-extract-cache", action="store_true")
    parser.add_argument("--extract-cache", default=str(eval_paths.EXTRACT_CACHE))
    parser.add_argument("--query-override", metavar="JSONL",
                        help="dòng {id, normalized | query}: thay câu hỏi của id đó (ưu tiên hơn --use-extract-cache)")
    parser.add_argument("--out-dir", default=str(eval_paths.OUT_DIR))
    return parser


def load_cases(path: Path, split: str, ids: str | None) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if split != "all":
        cases = [case for case in cases if case["split"] == split]
    if ids:
        wanted = set(ids.split(","))
        cases = [case for case in cases if case["id"] in wanted]
    return cases


def _settings(base: retrieval.RetrievalSettings, args: argparse.Namespace) -> retrieval.RetrievalSettings:
    overrides = {"top_k": args.top_k, "candidates": args.candidates, "min_rerank": args.min_rerank,
                 "max_per_url": args.max_per_url, "rel_threshold": args.rel_threshold,
                 "rerank_with_title": args.rerank_with_title, "backfill_per_url": args.backfill_per_url}
    return replace(base, **{key: value for key, value in overrides.items() if value is not None})


def apply_extract_cache(cases: list[dict], path: Path) -> None:
    """Đặt case["query"] = câu node policy dựng sau extract thật (nếu có); câu không có / extract không ra task
    policy → giữ câu thô. In số câu được thay."""
    cached = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row.get("query"):
                cached[row["id"]] = row["query"]
    replaced = 0
    for case in cases:
        if case["id"] in cached:
            case["query"] = cached[case["id"]]
            replaced += 1
    print(f"--use-extract-cache: {replaced}/{len(cases)} câu dùng câu truy vấn sau extract ({path})")


def apply_query_override(cases: list[dict], path: Path) -> None:
    """Thay câu truy vấn theo file (vd data/eval/oracle_normalized.jsonl — cận trên của chuẩn hoá câu hỏi)."""
    overrides = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            text = row.get("normalized") or row.get("query")
            if text:
                overrides[row["id"]] = text
    replaced = 0
    for case in cases:
        if case["id"] in overrides:
            case["query"] = overrides[case["id"]]
            replaced += 1
    print(f"--query-override: {replaced}/{len(cases)} câu dùng câu trong {path}")


def device_report() -> str:
    """Thiết bị THẬT của 2 model sau khi nạp (EMBED_DEVICE / RERANK_DEVICE = auto có thể rơi về CPU khi hết VRAM)."""
    import torch      # đã nạp cùng model ở warm_up — import ở đây để --help không nạp torch
    reranker = embeddings.get_reranker()
    rerank_device = getattr(reranker, "device", None) or next(reranker.model.parameters()).device
    return (f"torch.cuda.is_available()={torch.cuda.is_available()} · embedder.device={embeddings.get_embedder().device}"
            f" · reranker.device={rerank_device} · VRAM {embeddings.vram_mb()} MB")


def _weights(value: str | None) -> dict[str, float]:
    if not value:
        return {}
    pairs = (item.split("=", 1) for item in value.split(",") if item.strip())
    return {category.strip(): float(weight) for category, weight in pairs}


# ── cờ thử nghiệm (monkeypatch trong tiến trình script) ──────────────────────────────────────────────────────

def install_rerank_timer() -> None:
    """Cộng thời gian model rerank (bọc trong cùng, sát embeddings.arerank) vào _rerank_seconds của câu đang chấm."""
    original_rerank = retrieval.arerank

    async def timed_rerank(query, docs, top_k):
        started = time.perf_counter()
        try:
            return await original_rerank(query, docs, top_k)
        finally:
            _rerank_seconds.append(time.perf_counter() - started)
            _rerank_pairs.append(len(docs))

    retrieval.arerank = timed_rerank


def install_experiment(experiment: Experiment) -> None:
    """Chỉ --tier-weights (cần payload của ứng viên → nhớ hit sau prune_chunks) và --hide-list (bộ lọc Qdrant) còn
    phải thay hàm; rerank kèm tiêu đề / ngưỡng tương đối đã là RetrievalSettings của app."""
    if experiment.tier_weights:
        original_prune, original_rerank = retrieval.prune_chunks, retrieval.arerank

        def prune_and_remember(hits, settings):
            unique = original_prune(hits, settings)
            _current_hits.set(unique)
            return unique

        async def weighted_rerank(query, docs, top_k):
            hits = _current_hits.get()
            ranked = await original_rerank(query, docs, top_k)
            if hits is None or len(hits) != len(docs):
                return ranked
            weighted = [(index, score * experiment.tier_weights.get((hits[index].payload or {}).get("category"), 1.0))
                        for index, score in ranked]
            return sorted(weighted, key=lambda item: item[1], reverse=True)

        retrieval.prune_chunks = prune_and_remember
        retrieval.arerank = weighted_rerank
    if experiment.hide_list:
        hide_conditions = load_hide_conditions(Path(experiment.hide_list))
        original_filter = kb_search.build_filter

        def filter_with_hidden(categories, airlines=None, scope=None):
            query_filter = original_filter(categories, airlines, scope)
            query_filter.must_not = list(query_filter.must_not or []) + hide_conditions
            return query_filter

        if hide_conditions:
            kb_search.build_filter = filter_with_hidden


def load_hide_conditions(path: Path) -> list:
    """Dòng CSV → điều kiện must_not (xem docstring đầu file). In số điều kiện mỗi loại để biết CSV đọc đúng cột."""
    point_ids, url_ids, urls, sections = [], [], [], []
    with path.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            point_id = (row.get("chunk_id") or row.get("point_id") or "").strip()
            url_id = (row.get("url_id") or "").strip()
            url = (row.get("url") or row.get("source_url") or "").strip()
            section = row.get("section")
            if point_id:
                point_ids.append(point_id)
            elif url_id.isdigit():
                url_ids.append(int(url_id))
            elif url and section is not None:
                sections.append((url, section))
            elif url:
                urls.append(url)
    conditions = []
    if point_ids:
        conditions.append(models.HasIdCondition(has_id=point_ids))
    if url_ids:
        conditions.append(models.FieldCondition(key="url_id", match=models.MatchAny(any=url_ids)))
    if urls:
        conditions.append(models.FieldCondition(key="source_url", match=models.MatchAny(any=urls)))
    for url, section in dict.fromkeys(sections):
        conditions.append(models.Filter(must=[
            models.FieldCondition(key="source_url", match=models.MatchValue(value=url)),
            models.FieldCondition(key="section", match=models.MatchValue(value=section))]))
    print(f"--hide-list: {len(point_ids)} point, {len(url_ids)} url_id, {len(urls)} URL, "
          f"{len(set(sections))} cặp URL + mục")
    return conditions


# ── chạy ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def run_all(cases: list[dict], settings: retrieval.RetrievalSettings) -> list[CaseResult]:
    """Tuần tự — latency từng câu không bị các câu khác chen GPU."""
    results = []
    for number, case in enumerate(cases, 1):
        results.append(await run_case(case, settings))
        if number % 20 == 0 or number == len(cases):
            print(f"  {number}/{len(cases)}")
    return results


async def run_case(case: dict, settings: retrieval.RetrievalSettings) -> CaseResult:
    # như policy_retrieval_node: phạm vi phát hiện trên chính câu truy vấn đưa vào retrieve
    query = case.get("query") or case["question"]
    _rerank_seconds.clear()
    _rerank_pairs.clear()
    started = time.perf_counter()
    result = await retrieval.retrieve(query, POLICY_CATEGORIES, case["airlines"], detect_scope(query),
                                      settings=settings)
    seconds = time.perf_counter() - started
    used = [candidate for candidate in result.candidates if candidate.used]
    used.sort(key=lambda candidate: candidate.rerank if candidate.rerank is not None else float("-inf"), reverse=True)
    chunks = [_used_chunk(candidate, case) for candidate in used[:EVAL_DEPTH]]
    return CaseResult(case, result.status, seconds, chunks, case_metrics(case, chunks, settings), query,
                      sum(_rerank_seconds), sum(_rerank_pairs))


def _used_chunk(candidate, case: dict) -> UsedChunk:
    chunk = UsedChunk(candidate.chunk_id, candidate.airline or "", candidate.category or "", candidate.url or "",
                      candidate.title or "", candidate.section or "", candidate.rerank,
                      normalize_text(f"{candidate.text}\n{candidate.parent_text or ''}"),
                      " ".join((candidate.text or "").split())[:EXCERPT_CHARS])
    chunk.label_match = any(_same_chunk(chunk, item) for item in case.get("relevant") or [])
    for index, point in enumerate(case.get("must_include") or []):
        if _has_keywords(chunk, point):
            chunk.covers.append(index)
        if chunk.chunk_id in (point.get("evidence_chunk_ids") or []):
            chunk.evidence_of.append(index)
    return chunk


def _same_chunk(chunk: UsedChunk, item: dict) -> bool:
    if item.get("chunk_id") and item["chunk_id"] == chunk.chunk_id:
        return True
    return bool(chunk.url) and chunk.url == item.get("url") and \
        normalize_text(chunk.section) == normalize_text(item.get("section") or "")


def _has_keywords(chunk: UsedChunk, point: dict) -> bool:
    keywords = point.get("keywords") or []
    return bool(keywords) and all(normalize_text(keyword) in chunk.body for keyword in keywords)


# ── chỉ số ────────────────────────────────────────────────────────────────────────────────────────────────────

def case_metrics(case: dict, chunks: list[UsedChunk], settings: retrieval.RetrievalSettings) -> dict:
    """None = chỉ số không áp dụng cho câu này (câu không có đáp án / không có ý bắt buộc không tính Hit, Recall)."""
    answerable = case.get("answerable_airlines") or []
    points = case.get("must_include") or []
    metrics: dict = {key: None for key, _label in METRIC_COLUMNS}
    if answerable and points:
        first = next((rank for rank, chunk in enumerate(chunks, 1) if chunk.covers), None)
        for depth in HIT_DEPTHS:
            metrics[f"hit{depth}"] = float(first is not None and first <= depth)
        metrics["mrr"] = 1.0 / first if first else 0.0
        covered = {index for chunk in chunks for index in chunk.covers}
        metrics["recall"] = len(covered) / len(points)
        metrics["missing_points"] = [point["point"] for index, point in enumerate(points) if index not in covered]
        by_evidence = {index for chunk in chunks for index in chunk.evidence_of}
        metrics["recall_evidence"] = len(by_evidence) / len(points)
        if chunks:
            metrics["precision"] = sum(1 for chunk in chunks if chunk.covers) / len(chunks)
    if answerable and case.get("relevant"):
        metrics["hit5_label"] = float(any(chunk.label_match for chunk in chunks[:LABEL_HIT_DEPTH]))
    metrics["no_data"] = {}                        # hãng → (có đáp án?, có chunk đạt ngưỡng?)
    for airline in case["airlines"]:
        passed = any(chunk.airline == airline and chunk.rerank is not None and chunk.rerank >= settings.min_rerank
                     for chunk in chunks)
        metrics["no_data"][airline] = (airline in answerable, passed)
    return metrics


def summarize(results: list[CaseResult]) -> dict:
    row = {"n": len(results)}
    for key, _label in METRIC_COLUMNS:
        values = [result.metrics[key] for result in results if result.metrics.get(key) is not None]
        row[key] = (statistics.fmean(values), len(values)) if values else None
    pairs = [pair for result in results for pair in result.metrics["no_data"].values()]
    absent = [passed for has_answer, passed in pairs if not has_answer]
    present = [passed for has_answer, passed in pairs if has_answer]
    row["no_data_ok"] = (sum(1 for passed in absent if not passed) / len(absent), len(absent)) if absent else None
    row["false_no_data"] = (sum(1 for passed in present if not passed) / len(present), len(present)) if present else None
    seconds = sorted(result.seconds for result in results)
    row["latency"] = (statistics.median(seconds), _percentile(seconds, LATENCY_PERCENTILE)) if seconds else None
    return row


def _percentile(sorted_values: list[float], percent: int) -> float:
    index = min(len(sorted_values) - 1, max(0, round(percent / 100 * len(sorted_values) + 0.5) - 1))
    return sorted_values[index]


# ── báo cáo ───────────────────────────────────────────────────────────────────────────────────────────────────

def build_report(results: list[CaseResult], settings, experiment: Experiment, split: str) -> str:
    lines = [f"# Đánh giá truy xuất — tập {split}, {datetime.now():%d/%m/%Y %H:%M}", "",
             f"- Cấu hình: `{settings.as_dict()}`", f"- Thử nghiệm: {experiment.describe()}",
             f"- Danh sách chấm: chunk được dùng (context), xếp theo rerank, tối đa {EVAL_DEPTH}. Ô = giá trị (số câu áp dụng).",
             f"- Lỗi truy xuất: {sum(1 for r in results if r.status == 'error')} câu.",
             f"- Thiết bị: {device_report()}",
             f"- Model rerank: {rerank_timing(results)}", ""]
    header = ["Nhóm", "n", *(label for _key, label in METRIC_COLUMNS), "Đúng 'không có DL'", "Báo thiếu sai",
              "Latency TV / p90 (s)"]
    lines += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines.append(_table_row("**Tất cả**", summarize(results)))
    for title, key_of in (("Hãng", lambda case: "+".join(case["airlines"])), ("Nhóm câu", lambda case: case["group"])):
        lines.append(f"| *{title}* |" + " |" * (len(header) - 1))
        for key in dict.fromkeys(key_of(result.case) for result in results):
            lines.append(_table_row(key, summarize([r for r in results if key_of(r.case) == key])))
    lines += worst_cases_section(results)
    lines += ["", "## Câu thiếu ý bắt buộc trong top-10", ""]
    for result in results:
        missing = result.metrics.get("missing_points") or []
        if missing:
            lines.append(f"- {result.case['id']} ({result.case['group']}) {result.case['question']}: " + "; ".join(missing))
    return "\n".join(lines) + "\n"


def rerank_timing(results: list[CaseResult]) -> str:
    seconds = sorted(r.rerank_seconds for r in results)
    return (f"trung vị {statistics.median(seconds):.3f} s / câu · p{LATENCY_PERCENTILE} "
            f"{_percentile(seconds, LATENCY_PERCENTILE):.3f} s · TB {statistics.fmean(seconds):.3f} s · "
            f"TB {statistics.fmean(r.rerank_pairs for r in results):.1f} cặp / câu "
            f"(max_length {embeddings.get_reranker().max_length}, batch {config.RAG_RERANK_BATCH}, "
            f"fp16 {config.RAG_RERANK_FP16}).")


def worst_cases_section(results: list[CaseResult]) -> list[str]:
    """Câu có đáp án trượt tệ nhất: Recall@10 thấp nhất → MRR thấp nhất → Hit@5; in top chunk lấy được."""
    scored = [result for result in results if result.metrics.get("recall") is not None]
    scored.sort(key=lambda r: (r.metrics["recall"], r.metrics["mrr"], r.metrics["hit5"], r.case["id"]))
    lines = ["", f"## {WORST_CASES} câu trượt tệ nhất (top-{WORST_CHUNKS} chunk được dùng)", ""]
    for result in scored[:WORST_CASES]:
        case, metrics = result.case, result.metrics
        lines.append(f"### {case['id']} ({case['group']}, {'+'.join(case['airlines'])}) — Recall {metrics['recall']:.2f}, "
                     f"MRR {metrics['mrr']:.2f}")
        lines.append(f"- Câu: {case['question']}")
        if result.query != case["question"]:
            lines.append(f"- Câu truy vấn (sau extract): {result.query}")
        lines.append("- Ý thiếu: " + ("; ".join(metrics.get("missing_points") or []) or "-"))
        for rank, chunk in enumerate(result.used[:WORST_CHUNKS], 1):
            mark = f" ✔ý{[i + 1 for i in chunk.covers]}" if chunk.covers else ""
            where = " › ".join(part for part in (chunk.title[:60], chunk.section[:60]) if part)   # mục rỗng: không "›"
            lines.append(f"  {rank}. [{chunk.airline}/{chunk.category}] rerank {_score(chunk.rerank)} · {where}{mark}")
            lines.append(f"     “{chunk.excerpt}”")
        if not result.used:
            lines.append("  (không có chunk nào được dùng)")
    return lines


def _score(value) -> str:
    return "-" if value is None else f"{value:.3f}"


def _table_row(name: str, row: dict) -> str:
    cells = [name, str(row["n"])]
    for key, _label in METRIC_COLUMNS:
        cells.append(_ratio(row[key]))
    cells += [_ratio(row["no_data_ok"]), _ratio(row["false_no_data"])]
    cells.append(f"{row['latency'][0]:.2f} / {row['latency'][1]:.2f}" if row["latency"] else "-")
    return "| " + " | ".join(cells) + " |"


def _ratio(value) -> str:
    return "-" if value is None else f"{value[0]:.2f} ({value[1]})"


def write_details(results: list[CaseResult], path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        for result in results:
            row = {"id": result.case["id"], "group": result.case["group"], "question": result.case["question"],
                   "query": result.query, "airlines": result.case["airlines"], "status": result.status,
                   "seconds": round(result.seconds, 3), "rerank_seconds": round(result.rerank_seconds, 3),
                   "rerank_pairs": result.rerank_pairs,
                   "metrics": {key: value for key, value in result.metrics.items() if key != "no_data"},
                   "no_data": result.metrics["no_data"],
                   "used": [{"chunk_id": chunk.chunk_id, "airline": chunk.airline, "category": chunk.category,
                             "url": chunk.url, "title": chunk.title, "section": chunk.section,
                             "rerank": chunk.rerank, "covers": chunk.covers, "evidence_of": chunk.evidence_of,
                             "label_match": chunk.label_match} for chunk in result.used]}
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    sys.exit(main())
