# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## ⚠ An toàn dữ liệu — BẮT BUỘC
- DB `flight_chatbot` là dữ liệu thật (kết quả crawl/format tốn nhiều giờ và token). KHÔNG BAO GIỜ chạy trên nó: DROP / TRUNCATE / DELETE hàng loạt, `tools/reset_tables`, test có tính phá huỷ, hay đặt `ALLOW_DESTRUCTIVE_TESTS`.
- Không chạy pipeline (xếp run trên /admin/pipeline, bật `worker`, index…) trên DB thật trừ khi tôi yêu cầu rõ ràng.
- Thay đổi schema chỉ theo kiểu ADD COLUMN / CREATE TABLE IF NOT EXISTS; không xoá/đổi kiểu cột có dữ liệu. Nếu buộc phải làm khác → DỪNG và hỏi tôi.
- Trước bất kỳ thao tác nào có thể xoá/ghi đè dữ liệu: hỏi tôi trước, đề xuất lệnh backup (`docker exec flight_chatbot_v2 pg_dump -U postgres -d flight_chatbot -Fc -f …`) và đợi tôi xác nhận.
- Tôi có thể đang chạy pipeline ở terminal khác: không bật server/worker, không nạp model embedding, không chạy job nặng nếu tôi chưa đồng ý.
- Kiểm thử: theo "Quy ước kiểm thử" ở dưới.

(`tools/reset_tables.py` — lệnh `python -m app.services.data_pipeline.tools.reset_tables [--qdrant] --yes`: DB tên không chứa "test" → cảnh
báo đỏ, in số dòng từng bảng, bắt gõ lại tên DB ở terminal tương tác; `reset_tables()` gọi thẳng cũng raise. Đừng gỡ.)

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
tuỳ chọn `CHECKPOINT_DATABASE_URL`, `CORS_ORIGINS`, `ADMIN_EMAILS` (nâng lên admin mỗi lần khởi động),
`EMBED_DEVICE` / `RERANK_DEVICE` = auto | cuda | cpu (`rag/embeddings.py`: GPU fp16, hết VRAM → CPU fp32; server
nạp sẵn 2 model lúc khởi động). torch phải là bản CUDA (xem `requirements.txt`).

## Quy ước khác
- Trước khi XOÁ dữ liệu / URL / file: liệt kê ra cho người dùng duyệt trước.
- Không ghi log ra file trong pipeline. Không in / commit mật khẩu, `OPENAI_API_KEY` (ví dụ lệnh: dùng `***`).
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
- Import ở đầu file. Ngoại lệ (phải có comment lý do): `__main__.py` — module nặng / cần .env import ở NHỮNG DÒNG ĐẦU
  của hàm lệnh (import hết lên đầu: `--help` 4,7 s thay vì 0,2 s, lỗi khi thiếu .env); `pipeline._run_stage` —
  chạy 1 bước không nạp thư viện bước khác; thư viện nặng chỉ dùng ở nhánh hiếm; tránh vòng phụ thuộc.
  Hàm test cần thay (monkeypatch, vd `promo_discover.discover`) → gọi qua tên module, không `from … import hàm`.
- Viết lại cho dễ đọc thì KHÔNG đổi: logic, ngưỡng, config, prompt (PROMPT_VERSION), câu chữ log / output CLI,
  schema DB, payload Qdrant, định dạng URL popup `…/monthly-offers#<slug>`.

## Luồng chat (runtime) — `app/ai_orchestrator/`
`POST /api/v1/conversations/...` → `services/chat_service.py` → LangGraph `graph/flight_graph.py`
(checkpointer Postgres, `app.state.flight_graph`, chạy qua `tracing/trace_collector.run_with_trace`).
- `extract_intent` tách câu hỏi thành danh sách `tasks`; `route_tasks` lần lượt chuyển tới node theo `ChatIntent`:
  `search_flights` (Duffel), `filter_sort_flights`, `analyze_flights`, `policy_retrieval`, `promo_retrieval`
  (file `pomo_retrieval_node.py`), hết task → `final_response`.
