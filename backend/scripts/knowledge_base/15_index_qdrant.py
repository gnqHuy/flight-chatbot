"""
scripts/knowledge_base/15_index_qdrant.py — giai đoạn E4 (28/11/2026, người dùng duyệt): nạp kho mới vào 3 collection Qdrant thử nghiệm.

    EMBED_DEVICE=cuda KB_DIR=data/kb python -m scripts.knowledge_base.15_index_qdrant [a] [b] [c]      # không ghi biến thể → cả 3

Đọc data/kb/chunks/e3_chunks.jsonl. Mỗi biến thể chuỗi embed 1 collection (dense AITeamVN/Vietnamese_Embedding +
sparse BM25 tự viết rag/sparse.py, avgdl tính lại trên chuỗi của biến thể; truy vấn RRF như kb_search):
  a — airline_kb_vi_v2_a: header + summary trang + nội dung
  b — airline_kb_vi_v2_b: header + context_line + nội dung
  c — airline_kb_vi_v2_c: context_line + nội dung
Chuỗi rerank (retrieval.rerank_document, rerank kèm tiêu đề): "<tiêu đề> > <path>\n<nội dung>"; b, c thêm
context_line trước nội dung (payload rerank_context). Payload giữ đúng các trường retrieval đang đọc (text = nội dung,
title, section, source_url, airline, category, scope, valid_until_int, url_id) + trường kho mới (header, path, tier,
page_type, topic, topics, source, effective_from / to, alt_urls, prompt_version, context_line, content_hash,
embed_variant…).
Văn bản luật (airline "chung") nạp 2 point: 1 cho VN, 1 cho VJ (cùng content_hash) — retrieval lọc / gom theo hãng; luật
áp cho mọi hãng. category "policy" (page_type vẫn "legal") để nằm trong POLICY_CATEGORIES.
CHỈ tạo lại 3 collection airline_kb_vi_v2_[abc]; KHÔNG đụng airline_kb_vi. Ghi báo cáo data/kb_stats/2026-11-28/e4_index.md.
"""
import json
import os
import sys
import time
import uuid

from scripts.paths import DATA

