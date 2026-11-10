"""
Chạy thử truy vấn của node chính sách (policy_retrieval_node) trên kho đã index và in TỪNG BƯỚC:

    1. Chuẩn bị:  câu hỏi → phạm vi (nội địa/quốc tế), hãng, bộ lọc Qdrant
    2. Từ khoá:   token sparse (BM25) của câu hỏi
    3. Embed:     vector dense (thời gian, số chiều)
    4. Dense:     top-N chỉ theo vector ngữ nghĩa (điểm cosine)
    5. Sparse:    top-N chỉ theo từ khoá (điểm BM25) + token nào khớp trong chunk
    6. Hybrid:    gộp RRF (đúng hàm hybrid_search của node) + thứ hạng ở dense / sparse
    7. Rerank:    cross-encoder chấm lại, ngưỡng MIN_RERANK_SCORE, chọn TOP_K
    8. Node:      chạy policy_retrieval_node thật → đoạn ngữ cảnh đưa cho LLM trả lời

Không ghi gì vào DB / Qdrant. Model embed + rerank load 1 lần (không tính vào thời gian từng câu).

    python -m app.services.data_pipeline.tools.trace_query                       # bộ câu hỏi mẫu (30 trang policy)
    python -m app.services.data_pipeline.tools.trace_query "trẻ em dưới 2 tuổi giá vé bao nhiêu" --airline VN
    python -m app.services.data_pipeline.tools.trace_query --file cau_hoi.txt    # mỗi dòng: [HÃNG |] câu hỏi
    python -m app.services.data_pipeline.tools.trace_query ... --top 8 --full --out trace.txt
"""
import argparse
import asyncio
import contextlib
import sys
import time

from qdrant_client import models

from app.ai_orchestrator.graph.nodes import policy_retrieval_node as pol
from app.ai_orchestrator.rag import embeddings as emb
from app.ai_orchestrator.rag import kb_search as kbs
from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, DENSE, SPARSE
from app.ai_orchestrator.rag.sparse import query_sparse, tokens

# (hãng, câu hỏi) — viết theo nội dung các trang policy trong mẫu 30 trang
SAMPLE_QUESTIONS = [
    ("VN", "Trẻ em dưới 2 tuổi mua vé online được tính giá bao nhiêu?"),
    ("VN", "Đặt vé trực tuyến được tối đa bao nhiêu hành khách một lần?"),
    ("VN", "Muốn hoàn vé tự nguyện thì làm thế nào?"),
    ("VN", "Làm thủ tục trực tuyến bằng ứng dụng VNeID như thế nào?"),
    ("VN", "Sky Sofa là gì, mua ở đâu?"),
    ("VN", "Nôi cho em bé trên máy bay áp dụng cho bé bao nhiêu kg?"),
    ("VJ", "Chuyến bay bị hủy thì được bồi thường bao nhiêu tiền?"),
    ("VJ", "Chuyến bay chậm 3 tiếng thì hành khách được phục vụ gì?"),
    ("VJ", "Bảo hiểm hành lý HDI giá bao nhiêu?"),
    ("VJ", "Hành lý bị thất lạc ở sân bay thì phải làm gì?"),
    ("VJ", "Người cao tuổi có được ưu đãi giá vé không?"),
    ("VJ", "Mua trước hành lý ký gửi như thế nào?"),
    ("QH", "Phụ nữ mang thai đi máy bay cần điều kiện gì?"),
    ("QH", "Trẻ em đi một mình có được không?"),
    ("QH", "Hành lý xách tay được mang bao nhiêu kg?"),
    ("QH", "Hoàn vé về E-voucher mất bao lâu?"),
    ("QH", "Phòng chờ thương gia của Bamboo ở đâu?"),
    ("QH", "Mua vé bằng tiền và điểm thưởng như thế nào?"),
    (None, "Hành lý đặc biệt như dụng cụ thể thao gửi thế nào?"),
    (None, "Chuyến bay quốc tế bị hủy được bồi thường bao nhiêu?"),
]

W = 110


def _short(s: str, n: int) -> str:
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _where(p: dict) -> str:
    """Mục trước, trang sau (tiêu đề trang thường dài và giống nhau)."""
    title = (p.get("title") or "").split("|")[-1].strip()
    return f"{p.get('section')} « {title}" if p.get("section") else title


def _row(rank: int, score: float, p: dict, extra: str = "") -> str:
    return (f"    #{rank:<2} {score:8.4f}  {p.get('airline', '?'):2} {p.get('category', ''):9.9} "
            f"{_short(_where(p), 62):62}{extra}")


