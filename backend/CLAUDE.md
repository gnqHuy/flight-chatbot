# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## ⚠ An toàn dữ liệu — BẮT BUỘC
- DB `flight_chatbot` là dữ liệu thật (kết quả crawl/format tốn nhiều giờ và token). KHÔNG BAO GIỜ chạy trên nó: DROP / TRUNCATE / DELETE hàng loạt, `tools/reset_tables`, test có tính phá huỷ, hay đặt `ALLOW_DESTRUCTIVE_TESTS`.
- Không chạy lệnh pipeline (`run …`, `promo …`, index…) trên DB thật trừ khi tôi yêu cầu rõ ràng.
- Thay đổi schema chỉ theo kiểu ADD COLUMN / CREATE TABLE IF NOT EXISTS; không xoá/đổi kiểu cột có dữ liệu. Nếu buộc phải làm khác → DỪNG và hỏi tôi.
- Trước bất kỳ thao tác nào có thể xoá/ghi đè dữ liệu: hỏi tôi trước, đề xuất lệnh backup (`docker exec flight_chatbot_v2 pg_dump -U postgres -d flight_chatbot -Fc -f …`) và đợi tôi xác nhận.
- Tôi có thể đang chạy pipeline ở terminal khác: không bật server/worker, không nạp model embedding, không chạy job nặng nếu tôi chưa đồng ý.
- Kiểm thử: theo "Quy ước kiểm thử" ở dưới.

(`tools/reset_tables` nay là `python -m app.services.data_pipeline admin reset`: DB tên không chứa "test" → cảnh báo đỏ,
in số dòng từng bảng, bắt gõ lại tên DB ở terminal tương tác; `admin.reset_tables()` gọi thẳng cũng raise. Đừng gỡ.)

## Quy ước kiểm thử
- Người kiểm thử chính là người dùng, test thực tế qua giao diện / luồng chạy. `tests/` chỉ là công cụ phụ để Claude tự
  kiểm tra code vừa sửa, KHÔNG commit (`tests/` nằm trong `.gitignore`).
- Chỉ viết / chạy test KHÔNG đụng dữ liệu thật: unit test với mock (DB, Redis, Qdrant, Duffel, LLM đều giả hoặc
  in-memory). Không cần test cho mọi thứ — chỉ khi giúp xác nhận luồng hàm chạy trơn tru.
- Ưu tiên kiểm tra: import được, `python -m py_compile` / pyflakes sạch, `npx tsc --noEmit` và `npm run build` ở
  frontend, test mock nếu có.
- Sau khi sửa: báo người dùng các bước tự test thực tế (lệnh chạy, màn hình cần mở, kết quả mong đợi).

# Backend chatbot hãng bay (khoá luận)

Chatbot RAG cho 3 hãng: VN (Vietnam Airlines), VJ (Vietjet), QH (Bamboo Airways). FastAPI + PostgreSQL + Qdrant
(+ Redis), LangGraph điều phối. Frontend Next.js ở `../frontend`.
Người dùng nói tiếng Việt → trả lời tiếng Việt, GIẢI THÍCH rõ vì sao sửa (không chỉ đưa code).

## Chạy & test
```
docker compose -f ../docker-compose.yml up -d     # postgres (pgvector) :5432, redis :6379, qdrant :6333
python run_dev.py                                  # server :8000, KHÔNG dùng `uvicorn app.main:app` (xem dưới)
python -m pytest tests/ -q                         # chỉ test mock (không đụng DB / Redis / Qdrant / LLM thật)
python -m pytest tests/test_cli.py -v -k <tên_test>                         # chạy 1 test
cd ../frontend && npx tsc --noEmit && npm run build   # / npm run dev, npm run lint
```
`.env` bắt buộc: `OPENAI_API_KEY`, `DUFFEL_ACCESS_TOKEN` (tìm chuyến bay), `SECRET_KEY`, `DATABASE_URL`;
tuỳ chọn `CHECKPOINT_DATABASE_URL`, `CORS_ORIGINS`, `ADMIN_EMAILS` (nâng lên admin mỗi lần khởi động).

## Quy ước khác
- Trước khi XOÁ dữ liệu / URL / file: liệt kê ra cho người dùng duyệt trước.
- Không ghi log ra file trong pipeline. Không in / commit mật khẩu, `OPENAI_API_KEY` (ví dụ lệnh: dùng `***`).
- Thử extract không thêm URL vào DB: `dp inspect extract` KHÔNG kèm `--save`.
- Windows: psycopg async (checkpointer LangGraph) cần SelectorEventLoop, Playwright cần ProactorEventLoop
  (đã xử lý trong `run_dev.py` — đừng đặt SelectorEventLoop toàn cục).