- Chọn chuyến bay dùng interrupt → client gọi `/{conversation_id}/resume` với `selected_flight_ids`.
- Generative UI (`schemas/ui_actions.py`, luật ở `graph/ui_rules.py`): action do NODE sinh, LLM chỉ viết chữ —
  `require_location` / `require_date` / `require_age_confirmation` (search_flights, mỗi lượt 1 form theo thứ tự
  thiếu điểm đi-đến → ngày đi / ngày về khứ hồi → tuổi trẻ), `show_promo_card`
  (promo_retrieval: trong tin nhắn; search_flights: dải đầu panel vé qua `promo_injector.find_promotions`),
  nguồn chính sách (final-v2): KHÔNG còn thẻ `show_sources` / dòng NGUỒN — LLM ghi mã đoạn "[VN-6]" cuối mỗi ý →
  `rag/sources.link_citations` đổi thành link "([<tiêu đề trang rút gọn>](url))" ngay trong nội dung (`link_text`: đoạn
  sau ">" cuối, bỏ "Vietnam Airlines |", ≤ 40 ký tự, không còn gì → tên hãng; cùng URL chỉ lần đầu; nhóm link cách nhau
  bởi khoảng trắng / dấu phẩy gộp 1 ngoặc, tối đa 3 link / ngoặc (ưu tiên tiêu đề khác nhau); mã bịa + ghi chú "[VJ không có dữ liệu]" bị xoá, dọn dấu câu thừa; bỏ `#slug`, VJ → newweb); mã → trang từ state `policy_sources` do policy_retrieval ghi (reset mỗi lượt,
  vẫn lưu vào trace). Link trong bong bóng chat mở tab mới (MessageItem / MarkdownRenderer). Form gửi
  `POST /{id}/ui-submit` → `chat_service.submit_ui_action` ghi thẳng search_filters + Task SEARCH_FLIGHT (KHÔNG gọi
  extract LLM; chung `_run_structured` với /resume). Chip lọc nhanh ở frontend; mỗi tin nhắn gửi
  `ui_context.active_filters` → ghi đè bộ lọc hiển thị (key vắng → CLEAR, danh sách hãng dùng `replace_value`).
  Sân bay gợi ý: `app/resources/airports.json` (không đặt dưới `data/` — .gitignore bỏ mọi thư mục `data/`).
- RAG: `rag/kb_search.py::hybrid_search` trên Qdrant (dữ liệu do pipeline dưới đây tạo); promo lấy thêm
  bảng `flight_promotions` theo `url_id`. Lõi chọn chunk + dựng context: `rag/retrieval.py::retrieve` — node policy /
  promo CHỈ dựng câu truy vấn rồi gọi hàm này; trang admin Thử truy vấn (`/admin/playground`) dùng chung (sửa ở đây là
  đổi cả chatbot). Playground soạn câu trả lời bằng `final_response_node.compose_reply` (state chỉ có context) → cùng
  module / sinh theo hãng / hậu xử lý với chatbot.
  Tham số truy xuất ở `.env` (core/config.py): `RAG_CANDIDATES` 50, `RAG_TOP_K` 10, `RAG_MIN_RERANK` 0.05,
  `RAG_MAX_PER_URL` 3, `RAG_CONTEXT_MAX_TOKENS` 6000, `RAG_NEAR_DUP_RATIO` 0.9 (gần trùng chỉ khi dãy con số giống
  hệt). Ghi đè: `retrieve(settings=…)` hoặc `with retrieval.use_settings(…)`. Cấu hình cũ = 30 / 6 / 99 / 1.0.
  Nhiều hãng: embed câu hỏi 1 lần (truyền `query_vector` vào `hybrid_search`), tìm + rerank RIÊNG từng hãng. Policy:
  mỗi hãng top_k, ngân sách token và `candidates` chia đều (ceil — tổng cặp rerank như tìm 1 lần); hãng không có chunk qua `RAG_MIN_RERANK` → không đưa chunk của hãng đó
  (context ghi "Không tìm thấy dữ liệu cho hãng"), không hãng nào qua → 2 chunk rerank cao nhất xét chung. Promo
  (không hãng / nhiều hãng): mỗi hãng tối đa ceil(5 / số hãng) chương trình, thiếu thì nhường suất, gộp xen kẽ theo
  điểm. Hãng của node policy / promo CHỈ lấy từ entities của task / `action_targets` — không từ bộ lọc vé; không có
  → VN + VJ. Trước rerank (`retrieval.prune_chunks`): bỏ chunk < `RAG_MIN_CHUNK_WORDS` (15) từ nội dung, gộp chunk
  cùng URL có nội dung chứa nhau (`RAG_MERGE_CONTAINED`). `tests/conftest.py` thay `retrieval.aembed_query` bằng vector
  giả + TẮT 2 bước cắt này cho mọi test (chunk giả rất ngắn).
