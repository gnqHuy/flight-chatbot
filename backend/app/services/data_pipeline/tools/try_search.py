"""
Thử tìm kiếm trên kho tri thức đã index (giống node chatbot: hybrid dense + sparse → rerank) để đánh giá chất lượng.

    python -m app.services.data_pipeline.tools.try_search "trẻ em dưới 2 tuổi giá vé bao nhiêu"
    python -m app.services.data_pipeline.tools.try_search "hành lý xách tay" --airline VJ --top 8
    python -m app.services.data_pipeline.tools.try_search --file cau_hoi.txt          # mỗi dòng 1 câu hỏi
    python -m app.services.data_pipeline.tools.try_search "..." --category policy service --full

In mỗi kết quả: thứ hạng sau rerank, điểm rerank, điểm hybrid (thứ hạng trước rerank), hãng, mục, URL, đoạn đầu.
Không ghi gì vào DB.
"""
import argparse
import asyncio

from app.ai_orchestrator.rag.embeddings import arerank
from app.ai_orchestrator.rag.kb_search import POLICY_CATEGORIES, detect_scope, hybrid_search


async def search(q: str, airlines: list[str] | None, categories: list[str], top: int, full: bool) -> None:
    scope = detect_scope(q)
    hits = await hybrid_search(q, categories, airlines, scope, limit=30)
    print(f"\n{'═' * 110}\nHỎI: {q}   (phạm vi: {scope or 'không lọc'}, {len(hits)} ứng viên)")
    if not hits:
        print("  (không có kết quả)")
        return
    texts = [(h.payload or {}).get("text", "") for h in hits]
    ranked = await arerank(q, texts, top)
    for rank, (i, score) in enumerate(ranked, 1):
        p = hits[i].payload or {}
        where = " > ".join(x for x in [p.get("title"), p.get("section")] if x)
        print(f"\n  #{rank}  rerank {score:.3f} · hybrid #{i + 1}  [{p.get('airline')} · {p.get('category')} · "
              f"{p.get('scope')}]  {where}\n      {p.get('source_url')}")
        body = texts[i] if full else texts[i][:300].replace("\n", " ") + ("…" if len(texts[i]) > 300 else "")
        print("      " + body.replace("\n", "\n      "))


def main() -> None:
    ap = argparse.ArgumentParser(description="Thử tìm kiếm trên kho tri thức")
    ap.add_argument("query", nargs="?")
    ap.add_argument("--file", help="file câu hỏi, mỗi dòng 1 câu")
    ap.add_argument("--airline", nargs="*", help="lọc hãng, vd VN VJ")
    ap.add_argument("--category", nargs="*", default=POLICY_CATEGORIES, help="mặc định: các loại của node chính sách")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--full", action="store_true", help="in đủ nội dung chunk")
    a = ap.parse_args()
    qs = [a.query] if a.query else []
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            qs += [line.strip() for line in f if line.strip() and not line.startswith("#")]
    if not qs:
        ap.error("cần câu hỏi hoặc --file")
    airlines = [x.upper() for x in a.airline] if a.airline else None

    async def run():
        for q in qs:
            await search(q, airlines, a.category, a.top, a.full)

    asyncio.run(run())


if __name__ == "__main__":
    main()