- Dùng Git Bash; không có `psql` → query bằng pgAdmin hoặc script Python.
- Không có Alembic: `main.py` chạy `create_all` + `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` bằng tay. `create_all`
  không sửa bảng đã có. Đổi / xoá cột có dữ liệu → DỪNG, hỏi người dùng (xem "An toàn dữ liệu").

## Quy ước viết code dễ đọc
- Tên biến nói rõ nó là gì: `session`, `url_row`, `staging`, `promo` — không dùng `s`, `u`, `st`, `p`, `a`, `fp`
  (trừ biến đếm vòng lặp ngắn như `i`).
- Mỗi hàm làm 1 việc; hàm dài → tách hàm con có tên mô tả việc nó làm.
- Không nhồi điều kiện lồng nhau / comprehension phức tạp vào 1 dòng — tách if/else hoặc đặt thành hàm.
- Hằng số có tên + comment lý do; không để số "thần kỳ" giữa code.
- Comment giải thích VÌ SAO (quyết định, ngoại lệ của từng hãng), không lặp lại việc code đang làm. Giữ mọi comment
  "vì sao" đang có (lịch sử lỗi, lý do chọn ngưỡng…) khi viết lại.
- Đầu mỗi file: docstring ngắn — file làm gì, ở bước nào của luồng, đọc gì và ghi gì (bảng / file).
- Dữ liệu có cấu trúc truyền qua nhiều hàm → `@dataclass` thay cho dict.
- Đọc từ trên xuống: hàm công khai / hàm chính ở đầu file, hàm phụ bên dưới theo thứ tự được gọi.
- Tên hàm/biến tiếng Anh; comment, docstring, log tiếng Việt.
- Import ở đầu file. Ngoại lệ (phải có comment lý do): `cli.py` — module nặng / cần .env import ở NHỮNG DÒNG ĐẦU
  của hàm lệnh (import hết lên đầu: `--help` 4,7 s thay vì 0,2 s, lỗi khi thiếu .env); `pipeline._run_stage` —
  chạy 1 bước không nạp thư viện bước khác; thư viện nặng chỉ dùng ở nhánh hiếm; tránh vòng phụ thuộc.
  Hàm test cần thay (monkeypatch, vd `promo_lists.acollect`) → gọi qua tên module, không `from … import hàm`.
- Viết lại cho dễ đọc thì KHÔNG đổi: logic, ngưỡng, config, prompt (PROMPT_VERSION), câu chữ log / output CLI,
  schema DB, payload Qdrant, định dạng URL popup `…/monthly-offers#<slug>`.

## Luồng chat (runtime) — `app/ai_orchestrator/`
`POST /api/v1/conversations/...` → `services/chat_service.py` → LangGraph `graph/flight_graph.py`
(checkpointer Postgres, `app.state.flight_graph`, chạy qua `tracing/trace_collector.run_with_trace`).
- `extract_intent` tách câu hỏi thành danh sách `tasks`; `route_tasks` lần lượt chuyển tới node theo `ChatIntent`:
  `search_flights` (Duffel), `filter_sort_flights`, `analyze_flights`, `policy_retrieval`, `promo_retrieval`
  (file `pomo_retrieval_node.py`), hết task → `final_response`.
- Chọn chuyến bay dùng interrupt → client gọi `/{conversation_id}/resume` với `selected_flight_ids`.
- RAG: `rag/kb_search.py::hybrid_search` trên Qdrant (dữ liệu do pipeline dưới đây tạo); promo lấy thêm
  bảng `flight_promotions` theo `url_id`. Lõi chọn chunk + dựng context: `rag/retrieval.py::retrieve` — node policy /
  promo CHỈ dựng câu truy vấn rồi gọi hàm này; trang admin Thử truy vấn (`/admin/playground`) dùng chung (sửa ở đây là
  đổi cả chatbot). `final_response_node.generate_reply` = phần gọi LLM, playground dùng lại.
- Feedback 👎 → test case: rag → `eval_cases` (source=feedback, `source_ref` = id feedback); intent →
  `app/scripts/datasets/golden_feedback.json` (định dạng golden, intent viết hoa).
- Admin API ở `api/routes/admin/*`, `admin_crawler.py`; phân quyền `api/permissions.py` (cột `users.role`).

## Pipeline kho tri thức — `app/services/data_pipeline/`
`discovery` → `import` → `fetch` → `extract` → `format` (LLM) → `chunk` → `index` (Qdrant).
- `discovery/categorize.py`: `category_of` phân loại URL (RULES, NEWS_*, GUIDE, KEYWORD_FALLBACK, tiêu đề bỏ dấu).
  Cột `crawler_urls.category` (trước tên là tier; đã bỏ tier_rule).
