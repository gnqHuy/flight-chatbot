# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# Backend chatbot hãng bay (khoá luận)

Chatbot RAG cho 3 hãng: VN (Vietnam Airlines), VJ (Vietjet), QH (Bamboo Airways). FastAPI + PostgreSQL + Qdrant
(+ Redis), LangGraph điều phối. Frontend Next.js ở `../frontend`.
Người dùng nói tiếng Việt → trả lời tiếng Việt, GIẢI THÍCH rõ vì sao sửa (không chỉ đưa code).

## Chạy & test
```
docker compose -f ../docker-compose.yml up -d     # postgres (pgvector) :5432, redis :6379, qdrant :6333
python run_dev.py                                  # server :8000, KHÔNG dùng `uvicorn app.main:app` (xem dưới)
python -m pytest tests/ -v                         # pytest.ini: test_*.py + e2e_*.py; test kb tự skip
# test kb (XOÁ bảng pipeline) — CHỈ trên DB flight_chatbot_test (chưa tạo, 12/11/2026), KHÔNG BAO GIỜ flight_chatbot:
ALLOW_DESTRUCTIVE_TESTS=1 DATABASE_URL=<…/flight_chatbot_test> python -m pytest tests/ -v
python -m pytest tests/e2e_admin_phase1.py -v -k <tên_test>                 # chạy 1 test
cd ../frontend && npm run dev                      # / npm run build, npm run lint
```
`.env` bắt buộc: `OPENAI_API_KEY`, `DUFFEL_ACCESS_TOKEN` (tìm chuyến bay), `SECRET_KEY`, `DATABASE_URL`;
tuỳ chọn `CHECKPOINT_DATABASE_URL`, `CORS_ORIGINS`, `ADMIN_EMAILS` (nâng lên admin mỗi lần khởi động).

## Quy ước bắt buộc
### An toàn dữ liệu (ưu tiên cao nhất)
- KHÔNG BAO GIỜ chạy test với `ALLOW_DESTRUCTIVE_TESTS=1`, `admin reset` (trước là tools/reset_tables), hay lệnh
  DROP/TRUNCATE trên DB `flight_chatbot` (DB trong `.env` — dữ liệu pipeline THẬT). Chỉ được chạy trên
  `flight_chatbot_test`.
- Trước khi chạy bất cứ thứ gì có thể xoá / ghi đè dữ liệu pipeline (vd `run … --force`, `run promo` không `--page`,
  `inspect extract --save`, test kb): hỏi người dùng trước.
- Khi người dùng đang chạy pipeline: chỉ chạy unit test có mock (không e2e, không lệnh `dp run`).
- Test kb (`tests/e2e_kb_pipeline.py`) DROP + tạo lại 5 bảng pipeline (`crawler_urls`, `crawler_staging`,
  `kb_chunks`, `flight_promotions`, `pipeline_runs`) của DB trong `DATABASE_URL`; Qdrant dùng `:memory:`.
  Không có `ALLOW_DESTRUCTIVE_TESTS=1` → test kb tự skip.

### Khác
- Trước khi XOÁ dữ liệu / URL / file: liệt kê ra cho người dùng duyệt trước.
- Không ghi log ra file trong pipeline. Không in / commit mật khẩu, `OPENAI_API_KEY` (ví dụ lệnh: dùng `***`).
- Thử extract không thêm URL vào DB: `dp inspect extract` KHÔNG kèm `--save`.
- Windows: psycopg async (checkpointer LangGraph) cần SelectorEventLoop, Playwright cần ProactorEventLoop
  (đã xử lý trong `run_dev.py`, `tests/conftest.py::selector_event_loop` — đừng đặt SelectorEventLoop toàn cục).
- Dùng Git Bash; không có `psql` → query bằng pgAdmin hoặc script Python.
- Không có Alembic: `main.py` chạy `create_all` + `ALTER TABLE ... IF NOT EXISTS` bằng tay. `create_all` không sửa
  bảng đã có → đổi cột bảng pipeline thì chạy `python -m app.services.data_pipeline admin reset --yes` (XOÁ bảng).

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
  bảng `flight_promotions` theo `url_id`.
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
- Test: 43/43 qua (kb e2e + admin + cli/parsing/inspect promos). `tests/` bị `.gitignore` (dòng 67 file gốc)
  — CỐ Ý, không đưa test vào repo; đừng `git add -f` test.

## Việc còn mở
1. Chạy thử khuyến mãi VJ, QH (`dp promo list VJ QH --html`), sửa selector / PROMO_PATH nếu thiếu; rồi `run promo`
   để tắt 391 URL khuyến mãi cũ từ jsonl.
2. Node policy (đề xuất, chưa duyệt): rerank chậm 25–63 s/câu trên CPU → rerank 12 ứng viên, max_length 512;
   chọn chunk: luôn giữ hybrid #1 + ngưỡng tương đối ≥ 30% điểm cao nhất (3–6 chunk) thay MIN_RERANK_SCORE 0.05;
   dọn URL VJ trùng newweb/www; xem trang VJ "Mua trước hành lý" (chunk điểm ~0).
3. gpt-4o-mini đôi khi không tách section theo mục đánh số / bảng → cân nhắc tách chunk theo mục đánh số hoặc
   đổi gpt-4.1-mini.
4. Refactor pipeline theo `REFACTOR_PLAN.md` (nhánh `refactor/pipeline-cli`): G1–G5 xong (lệnh cũ
   `….run`, `….tools.*`, `….discovery.*` đã bỏ). Còn G6 (tuỳ chọn): API admin chạy nền `pipeline.run_promo`,
   xem tiến độ qua `pipeline_runs.stage_stats`.