- Giá vé: Duffel trả USD → `utils/flight_parser.py` đổi sang VND lúc parse (`USD_TO_VND_RATE`, mặc định 25450), giữ
  `originalPrice` / `originalCurrency`; `price` = TỔNG mọi khách. Vé Redis định dạng cũ (USD) → `redis_service` coi
  như hết hạn. `max_price` (VNĐ) so với GIÁ/NGƯỜI = price ÷ số khách: frontend `utils/flightFilters.ts` và backend
  `utils/flight_view.py` phải lọc / sắp xếp Y HỆT; payload `flight_list` / `apply_filters` có `passengers`; thẻ vé
  hiện giá/người, dòng phụ "Tổng X cho N khách".
- Nguồn sự thật cho final_response / analyze_flights: `graph/turn_facts.py` (state `last_search` do search_flights ghi:
  bản rút gọn vé). analyze_flights chỉ hiểu so sánh nhất ("rẻ / đắt / sớm / muộn / nhanh nhất") trên các chuyến khớp
  bộ lọc — KHÔNG hiểu theo vị trí ("hai chuyến đầu": panel chia tab theo hãng) → form require_flight_selection.
  Khối trạng thái chỉ có số chuyến + 3 dòng Rẻ nhất / Cất cánh sớm nhất / Thời gian bay ngắn nhất (không liệt kê
  chuyến, không hành lý). extract_intent chỉ giữ `compare_flights` có số hiệu trong TIN NHẮN HIỆN TẠI và trong
  `last_search` (`keep_valid_compare_flights` — model hay chép từ lịch sử / ví dụ "VN123" của prompt FT, KHÔNG sửa prompt
  FT); không biết so chuyến nào → analyze hiện form + thẻ `[CẦN KHÁCH CHỌN CHUYẾN]`. Entity model local ngoài schema
  (vd need_baggage) → `local_extract.sanitize` bỏ riêng trường đó (log info), không fallback cả lượt.
  llama-server lỗi kết nối → down 60 s, log 1 lần.