async def trace(q: str, airline: str | None, top: int, full: bool) -> dict:
    t_all = time.perf_counter()
    airlines = [airline] if airline else None
    print(f"\n{'═' * W}\nHỎI: {q}" + (f"   [hãng {airline}]" if airline else "   [mọi hãng]"))

    # 1. chuẩn bị
    scope = kbs.detect_scope(q)
    flt = kbs.build_filter(kbs.POLICY_CATEGORIES, airlines, scope)
    print(f"\n[1] Chuẩn bị\n    phạm vi: {scope or 'không lọc'} · hãng: {airlines or 'tất cả'} · "
          f"loại: {', '.join(kbs.POLICY_CATEGORIES)} · còn hạn (valid_until_int ≥ hôm nay)")

    # 2. từ khoá (sparse)
    toks = sorted(set(tokens(q)))
    idx, val = query_sparse(q)
    print(f"\n[2] Từ khoá sparse (BM25) — {len(toks)} token, mỗi token trọng số 1 (IDF do Qdrant tính):\n    "
          + ", ".join(toks))

    # 3. embed
    t = time.perf_counter()
    vec = await kbs.aembed_query(q)
    t_embed = time.perf_counter() - t
    print(f"\n[3] Embed dense: {t_embed * 1000:.0f} ms · {len(vec)} chiều · "
          f"đầu vector [{', '.join(f'{x:.3f}' for x in vec[:4])}, …]")

    client = kbs.get_async_client()

    # 4. dense
    t = time.perf_counter()
    dense = (await client.query_points(COLLECTION_NAME, query=vec, using=DENSE, query_filter=flt,
                                       limit=top, with_payload=True)).points
    t_dense = time.perf_counter() - t
    print(f"\n[4] Chỉ dense (ngữ nghĩa, cosine) — {t_dense * 1000:.0f} ms")
    for r, h in enumerate(dense, 1):
        print(_row(r, h.score, h.payload or {}))

    # 5. sparse
    t = time.perf_counter()
    sparse = (await client.query_points(COLLECTION_NAME, query=models.SparseVector(indices=idx, values=val),
                                        using=SPARSE, query_filter=flt, limit=top, with_payload=True)).points \
        if idx else []
    t_sparse = time.perf_counter() - t
    print(f"\n[5] Chỉ sparse (từ khoá, BM25) — {t_sparse * 1000:.0f} ms")
    for r, h in enumerate(sparse, 1):
        hit = sorted(set(toks) & set(tokens((h.payload or {}).get("text", ""))))
        print(_row(r, h.score, h.payload or {}, f"  khớp: {_short(', '.join(hit), 40)}"))

    # 6. hybrid (đúng hàm node dùng)
    t = time.perf_counter()
    hits = await kbs.hybrid_search(q, kbs.POLICY_CATEGORIES, airlines, scope, limit=pol.CANDIDATES)
    t_hybrid = time.perf_counter() - t
    d_rank = {str(h.id): i for i, h in enumerate(dense, 1)}
    s_rank = {str(h.id): i for i, h in enumerate(sparse, 1)}
    print(f"\n[6] Hybrid RRF (hybrid_search, {len(hits)} ứng viên, gồm cả embed lại) — {t_hybrid * 1000:.0f} ms"
          f"\n    điểm RRF do Qdrant tính chỉ từ THỨ HẠNG ở 2 danh sách (chunk đứng cao ở cả hai → điểm cao nhất)"
          f"\n    cột phải: hạng ở dense / sparse (– = ngoài top {top} đã in ở bước 4–5)")
    for r, h in enumerate(hits[:top], 1):
        hid = str(h.id)
        print(_row(r, h.score, h.payload or {}, f"  D{d_rank.get(hid, '–')} / S{s_rank.get(hid, '–')}"))

    # 7. rerank
    seen, uniq = set(), []
    for h in hits:
        c = ((h.payload or {}).get("text") or "").strip()
        if c and c not in seen:
            seen.add(c)
            uniq.append(h)
    t = time.perf_counter()
    ranked = await pol.arerank(q, [h.payload["text"] for h in uniq], len(uniq))
    t_rerank = time.perf_counter() - t
    chosen = [i for i, s in ranked[: pol.TOP_K] if s >= pol.MIN_RERANK_SCORE] or [i for i, _ in ranked[:2]]
    print(f"\n[7] Rerank cross-encoder — {len(uniq)} chunk (sau bỏ trùng), {t_rerank * 1000:.0f} ms · "
          f"giữ TOP_K={pol.TOP_K}, điểm ≥ {pol.MIN_RERANK_SCORE}")
    for r, (i, s) in enumerate(ranked[:top], 1):
        h = uniq[i]
        mark = "✔ dùng" if i in chosen else ""
        print(_row(r, s, h.payload or {}, f"  (hybrid #{i + 1}) {mark}"))
        if full and i in chosen:
            print("         " + _short((h.payload or {}).get("text", ""), 400))

    # 8. node thật
    t = time.perf_counter()
    state = {"tasks": [], "user_message": q,
             "search_filters": {"preferred_airlines": [airline]} if airline else {}}
    out = await pol.policy_retrieval_node(state)
    t_node = time.perf_counter() - t
    ctx = (out.get("node_results") or [""])[0]
    print(f"\n[8] policy_retrieval_node — {t_node * 1000:.0f} ms · ngữ cảnh đưa cho LLM: {len(ctx):,} ký tự")
    shown = ctx if full or len(ctx) <= 1500 else ctx[:1500] + "\n… (thêm --full để in hết)"
    print("    " + shown.replace("\n", "\n    "))

    best = uniq[ranked[0][0]].payload if ranked else {}
    return {"q": q, "airline": airline or "*", "top1": _where(best or {}), "top1_airline": (best or {}).get("airline"),
            "rerank": ranked[0][1] if ranked else None, "n_used": len(chosen),
            "ms": {"embed": t_embed, "hybrid": t_hybrid, "rerank": t_rerank, "node": t_node,
                   "total": time.perf_counter() - t_all}}


