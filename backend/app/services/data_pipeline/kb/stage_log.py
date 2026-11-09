"""
Ghi kết quả từng bước của pipeline ra crawler_logs/kb_runs/<thời điểm>_<run id>/ để soát bằng mắt.

Pipeline vẫn chạy và lưu DB như bình thường; module này chỉ ĐỌC lại những gì bước vừa ghi vào DB/Qdrant
(lọc theo crawler_staging.updated_at >= lúc bắt đầu bước) và xuất ra file. Bật mặc định, tắt bằng --no-stage-log.

    run.log                    toàn bộ log console của lần chạy
    01_import.json             số URL theo tầng sau khi import
    02_fetch.jsonl             mỗi URL: phương thức tải, HTTP, kích thước file gốc, lỗi
    03_extract.jsonl           mỗi URL: trạng thái, lý do bỏ, chỉ số (độ dài, mật độ link, số câu, ảnh, trùng)
    03_extract/<id>.txt        văn bản đã trích (đúng thứ đưa cho LLM)
    04_format.jsonl            mỗi URL: trạng thái, token, kết quả kiểm tra số liệu, số section
    04_format/<id>.json        JSON LLM trả về + validation
    05_chunk.jsonl             mỗi chunk: section, token, text, parent_text, embed_text, metadata
    05_promotions.jsonl        dòng flight_promotions được ghi
    00_sample.json             (--sample) URL nào được chọn, vì sao; số URL chưa tải theo nhóm
    00_stats.json              thống kê từng bước (như pipeline_runs.stage_stats)
    06_index.jsonl             mỗi point Qdrant: id, số chiều dense, số token sparse, payload chính
    06_index_pages.jsonl       trạng thái từng URL sau bước index (INDEXED / SKIPPED EXPIRED)
    summary.md                 bảng tổng dạng text
    report.html                ★ trang trực quan: phễu, bảng URL tô màu, bấm từng URL xem văn bản/LLM/chunk/Qdrant
"""
import json
import logging
import os
from datetime import datetime, timezone

from sqlmodel import Session, select

from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk
from app.services.data_pipeline.kb.config import CRAWLER_LOG_DIR

logger = logging.getLogger("kb")


def _default(o):
    if isinstance(o, datetime):
        return o.isoformat()
    return str(o)