- final_response = final-v2 (`FINAL_PROMPT_VERSION`), model `FINAL_MODEL` (.env, mặc định gpt-4.1-mini): CODE chọn chế độ
  (`graph/response_templates.plan_response`, phân loại node_results theo thẻ / ĐÚNG chuỗi hằng số node sinh — đổi câu
  ghi chú ở node / validators thì sửa cả bên đó). TEMPLATE (chỉ tìm / lọc vé, form, lỗi, hãng không hỗ trợ…) → câu mẫu,
  KHÔNG gọi LLM (log "generate - (template)"). LLM (chính sách, khuyến mãi, so sánh, ngoài phạm vi, chào hỏi) →
  prompt LẮP GHÉP `graph/prompts/final/` (base.py chung + modules.py theo loại dữ liệu, compose.build_final_prompt chọn
  module theo ContextTag; MULTI khi ≥ 2 loại; POLICY ~350 từ — khuôn 5 mục thử 23/11/2026 làm coverage giảm → đã hoàn
  nguyên; `graph/reply_cleanup.drop_generic_closing` bỏ đoạn cuối là câu hỏi / lời mời chung chung); SINH THEO HÃNG
  (`graph/policy_by_airline`): lượt CHỈ có chính sách (± ASKED_FLIGHT), context ≥ 2 "▶ HÃNG", khách không hỏi so sánh
  → tách context theo hãng (giữ dòng CÂU HỎI; chuyến khách hỏi chỉ đưa cho đúng hãng), gọi LLM SONG SONG mỗi hãng 1 lần
  (`compose.build_airline_prompt` = base + POLICY (+ ASKED_FLIGHT) + AIRLINE_PART ~250 từ / hãng), code ghép câu dẫn
  "Dạ, quy định <chủ đề> của từng hãng như sau:" → "### Vietnam Airlines" → "### Vietjet" ("###" LLM viết → "####"), hãng
  "Không tìm thấy dữ liệu" → câu mẫu; link_citations 1 lần trên bản ghép; trace `per_airline`, `llm_calls`. Hãng thiếu
  / 1 hãng / hỏi so sánh / MULTI → 1 lần gọi như cũ. FLIGHT_ANALYSIS: LLM chỉ viết "### Nên chọn" (2–4 gạch, ≤ 80 từ,
  không số) — "### Ưu và nhược điểm" do CODE (`comparison_table.pros_cons`, đặt dưới bảng); temperature
  `FINAL_TEMPERATURE` (.env, mặc định 0); câu mẫu phần giao diện + bảng so sánh chuyến do CODE đặt ở đầu (LLM chỉ
  viết tiếp); lời mời điền form luôn do code thêm CUỐI. History 4 lượt, câu "Bot:" cắt 300 ký tự. So sánh chuyến:
  bảng Markdown do code dựng (`utils/comparison_table.py`: hàng "Hạng vé" chỉ khi khoang khác nhau, chú thích "—",
  "Được (phí chưa rõ)"; "SO SÁNH TÍNH SẴN" có khác biệt giữa các hạng liền kề cùng chuyến, thời gian bay chênh
  < 15 phút → "gần như nhau"; ưu / nhược mỗi cột chỉ điểm KHÁC nhau, ô "—" không thành ưu / nhược, > 3 chuyến khác
  nhau của ≥ 2 hãng → gộp theo hãng; đúng 2 hãng → "<hãng> rẻ hơn <hãng> từ X đến Y/người" (X = chênh vé rẻ nhất, Y = chênh
  vé đắt nhất)). Trace span final_response: `final_prompt_version`,
  `response_mode`, `modules`, `cited_sources`, `policy_sources`; log thời gian "generate … (policy+asked_flight)".
  `FINAL_PROMPT_V1` / `V0` + `compose_reply(state, version, model)` giữ để so sánh: `app/scripts/eval/build_final_eval.py`
  (dựng `data/final_eval.jsonl`, đọc chat_turn_logs READ ONLY; ý bắt buộc của ca chính sách thật ở `MUST_INCLUDE_CASES`)
  → `eval_final.py --runs final-v2:gpt-4.1-mini … [--repeat 2]` (GỌI OPENAI THẬT — hỏi trước khi chạy; báo coverage,
  latency trung vị / p90, ca > 20 s kèm log timeout / retry của client OpenAI — llm_setup timeout 30 s, max_retries 2).
- In top-k truy vấn của bộ câu hỏi ra file text: `python -m app.scripts.eval.dump_topk --group VN|VJ|GENERAL|all
  [--ids … --top-k … --candidates …]` (đúng `retrieve()` + điểm dense / BM25 riêng). Chỉ đọc Qdrant nhưng NẠP MODEL
  — hỏi trước khi chạy.
  Lưu ý: `.gitignore` bỏ mọi thư mục `scripts/` → `app/scripts/**` và `backend/scripts/**` KHÔNG lên git.
- Feedback 👎 → test case intent → `app/scripts/datasets/golden_feedback.json` (định dạng golden, intent viết thường = giá trị ChatIntent).
- Admin API ở `api/routes/admin/*`, `admin_crawler.py`; phân quyền `api/permissions.py` (cột `users.role`).