def summary(rows: list[dict]) -> None:
    print(f"\n{'═' * W}\nTÓM TẮT ({len(rows)} câu)\n"
          f"  {'HÃNG':4} {'RERANK':>7} {'DÙNG':>4} {'EMBED':>6} {'HYBRID':>7} {'RERANK':>7} {'NODE':>6}  TOP-1 / CÂU HỎI")
    for r in rows:
        ms = {k: f"{v * 1000:.0f}" for k, v in r["ms"].items()}
        warn = "  ⚠ hãng khác" if r["airline"] != "*" and r["top1_airline"] != r["airline"] else ""
        print(f"  {r['airline']:4} {r['rerank'] if r['rerank'] is None else round(r['rerank'], 3):>7} "
              f"{r['n_used']:>4} {ms['embed']:>6} {ms['hybrid']:>7} {ms['rerank']:>7} {ms['node']:>6}  "
              f"{_short(r['top1'], 55)}{warn}\n{'':45}↳ {_short(r['q'], 60)}")
    low = [r for r in rows if r["rerank"] is not None and r["rerank"] < 0.3]
    if low:
        print(f"\n  {len(low)} câu có điểm rerank top-1 < 0.3 (có thể chưa có trang trả lời, hoặc tìm sai) — xem chi tiết ở trên.")


class _Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)

    def flush(self):
        for st in self.streams:
            st.flush()


def main() -> None:
    ap = argparse.ArgumentParser(description="Chạy thử truy vấn node chính sách, in từng bước")
    ap.add_argument("query", nargs="?")
    ap.add_argument("--airline", help="VN / VJ / QH (bỏ trống = mọi hãng)")
    ap.add_argument("--file", help="file câu hỏi; mỗi dòng 'VN | câu hỏi' hoặc chỉ 'câu hỏi'")
    ap.add_argument("--top", type=int, default=6, help="số dòng in ở mỗi bước (mặc định 6)")
    ap.add_argument("--full", action="store_true", help="in đủ ngữ cảnh + nội dung chunk được dùng")
    ap.add_argument("--out", help="ghi thêm toàn bộ log ra file này")
    a = ap.parse_args()

    if a.query:
        qs = [(a.airline.upper() if a.airline else None, a.query)]
    elif a.file:
        qs = []
        with open(a.file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                code, _, q = line.partition("|") if "|" in line else ("", "", line)
                qs.append(((code.strip().upper() or None) if q else None, (q or code).strip()))
    else:
        qs = SAMPLE_QUESTIONS

    t = time.perf_counter()
    emb.get_embedder()
    emb.get_reranker()
    print(f"Load model embed + rerank: {time.perf_counter() - t:.1f} s (1 lần, không tính vào từng câu)")

    async def run():
        rows = []
        for code, q in qs:
            rows.append(await trace(q, code, a.top, a.full))
        summary(rows)

    with contextlib.ExitStack() as stack:
        if a.out:
            f = stack.enter_context(open(a.out, "w", encoding="utf-8"))
            stack.enter_context(contextlib.redirect_stdout(_Tee(sys.stdout, f)))
        asyncio.run(run())


if __name__ == "__main__":
    main()