class StageLogger:
    def __init__(self, run_id: str, codes: list[str]):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.dir = os.path.join(CRAWLER_LOG_DIR, "kb_runs", f"{stamp}_{run_id[:8]}")
        os.makedirs(self.dir, exist_ok=True)
        self.codes = codes
        self.started: dict[str, datetime] = {}
        self.seen_urls: dict[int, dict] = {}        # url_id → dòng cho summary.md
        self.stats: dict[str, dict] = {}
        self._fh = logging.FileHandler(os.path.join(self.dir, "run.log"), encoding="utf-8")
        self._fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
        logging.getLogger().addHandler(self._fh)
        if logging.getLogger().level > logging.INFO:
            logging.getLogger().setLevel(logging.INFO)
        logger.info("Log từng bước: %s", os.path.abspath(self.dir))

    # ── tiện ích ────────────────────────────────────────────────────────────
    def _path(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def _jsonl(self, name: str, rows: list[dict]) -> None:
        with open(self._path(name), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False, default=_default) + "\n")

    def _touched(self, s: Session, stage: str) -> list[tuple[CrawlerStaging, CrawlerUrl]]:
        t0 = self.started[stage]
        q = (select(CrawlerStaging, CrawlerUrl).join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id)
             .where(CrawlerStaging.updated_at >= t0).order_by(CrawlerUrl.id))
        return [(st, u) for st, u in s.exec(q).all() if u.airline.code in self.codes]

    @staticmethod
    def _base(u: CrawlerUrl) -> dict:
        return {"url_id": u.id, "url": u.url, "airline": u.airline.code, "tier": u.tier, "tier_rule": u.tier_rule,
                "title": u.title}

    def _note(self, u: CrawlerUrl, stage: str, value: str) -> None:
        row = self.seen_urls.setdefault(u.id, {"url": u.url, "tier": u.tier, "airline": u.airline.code})
        row[stage] = value

    # ── gọi từ run.py ──────────────────────────────────────────────────────
    def before(self, stage: str) -> None:
        self.started[stage] = datetime.now(timezone.utc)

    def sample(self, info: list[dict], n: int, seed: int) -> None:
        sizes: dict[str, int] = {}
        for r in info:
            sizes[f"{r['airline']}/{r['tier']}"] = r["group_size"]
        with open(self._path("00_sample.json"), "w", encoding="utf-8") as f:
            json.dump({"n": n, "seed": seed, "group_sizes": sizes, "picked": info}, f, ensure_ascii=False, indent=2,
                      default=_default)

    def after(self, stage: str, s: Session, stats: dict) -> None:
        s.expire_all()
        self.stats[stage] = stats
        with open(self._path("00_stats.json"), "w", encoding="utf-8") as f:
            json.dump(self.stats, f, ensure_ascii=False, indent=2, default=_default)
        try:
            getattr(self, f"_log_{stage}")(s, stats)
        except Exception:  # noqa: BLE001 — log hỏng không được làm hỏng pipeline
            logger.exception("[stage_log] không ghi được log bước %s", stage)

    def close(self, s: Session, report_text: str) -> None:
        self._write_summary(report_text)
        try:
            from app.services.data_pipeline.kb.stage_report import build
            logger.info("Mở báo cáo trực quan: %s", os.path.abspath(build(self.dir)))
        except Exception:  # noqa: BLE001
            logger.exception("[stage_log] không dựng được report.html")
        logging.getLogger().removeHandler(self._fh)
        self._fh.close()

    # ── từng bước ──────────────────────────────────────────────────────────
    def _log_import(self, s: Session, stats: dict) -> None:
        by_tier: dict[str, dict] = {}
        for u in s.exec(select(CrawlerUrl)).all():
            if u.airline.code not in self.codes:
                continue
            d = by_tier.setdefault(u.tier or "?", {"total": 0, "active": 0})
            d["total"] += 1
            d["active"] += int(bool(u.is_active))
        with open(self._path("01_import.json"), "w", encoding="utf-8") as f:
            json.dump({"stats": stats, "by_tier": by_tier}, f, ensure_ascii=False, indent=2, default=_default)

    def _log_fetch(self, s: Session, stats: dict) -> None:
        rows = []
        for st, u in self._touched(s, "fetch"):
            size = os.path.getsize(st.html_path) if st.html_path and os.path.exists(st.html_path) else None
            rows.append({**self._base(u), "status": st.status,
                         "method": st.fetch_method, "http": st.http_status, "final_url": st.final_url,
                         "file": st.html_path, "gz_bytes": size, "error": st.error_message})
            self._note(u, "fetch", st.status if st.status == "ERROR" else f"{st.fetch_method} {st.http_status}")
        self._jsonl("02_fetch.jsonl", rows)

    def _log_extract(self, s: Session, stats: dict) -> None:
        os.makedirs(self._path("03_extract"), exist_ok=True)
        rows = []
        for st, u in self._touched(s, "extract"):
            rows.append({**self._base(u), "status": st.status,
                         "skip_reason": st.skip_reason, "text_len": st.text_len, "link_density": st.link_density,
                         "n_sentences": st.n_sentences, "n_images": st.n_images,
                         "duplicate_of_url_id": st.duplicate_of_url_id, "error": st.error_message})
            if st.extracted_text:
                with open(self._path(f"03_extract/{u.id}.txt"), "w", encoding="utf-8") as f:
                    f.write(f"# URL: {u.url}\n# Tầng: {u.tier} | Trạng thái: {st.status} {st.skip_reason or ''}\n\n")
                    f.write(st.extracted_text)
            self._note(u, "extract", f"{st.status} {st.skip_reason or ''}".strip() + f" ({st.text_len or 0} ký tự)")
        self._jsonl("03_extract.jsonl", rows)

    def _log_format(self, s: Session, stats: dict) -> None:
        os.makedirs(self._path("04_format"), exist_ok=True)
        rows = []
        for st, u in self._touched(s, "format"):
            doc = st.formatted or {}
            rows.append({**self._base(u), "status": st.status,
                         "skip_reason": st.skip_reason, "model": st.format_model, "tokens": st.tokens_used,
                         "n_sections": len(doc.get("sections") or []), "has_promo": bool(doc.get("promo")),
                         "validation": st.validation, "error": st.error_message})
            with open(self._path(f"04_format/{u.id}.json"), "w", encoding="utf-8") as f:
                json.dump({"url": u.url, "formatted": doc, "validation": st.validation}, f,
                          ensure_ascii=False, indent=2, default=_default)
            self._note(u, "format", f"{st.status} {st.skip_reason or ''}".strip()
                       + f" ({len(doc.get('sections') or [])} section, {st.tokens_used or 0} token)")
        self._jsonl("04_format.jsonl", rows)

    def _log_chunk(self, s: Session, stats: dict) -> None:
        t0 = self.started["chunk"]
        chunks = s.exec(select(KbChunk).where(KbChunk.created_at >= t0)
                        .where(KbChunk.airline.in_(self.codes))
                        .order_by(KbChunk.url_id, KbChunk.chunk_index)).all()
        self._jsonl("05_chunk.jsonl", [{
            "chunk_id": c.id, "url_id": c.url_id, "tier": c.tier, "chunk_index": c.chunk_index,
            "section": c.section_path, "tokens": c.token_count, "valid_until": c.valid_until,
            "text": c.text, "parent_text": c.parent_text, "embed_text": c.embed_text, "metadata": c.meta,
        } for c in chunks])
        url_ids = {c.url_id for c in chunks}
        promos = s.exec(select(FlightPromotion).where(FlightPromotion.url_id.in_(url_ids))).all() if url_ids else []
        self._jsonl("05_promotions.jsonl", [p.model_dump() for p in promos])
        per_url: dict[int, int] = {}
        for c in chunks:
            per_url[c.url_id] = per_url.get(c.url_id, 0) + 1
        for st, u in self._touched(s, "chunk"):
            self._note(u, "chunk", f"{per_url.get(u.id, st.n_chunks or 0)} chunk")

    def _log_index(self, s: Session, stats: dict) -> None:
        from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
        touched = self._touched(s, "index")
        url_ids = [u.id for _, u in touched]
        chunks = s.exec(select(KbChunk).where(KbChunk.url_id.in_(url_ids))
                        .where(KbChunk.indexed_at.is_not(None))).all() if url_ids else []
        rows = []
        if chunks:
            points = get_client().retrieve(COLLECTION_NAME, ids=[str(c.id) for c in chunks],
                                           with_payload=True, with_vectors=True)
            for p in points:
                vec = p.vector or {}
                dense, sparse = vec.get("dense"), vec.get("sparse")
                pl = p.payload or {}
                rows.append({"point_id": p.id, "url_id": pl.get("url_id"), "tier": pl.get("tier"),
                             "airline": pl.get("airline"), "scope": pl.get("scope"),
                             "section": pl.get("section"), "valid_until_int": pl.get("valid_until_int"),
                             "dense_dim": len(dense) if dense else 0,
                             "sparse_nnz": len(sparse.indices) if sparse is not None else 0,
                             "text_preview": (pl.get("text") or "")[:160]})
        order = {str(c.id): (c.url_id, c.chunk_index) for c in chunks}
        rows.sort(key=lambda r: order.get(str(r["point_id"]), (0, 0)))
        self._jsonl("06_index.jsonl", rows)
        self._jsonl("06_index_pages.jsonl", [{**self._base(u), "status": st.status, "skip_reason": st.skip_reason}
                                             for st, u in touched])
        n_by_url: dict[int, int] = {}
        for r in rows:
            n_by_url[r["url_id"]] = n_by_url.get(r["url_id"], 0) + 1
        for st, u in touched:
            self._note(u, "index", f"{st.status} {st.skip_reason or ''}".strip() + f" ({n_by_url.get(u.id, 0)} point)")

    # ── tổng kết ───────────────────────────────────────────────────────────
    def _write_summary(self, report_text: str) -> None:
        cols = ["fetch", "extract", "format", "chunk", "index"]
        lines = [f"# Kết quả chạy pipeline — {os.path.basename(self.dir)}", "",
                 "| # | Hãng | Tầng | URL | " + " | ".join(cols) + " |",
                 "|---|---|---|---|" + "---|" * len(cols)]
        for i, (uid, r) in enumerate(sorted(self.seen_urls.items()), 1):
            lines.append(f"| {i} | {r['airline']} | {r['tier']} | {r['url']} | "
                         + " | ".join(r.get(c, "—") for c in cols) + " |")
        lines += ["", "## Báo cáo trạng thái toàn kho", "", "```", report_text, "```", "",
                  "Chi tiết: 02_fetch.jsonl … 06_index.jsonl; văn bản trích ở 03_extract/, JSON LLM ở 04_format/."]
        with open(self._path("summary.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        logger.info("Đã ghi log từng bước: %s", os.path.abspath(self.dir))