## Pipeline kho tri thức — `app/services/data_pipeline/`
jsonl (crawler NGOÀI repo) → `import` → `fetch` → `extract` → `format` (LLM) → `chunk` → `index` (Qdrant).
Chỉ hỗ trợ VN, VJ — không có lớp "chung" cho hãng khác. Cây file:
```
data_pipeline/  __main__ (CLI: chỉ `worker`) options config pipeline (điều phối) report (số liệu cho /admin)
                runs (theo dõi run + hàng đợi pipeline_runs + worker) storage (HTML gốc + thao tác tay URL)
                inspect (trace 1 URL + vì sao NEEDS_REVIEW)
  airlines/     base (adapter + PromoItem + trình duyệt) registry vn vj
  steps/        importer (+ phân loại category) fetcher extractor (+ HTML → dòng) formatter prompts chunker indexer
  promo/        discover sync (+ manual_overrides + ẩn chunk) run
  tools/        reset_tables
```
Import vòng được tránh bằng import kiểu module (`from … import registry` rồi `registry.get_adapter()`) hoặc import trong
hàm (có comment): extractor ↔ airlines, chunker ↔ promo/sync, storage → pipeline/runs, runs (worker) → pipeline.
- `airlines/` — MỌI logic riêng website: `base.py` (`AirlineAdapter`, `PromoItem`), `registry.get_adapter(code)` (hãng
  không có adapter, vd QH → `UnsupportedAirline`), `vn.py`, `vj.py`; trình duyệt mở trang danh sách khuyến mãi ở cuối `base.py`.
  Adapter: `normalize_url` / `canonical_host`, `is_vietnamese_url`, `needs_browser`, `categorize` (None → luật chung),
  `clean`, `main_content` (= `pick_main(main_selectors)` + `drop_shared_blocks`), `promo_list_pages`, `list_promos`,
  `promo_exclude`.
  - VN (AEM): `MAIN_SELECTORS` main/#main-content; `drop_shared_blocks` bỏ header/footer/popup AEM. VN dùng
    experience fragment cho CẢ nội dung (`site/fare-conditions/…`) → `is_content_fragment`: chỉ bỏ fragment có tên
    (sau `/site/` trong `/content/experience-fragments/`) khớp `header|footer|nav|menu|search|popup|more-support`;
    fragment không có đường dẫn (form khảo sát, ô đặt vé, đăng nhập) vẫn bỏ.
  - VJ (React/MUI): host chuẩn = `newweb.vietjetair.com` (www chỉ JS-redirect); luôn mở trình duyệt; vùng chính
    `.MuiGrid-container:has(h1)` → main → #root; `clean`: icon greenSuccess/redClose → [Bao gồm]/[Không bao gồm].
- `steps/importer.py` (phần phân loại): `category_of` phân loại URL (RULES, NEWS_*, GUIDE, KEYWORD_FALLBACK, tiêu đề bỏ dấu);
  `category_rows` đưa URL về host chuẩn của adapter trước khi bỏ trùng. Cột `crawler_urls.category`.
- `config.py`: `PIPELINE_CATEGORIES` (KHÔNG có promotion), `FORMAT_PART_CHARS=6000`, `FORMAT_RETRY_PART_CHARS=2500`,
  `FORMAT_RETRY_MIN_CHARS=1500`, `LENGTH_RATIO_RANGE=(0.6, 2.5)`.
- `steps/extractor.py` phần 2 (HTML → dòng, chung mọi hãng; gọi adapter): dọn DOM, ảnh nội dung chỉ ĐẾM TRONG vùng chính,
  link tài liệu giữ dạng "tên (URL)", bỏ khối toàn link. Phần 1: lọc, chỉ số, lý do bỏ
  (HUB/EMPTY/IMAGE_ONLY/DUPLICATE/NOT_VIETNAMESE) — IMAGE_ONLY chỉ SKIPPED (KHÔNG đọc ảnh bằng LLM).
  `storage.py`: đọc/ghi HTML gốc `.gz` + thao tác tay trên URL.
- Module khác chỉ import hàm công khai (không `_x`); `storage` không import `steps/*`.
- `steps/formatter.py` + `steps/prompts.py` (PROMPT_VERSION `kb-format-v5-promo-required`) + `app/schemas/kb_format.py`:
  gpt-4o-mini structured output, KHÔNG được tóm tắt bớt nội dung; trang dài chia phần, kết quả ngắn < 0.6 → chia
  nhỏ hơn và format lại. Validate chỉ còn `length_ratio`, `llm_empty_long_page`.
  Trang khuyến mãi dùng `PromoPageDoc`: `promo` BẮT BUỘC, đứng trước `sections`.
- `steps/chunker.py`: chunk theo section; trang khuyến mãi → 1 dòng `flight_promotions` (LLM không điền promo →
  tạo từ tiêu đề + "Thời gian áp dụng: dd/mm/yyyy – dd/mm/yyyy"). Cổng chất lượng: không có ngày nào VÀ không có
  mức giảm / mã → KHÔNG tạo dòng mới (chunk vẫn giữ).
- `steps/indexer.py`: Qdrant hybrid (dense `AITeamVN/Vietnamese_Embedding` + sparse BM25), RRF, rerank
  `AITeamVN/Vietnamese_Reranker` (cần `sentencepiece`); xoá điểm cũ theo url_id trước khi nạp.