- `config.py`: `PIPELINE_CATEGORIES` (KHÔNG có promotion), `FORMAT_PART_CHARS=6000`, `FORMAT_RETRY_PART_CHARS=2500`,
  `FORMAT_RETRY_MIN_CHARS=1500`, `LENGTH_RATIO_RANGE=(0.6, 2.5)`.
- `parsing.py` (HTML → dòng, dùng chung fetch/extract/vision/tools): `MAIN_SELECTORS` theo hãng
  (VJ: `.MuiGrid-container:has(h1)`), `SHARED_BLOCKS["VN"]` bỏ header/footer/popup AEM. VN dùng experience fragment
  cho CẢ nội dung (`site/fare-conditions/…`) → `is_content_fragment`: chỉ bỏ fragment có tên (sau `/site/` trong đường
  dẫn `/content/experience-fragments/`) khớp `header|footer|nav|menu|search|popup|more-support`; fragment không có
  đường dẫn (form khảo sát, ô đặt vé, đăng nhập) vẫn bỏ. `steps/extractor.py`: lọc,
  chỉ số, lý do bỏ (HUB/EMPTY/IMAGE_ONLY/DUPLICATE), trang chỉ có ảnh → vision. `storage.py`: đọc/ghi HTML gốc `.gz`.
- Module khác chỉ import hàm công khai (không `_x`); `parsing`/`storage` không import ngược `steps/*`.
- `steps/formatter.py` + `steps/prompts.py` (PROMPT_VERSION `kb-format-v5-promo-required`) + `app/schemas/kb_format.py`:
  gpt-4o-mini structured output, KHÔNG được tóm tắt bớt nội dung; trang dài chia phần, kết quả ngắn < 0.6 → chia
  nhỏ hơn và format lại. Validate chỉ còn `length_ratio`, `llm_empty_long_page`, `from_image` (đã bỏ kiểm số).
  Trang khuyến mãi dùng `PromoPageDoc`: `promo` BẮT BUỘC, đứng trước `sections`.
- `steps/chunker.py`: chunk theo section; trang khuyến mãi → 1 dòng `flight_promotions` (LLM không điền promo →
  tạo từ tiêu đề + "Thời gian áp dụng: dd/mm/yyyy – dd/mm/yyyy").
- `steps/indexer.py`: Qdrant hybrid (dense `AITeamVN/Vietnamese_Embedding` + sparse BM25), RRF, rerank
  `AITeamVN/Vietnamese_Reranker` (cần `sentencepiece`).
- Mọi bước nhận `--category`; `--force` để làm lại trang đã xử lý.
- Điều phối: `pipeline.py` (`run_stages`, `run_promo`, `pick_sample`, ghi `pipeline_runs`) — không in, trả `RunResult`.
  Mọi bước có chữ ký `Bước(session, opts: PipelineOptions, run_id)` + `.run()` (`options.py`). `categories=None`:
  fetch → `PIPELINE_CATEGORIES`, các bước sau → KHÔNG lọc (gồm cả promotion). Báo cáo: `report.py` + `render.py`.

Lệnh hay dùng — MỘT cửa vào `python -m app.services.data_pipeline <nhóm> <lệnh>` (viết tắt `dp`; `dp --help`):
```
dp run all --sample 30 --category policy
dp report
dp inspect page <phần URL> --show          # vì sao NEEDS_REVIEW (--needs-review: mọi trang)
dp inspect extract URL… [--debug]          # thử fetch + extract, không ghi DB (trừ --save)
dp inspect search "câu hỏi" --airline VN
dp inspect trace "câu hỏi" --out trace.txt  # rerank chậm: ~1,5–3 phút/câu trên CPU
dp discover crawl|categorize|compare …
```
3 lớp: logic (`steps/`, `discovery/`, `inspect/` — chỉ đọc, trả dataclass; `admin.py` — reset bảng) →
`pipeline.py` (điều phối) → `cli.py` (DUY NHẤT dùng argparse / print / logging.basicConfig; chữ in ở `render.py`).
Thêm lệnh mới: hàm trả dữ liệu ở module logic + hàm `render.*_text` + handler trong `cli.COMMANDS`
(`tests/test_cli.py` tự kiểm `--help` mọi lệnh). Điểm RRF hay hoà nhau → thứ tự hybrid giữa 2 chunk cùng điểm
KHÔNG cố định giữa các lần gọi.