CHUNK_DIR = DATA / "kb" / "chunks"
REPORT = DATA / "kb_stats" / "2026-11-28" / "e4_index.md"      # ghi đè mỗi lần chạy (chỉ các biến thể vừa nạp)
VARIANTS = ("a", "b", "c")
COLLECTION_PREFIX = "airline_kb_vi_v2_"
PROTECTED_COLLECTION = "airline_kb_vi"          # collection chatbot đang dùng — không bao giờ xoá / ghi
LEGAL_AIRLINES = ("VN", "VJ")
LEGAL_CATEGORY = "policy"
LEGAL_DOC_TYPE = "legal"           # = retrieval.LEGAL_DOC_TYPE
UPSERT_BATCH = 64
POINT_NAMESPACE = uuid.UUID("7d3f6a2e-1b4c-4e8a-9f20-5c6b7a8d9e01")
KEYWORD_FIELDS = ("airline", "category", "scope", "content_hash", "page_type", "topic")
INTEGER_FIELDS = ("url_id", "valid_until_int", "tier")


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb")
        return 1
    from app.ai_orchestrator.rag.qdrant_store import get_client

    chunks = [json.loads(line) for line in open(CHUNK_DIR / "e3_chunks.jsonl", encoding="utf-8")]
    records = expand_legal(chunks)
    client = get_client()
    lines = ["# E4 — nạp 3 biến thể chuỗi embed\n",
             f"Chunk E3: {len(chunks)}; point / collection: {len(records)} (chunk luật nạp cho cả VN và VJ)\n",
             "| Collection | Chuỗi embed | Point | Thời gian embed | Thời gian nạp tổng |", "|---|---|---|---|---|"]
    for variant in [item for item in argv if item in VARIANTS] or VARIANTS:
        name = COLLECTION_PREFIX + variant
        started = time.time()
        embed_seconds = index_variant(client, name, variant, records)
        count = client.count(name).count
        total = time.time() - started
        lines.append(f"| {name} | {VARIANT_LABELS[variant]} | {count} | {embed_seconds:.0f} s | {total:.0f} s |")
        print(f"  {name}: {count} point, embed {embed_seconds:.0f} s, tổng {total:.0f} s", flush=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


VARIANT_LABELS = {"a": "header + summary + nội dung", "b": "header + context_line + nội dung",
                  "c": "context_line + nội dung"}


def embed_text(record: dict, variant: str) -> str:
    if variant == "a":
        return f"{record['header']}\n{record['summary']}\n{record['content']}"
    if variant == "b":
        return f"{record['header']}\n{record['context_line']}\n{record['content']}"
    return f"{record['context_line']}\n{record['content']}"


def expand_legal(chunks: list[dict]) -> list[dict]:
    """Chunk luật → 1 bản / hãng (VN, VJ); chunk khác giữ nguyên. point_id ổn định theo (chunk id, hãng)."""
    records = []
    for chunk in chunks:
        if chunk["airline"] != "chung":
            records.append({**chunk, "point_id": chunk["id"], "law_scope": None})
            continue
        for airline in LEGAL_AIRLINES:
            point_id = str(uuid.uuid5(POINT_NAMESPACE, f"{chunk['id']}#{airline}"))
            records.append({**chunk, "airline": airline, "point_id": point_id, "law_scope": "chung"})
    return records


def payload_of(record: dict, variant: str) -> dict:
    from app.services.data_pipeline.config import NO_EXPIRY

    effective_to = record.get("effective_to")
    payload = {
        # trường retrieval / kb_search đang đọc
        "chunk_id": record["id"], "text": record["content"], "title": record["title"],
        "section": " › ".join(record["path"]), "source_url": record["url"], "airline": record["airline"],
        "category": LEGAL_CATEGORY if record["page_type"] == "legal" else record["page_type"],
        "scope": record.get("scope") or "unknown",
        "valid_until_int": int(effective_to.replace("-", "")) if effective_to else NO_EXPIRY,
        "url_id": record.get("url_id"), "hidden": False,
        # văn bản luật: retrieval gom vào mục "QUY ĐỊNH CHUNG" (không theo hãng) — 28/11/2026
        "doc_type": LEGAL_DOC_TYPE if record["page_type"] == "legal" else None,
        # trường kho mới
        "header": record["header"], "path": record["path"], "tier": record["tier"], "page_type": record["page_type"],
        "topic": record["topic"], "topics": record.get("topics") or [record["topic"]], "source": record["source"],
        "effective_from": record.get("effective_from"), "effective_to": effective_to,
        "alt_urls": record.get("alt_urls") or [], "prompt_version": record["prompt_version"],
        "context_line": record.get("context_line") or "", "summary": record.get("summary") or "",
        "content_hash": record["content_hash"], "embed_variant": variant, "law_scope": record["law_scope"],
        "expiry_review": bool((record.get("extra") or {}).get("expiry_review")),
    }
    for key in ("so_hieu", "ngay_hieu_luc", "pdf_file"):
        if (record.get("extra") or {}).get(key):
            payload[key] = record["extra"][key]
    if variant in ("b", "c") and record.get("context_line"):
        payload["rerank_context"] = record["context_line"]
    return payload


def index_variant(client, name: str, variant: str, records: list[dict]) -> float:
    """Tạo lại collection `name` rồi nạp; trả số giây embed dense."""
    from qdrant_client import models

    from app.ai_orchestrator.rag.embeddings import EMBED_DIM, embed_documents
    from app.ai_orchestrator.rag.qdrant_store import DENSE, SPARSE
    from app.ai_orchestrator.rag.sparse import avg_len, doc_sparse

    if not name.startswith(COLLECTION_PREFIX) or name == PROTECTED_COLLECTION:
        raise SystemExit(f"Từ chối ghi collection {name}")
    if client.collection_exists(name):
        client.delete_collection(name)
    client.create_collection(
        name, vectors_config={DENSE: models.VectorParams(size=EMBED_DIM, distance=models.Distance.COSINE)},
        sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)})
    for field_name in KEYWORD_FIELDS:
        client.create_payload_index(name, field_name=field_name, field_schema=models.PayloadSchemaType.KEYWORD)
    for field_name in INTEGER_FIELDS:
        client.create_payload_index(name, field_name=field_name, field_schema=models.PayloadSchemaType.INTEGER)
    texts = [embed_text(record, variant) for record in records]
    started = time.time()
    vectors = embed_documents(texts)
    embed_seconds = time.time() - started
    avgdl = avg_len(texts)
    for start in range(0, len(records), UPSERT_BATCH):
        points = []
        for record, text, dense in zip(records[start:start + UPSERT_BATCH], texts[start:start + UPSERT_BATCH],
                                       vectors[start:start + UPSERT_BATCH]):
            indices, values = doc_sparse(text, avgdl)
            points.append(models.PointStruct(id=record["point_id"], payload=payload_of(record, variant), vector={
                DENSE: dense, SPARSE: models.SparseVector(indices=indices, values=values)}))
        client.upsert(name, points=points, wait=True)
    return embed_seconds


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