- Tham số mỗi run (`runs.RunParams`, form /admin/pipeline): `stages`, `airlines`, `categories`, `url_ids`, `force`
  (làm lại trang đã xử lý), `include_review` (chunk cả trang NEEDS_REVIEW). `PipelineOptions.refresh` (chỉ luồng promo
  dùng): fetch tải lại trang đã có nhưng giữ trạng thái đã xử lý → extract force so content_hash: không đổi → giữ
  nguyên (khỏi format lại).
- Điều phối: `pipeline.py` (`run_stage_list`, `run_promo`, ghi `pipeline_runs`) — không in, trả `RunResult`.
  Mọi bước có chữ ký `Bước(session, opts: PipelineOptions, run_id)` + `.run()` (`options.py`). `categories=None`:
  fetch → `PIPELINE_CATEGORIES`, các bước sau → KHÔNG lọc (gồm cả promotion). Báo cáo: `report.build_report`
  (`GET /admin/pipeline/report`).

CLI chỉ còn 1 lệnh (13/11/2026 — mọi thao tác khác làm trên trang admin):
```
python -m app.services.data_pipeline worker   # chạy nền các run admin xếp hàng (/admin/pipeline, /admin/kb rerun)
```
Chạy bước / đồng bộ khuyến mãi: /admin/pipeline (`POST /admin/pipeline/runs`, `/runs/promo`); báo cáo trạng thái:
/admin/pipeline; trace 1 URL, text tay, chạy lại URL, duyệt NEEDS_REVIEW: /admin/kb. Không còn: chạy thử
`--sample` / `--until`, `promo --dry-run`, `inspect --extract-only`, xuất CSV phân loại.
Thử truy vấn RAG: trang admin Thử truy vấn (`/admin/playground`) hoặc `app/scripts/eval/dump_topk.py`.
3 lớp: logic (`steps/`, `airlines/`, `promo/`, `inspect.py` — chỉ đọc, trả dataclass; `tools/` — reset bảng) →
`pipeline.py` (điều phối) → `__main__.py` (DUY NHẤT dùng argparse / print / logging.basicConfig; `tests/test_cli.py`
kiểm `--help` của gốc + `worker`). Thêm lệnh CLI: chỉ khi admin cũng có chức năng đó — gọi đúng hàm admin dùng.
Điểm RRF hay hoà nhau → thứ tự hybrid giữa 2 chunk cùng điểm KHÔNG cố định giữa các lần gọi.

Chạy nền từ admin (không RQ): `pipeline_runs` là hàng đợi. API `/api/v1/admin/pipeline/*` (`api/routes/admin/pipeline.py`)
chỉ ghi dòng `queued`; `worker` (tiến trình riêng) lấy ra chạy bằng `pipeline.run_stage_list` /
`run_promo`. `runs.py` phần 2: enqueue / claim (SKIP LOCKED) / huỷ / run mất heartbeat > 2 phút → failed; mỗi lúc 1 run
(đang có run khác → 409). `runs.py` phần 1: log INFO+ → `pipeline_events`, heartbeat 10 s,
`progress`, huỷ giữa các lô (`report_progress` / `cancel_requested` / `raise_if_cancelled` trong steps). Trạng thái:
queued → running → completed | failed | cancelled (Ctrl+C ở worker: interrupted). `url_ids` lọc MỌI bước
(khác `only_ids` chỉ lọc fetch).

Admin đợt 2: `/admin/kb` (URL, trace `inspect.trace_url`, text tay, rerun, review-queue) và `/admin/promotions`.
Text tay: `storage.write_manual_text` (chung với `scripts/import_manual_faq.py`, script KHÔNG khoá) → `crawler_staging.locked`:
fetch / extract / promo inline bỏ qua. Sửa khuyến mãi → `flight_promotions.manual_overrides` (`promo/sync.py` phần 2):
chunker trộn vào doc trước khi chunk + ghi đè lại dòng sau khi điền từ LLM. Ẩn (`promo/sync.py` phần 3): chunk ẩn khi URL tắt
hoặc khuyến mãi `hidden` → `meta.hidden` + payload Qdrant; `kb_search.build_filter` có `must_not hidden=true`.
Cột mới thêm ở `app/database/schema_patches.py` (server, worker đều gọi khi mở DB).