Chạy nền từ admin (không RQ): `pipeline_runs` là hàng đợi. API `/api/v1/admin/pipeline/*` (`api/routes/admin/pipeline.py`)
chỉ ghi dòng `queued`; worker `dp worker` (tiến trình riêng) lấy ra chạy bằng CÙNG hàm `pipeline.run_stage_list` /
`run_promo`. `run_queue.py`: enqueue / claim (SKIP LOCKED) / huỷ / run mất heartbeat > 2 phút → failed; mỗi lúc 1 run
(cả CLI `run` cũng bị chặn → 409 / thông báo). `run_control.py`: log INFO+ → `pipeline_events`, heartbeat 10 s,
`progress`, huỷ giữa các lô (`report_progress` / `cancel_requested` / `raise_if_cancelled` trong steps). Trạng thái:
queued → running → completed | failed | cancelled (Ctrl+C: interrupted). `--url-id` / `url_ids` lọc MỌI bước
(khác `only_ids` chỉ lọc fetch).

Admin đợt 2: `/admin/kb` (URL, trace `inspect/url_trace.py`, text tay, rerun, review-queue) và `/admin/promotions`.
Text tay: `manual.write_manual_text` (chung với `scripts/import_manual_faq.py`, script KHÔNG khoá) → `crawler_staging.locked`:
fetch / extract / promo inline bỏ qua. Sửa khuyến mãi → `flight_promotions.manual_overrides` (`promo_overrides.py`):
chunker trộn vào doc trước khi chunk + ghi đè lại dòng sau khi điền từ LLM. Ẩn (`visibility.py`): chunk ẩn khi URL tắt
hoặc khuyến mãi `hidden` → `meta.hidden` + payload Qdrant; `kb_search.build_filter` có `must_not hidden=true`.
Cột mới thêm ở `app/database/schema_patches.py` (server, worker, mọi lệnh CLI mở DB đều gọi).

## Luồng khuyến mãi riêng — `discovery/promo_lists.py`
Khuyến mãi KHÔNG đi luồng chính. `run promo` đọc trang danh sách khuyến mãi (`PROMO_LIST_PAGES`), lấy:
- TRANG: thẻ có link trang đích → fetch như thường (VN: trang đích ở `/vi-vn/<slug>`, `/vi-sg/<slug>`…).
- POPUP (VN): thẻ chỉ có "Xem chi tiết" → nội dung lấy từ JSON `data-promotion` (`shortDescription`), lưu thành
  `crawler_urls.kind="inline"`, URL `.../monthly-offers#<slug>`, HTML ghi sẵn → fetch bỏ qua. Popup dài
  (≥ 500 ký tự) dù có trang đích (Mandai, Phố Xưa) → lấy cả hai. Lọc hết hạn theo `effectiveEndDate`.
- Selector thẻ phải HẸP (selector rộng từng dính 125 link menu). VJ/QH: link phải khớp `PROMO_PATH`.
- Khuyến mãi không còn trên trang danh sách → tắt + xoá chunk, điểm Qdrant, dòng `flight_promotions`
  (trừ khi chạy `--page`, hoặc trang danh sách không trả về gì).
```
dp promo list VJ QH --html                  # chạy thử, không ghi DB
dp run promo                                # đủ luồng 3 hãng
dp run promo --airline VN --page https://www.vietnamairlines.com/vn/vi/monthly-offers
dp promo status VN [--full --off --url X --dump promo.json]
dp promo check-vn [--html FILE --show --db] # đối chiếu từng thẻ trang VN với code
```
Test offline: `tests/test_inspect_promos.py` dùng `tests/fixtures/vn_monthly_offers.html` (cắt từ trang thật 11/2026).

## Trạng thái (10/11/2026)
- VN monthly-offers: chạy thật OK — 21 trang + 13 popup, 35 dòng `flight_promotions`, index xong.
- Test: chỉ test mock trong `tests/` (gitignore, không commit). Đã xoá test phá DB (e2e_kb_pipeline,
  e2e_admin_phase1) 12/11/2026 — người dùng tự test thực tế.

## Việc còn mở
1. Chạy thử khuyến mãi VJ, QH (`dp promo list VJ QH --html`), sửa selector / PROMO_PATH nếu thiếu; rồi `run promo`
   để tắt 391 URL khuyến mãi cũ từ jsonl.
2. Node policy (đề xuất, chưa duyệt): rerank chậm 25–63 s/câu trên CPU → rerank 12 ứng viên, max_length 512;
   chọn chunk: luôn giữ hybrid #1 + ngưỡng tương đối ≥ 30% điểm cao nhất (3–6 chunk) thay MIN_RERANK_SCORE 0.05;
   dọn URL VJ trùng newweb/www; xem trang VJ "Mua trước hành lý" (chunk điểm ~0).
3. gpt-4o-mini đôi khi không tách section theo mục đánh số / bảng → cân nhắc tách chunk theo mục đánh số hoặc
   đổi gpt-4.1-mini.
4. Admin Đợt 1–2 (nhánh `feat/admin-1-pipeline`, `feat/admin-2-kb`): backend xong; còn giao diện admin (frontend).