## Luồng khuyến mãi riêng — `promo/` (discover → sync → run)
Khuyến mãi KHÔNG đi luồng chính. Run promo (/admin/pipeline → `POST /admin/pipeline/runs/promo`): mỗi hãng 1 phiên trình duyệt đọc `adapter.promo_list_pages` →
`list_promos` → chuẩn hoá URL → loại (`promo_exclude`, website khác, không phải tiếng Việt) → bỏ trùng CHỈ khi 2 mục
cùng URL sau chuẩn hoá (không so tiêu đề / nội dung, không ghép popup với trang).
- VN — mỗi thẻ đúng 1 mục:
  - thẻ có link (ctaDirect trong JSON `data-promotion` promotionList, thẻ lịch `a.promotion-calendar-card__cta`)
    → tải trang đó (trang đích ở `/vi-vn/<slug>`, `/vi-sg/<slug>`…);
  - thẻ không có link (chỉ popup "Xem chi tiết") → tài liệu inline từ nội dung popup (`shortDescription`):
    `crawler_urls.kind="inline"`, URL `.../monthly-offers#<slug>`, HTML ghi sẵn → fetch bỏ qua.
  Lọc hết hạn theo `effectiveEndDate`. Loại: trang vé theo chặng (vé-máy-bay-đến, from-vietnam-to-anywhere),
  lotusmiles-offers, LotuSociety, special-offers-for-senior, nhom-lon-gia-nho.
- VJ — bắt response API `/api/v1/post?slug=<mục khuyến mãi>` trên trang danh sách, gọi tiếp các trang (tối đa 60
  bài); slug đã gồm mục → URL `https://newweb.vietjetair.com/vi/news/{slug}`; bỏ bài > 365 ngày.
- Bài đang chạy: fetch refresh → extract force so hash → chỉ bài mới / đổi nội dung mới format → chunk → index.
- Tắt + xoá chunk, điểm Qdrant, dòng `flight_promotions`: bài không còn trên trang danh sách (trừ khi
  trang danh sách lỗi / không trả gì) và bài hết hạn (sau bước chunk). KHÔNG đụng bài admin đã sửa
  (`manual_overrides`), đã ẩn (`hidden`) hoặc có text tay (`locked`). Bài đã tắt vì hết hạn → không bật lại.
- Báo cáo theo hãng (`promo/run.AirlinePromoReport`, `pipeline_runs.stage_stats["promo"]`): tìm thấy / loại (lý do) /
  trùng URL / mới / đổi / không đổi / tắt (đã gỡ, hết hạn) / token. Không có chế độ chạy thử (dry-run).
Test offline: `tests/test_promo_flow.py` dùng `tests/fixtures/vn_monthly_offers.html` (cắt từ trang thật 11/2026).

## Trạng thái (21/11/2026)
- Refactor adapter (nhánh `refactor/airline-adapters`): bỏ đọc ảnh bằng LLM, khuyến mãi làm lại ở `promo/`.
  CLI thu về 5 lệnh (12/11), rồi chỉ còn `worker` (13/11/2026).
- Test: chỉ test mock trong `tests/` (gitignore, không commit). Đã xoá test phá DB (e2e_kb_pipeline,
  e2e_admin_phase1) 12/11/2026 — người dùng tự test thực tế.

## Việc còn mở
1. Chạy thật: backup → run promo → chạy lại fetch … index cho URL VJ đổi host (nếu migration www → newweb đã chạy)
   — đều xếp run trên /admin/pipeline + bật `worker`.
2. Node policy: đã nới top-k + tối đa / URL + bỏ gần trùng (cấu hình được) — đo bằng script đánh giá trước khi
   chốt (dump_topk). Còn: rerank chậm trên CPU (giờ 50 ứng viên → chậm hơn), trang VJ
   "Mua trước hành lý" (chunk điểm ~0).
3. gpt-4o-mini đôi khi không tách section theo mục đánh số / bảng → cân nhắc tách chunk theo mục đánh số hoặc
   đổi gpt-4.1-mini.
4. Admin Đợt 1–2 (nhánh `feat/admin-1-pipeline`, `feat/admin-2-kb`): backend xong; còn giao diện admin (frontend).
