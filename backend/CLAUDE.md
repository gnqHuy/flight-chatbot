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
Mọi lệnh Python chạy từ `backend/` bằng `venv/Scripts/python.exe` (Python toàn cục thiếu sentencepiece → reranker lỗi).
```
docker compose -f ../docker-compose.yml up -d     # postgres (pgvector) :5432, redis :6379, qdrant :6333
venv/Scripts/python.exe run_dev.py                 # server :8000, KHÔNG dùng `uvicorn app.main:app` (xem dưới)
venv/Scripts/python.exe -m pytest -q               # chỉ test mock (không đụng DB / Redis / Qdrant / LLM thật)
venv/Scripts/python.exe -m pytest tests/data_pipeline/test_worker_cli_and_reset_tables.py -v -k <tên_test>   # chạy 1 test
cd ../frontend && npx tsc --noEmit && npm run build   # / npm run dev, npm run lint
```
`pytest.ini`: `testpaths = tests`, `pythonpath = .`. `tests/graph|rag|data_pipeline|services|scripts` ứng với
`app/ai_orchestrator/graph`, `app/ai_orchestrator/rag`, `app/services/data_pipeline`, `app/services` (admin…), `scripts/`.
Tên file test duy nhất trên toàn `tests/` (không có `__init__.py` — pytest nạp theo tên module).
Model extract local (`EXTRACT_PROVIDER=llamacpp`): `bash scripts/maintenance/start_llama_server.sh` ở terminal RIÊNG ngoài VS Code TRƯỚC,
`/health` ok rồi mới chạy backend (llama-server Windows + backend venv: nên `EMBED_DEVICE=cpu` để nhường VRAM; Docker dùng cuda — xem dưới) — chi tiết ở `README.md`.

## Thư mục phụ (tái cấu trúc 23/11/2026, đổi tên script 07/12/2026)
```
scripts/           code công cụ (LÊN git) — chạy từ backend/: python -m scripts.<nhóm>.<script>
                   danh sách từng script + lệnh mẫu: scripts/README.md
  paths.py         BACKEND, DATA = backend/data — mọi đường dẫn dữ liệu qua đây / <nhóm>/paths.py
  knowledge_base/  dựng kho v2: 01_discover_urls … 16_copy_promotion_points (theo thứ tự chạy) + công cụ không đánh số
  extract_model/   dữ liệu finetune extract_intent: 01_generate_scenarios … 16_build_training_dataset, prompts/, README.md
  evaluation/      evaluate_extract_intent, evaluate_final_response, evaluate_retrieval_*, dump_retrieval_topk, …
  maintenance/     start_llama_server.sh, seed_fake_turn_logs (GHI DB giả), run_duffel_search_e2e (Duffel thật), …
  Module tên bắt đầu bằng số → import bằng importlib.import_module("scripts.<nhóm>.NN_…") (cú pháp import thường không nhận).
data/              dữ liệu (gitignore, chỉ whitelist): eval/ (trừ out/, topk/), finetune/4_final/, finetune/test/
  eval/            final_eval.jsonl, dev.json, eval_questions_90.json, golden_dataset_100.json, golden_feedback.json,
                   out/ (kết quả eval), topk/ (dump_retrieval_topk)
  finetune/        1_scenarios … 7_final, v4/, val_eval/, test/, accents/, review/
kb_data/, crawler_logs/   GIỮ ở backend/: crawler_staging.html_path trong DB lưu "kb_data/raw/…" (dời = hỏng tham chiếu)
tests/             graph/ rag/ data_pipeline/ services/ scripts/ + conftest.py + fixtures/ (gitignore, không commit)
```
Dọn 07/12/2026: kết quả chạy cũ (`data/eval/out/`, `data/kb_stats/`), `data/archive/`, `data/finetune/archive/`,
`backend/backups/`, `db_backups/*.dump`, module / script một lần không còn dùng → NGOÀI dự án:
`../../backups/2026-12-07_don_source/` (giữ đường dẫn gốc từ `project_3.1/`, danh sách + lý do ở README.md trong đó).
Thư mục `data/eval/out/`, `data/kb_stats/` vẫn là nơi script GHI kết quả mới.
Code app KHÔNG import `scripts/` (riêng `services/admin/intent_dataset.DATASET_PATH` ghi `data/eval/golden_feedback.json`).
`.env` bắt buộc: `OPENAI_API_KEY`, `DUFFEL_ACCESS_TOKEN` (tìm chuyến bay), `SECRET_KEY`, `DATABASE_URL`;
tuỳ chọn `CHECKPOINT_DATABASE_URL`, `CORS_ORIGINS`, `ADMIN_EMAILS` (nâng lên admin mỗi lần khởi động),
`EMBED_DEVICE` / `RERANK_DEVICE` = auto | cuda | cpu (`rag/embeddings.py`: GPU fp16, hết VRAM → CPU fp32; server
nạp sẵn 2 model lúc khởi động). torch phải là bản CUDA (xem `requirements.txt`).
Container Docker (09/12/2026): `EMBED_DEVICE=cuda` — embed + rerank + llama v5 cùng GPU 4 GB (rảnh 3,73 GB, đỉnh ~3,94 GB).
Trước để cpu: embedding fp32 ~2,2 GB trong RAM 6 GB của WSL bị đẩy ra swap khi rảnh → câu đầu sau đó embed 5–8 s (nay
~0,1 s). `embeddings._gpu_lock`: mỗi lúc 1 lời gọi embed / rerank trên GPU (nhiều lượt / 2 hãng song song từng làm rerank
1,8 → 7,2 s, tràn RAM dùng chung) — thời gian "rerank" trong log gồm cả lúc xếp hàng; `_release_host_memory`
(malloc_trim sau warm_up) trả ~0,8 GB RAM còn giữ sau khi nạp model. Backup `.env` trước: `env_backup/backend.env.20261209_truoc_embed_gpu`.
Lúc demo: không chạy pipeline / promo (worker nạp thêm model lên GPU), hạn chế app Windows dùng GPU (quay màn hình NVENC…).
Model OpenAI (29/11/2026): `FINAL_MODEL` = `CHAT_MODEL` = gpt-5.6-luna, `JUDGE_MODEL` = gpt-5.6-terra (backup `.env` trước khi đổi:
`env_backup/backend.env.20261129_truoc_luna`). Pipeline kho (.env = mặc định code): `FORMAT_MODEL` = gpt-5.6-luna (`data_pipeline/config.py`), `VISION_MODEL` =
gpt-5.6-terra (`steps/image_reader.py`), `IMAGE_FILTER_MODEL` = gpt-6-luna (tuỳ chọn, không đặt → bỏ bước lọc ảnh).
Dựng client ở `core/llm_setup.openai_chat` theo dòng model (`core/llm_models`):
model suy luận (gpt-5* / gpt-6* / o*) → `reasoning_effort` (`FINAL_REASONING_EFFORT` / `EXTRACT_REASONING_EFFORT`, .env, mặc
định "none") + `temperature` CHỈ khi effort "none" (đo API 29/11/2026: none + 0 → 200; low + 0 → 400 "only the default (1)");
model thường → `temperature`. Bảng giá 1 nguồn `core/llm_models.MODEL_PRICES` (trace_collector, playground, data_pipeline).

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
- `extract_intent` tách câu hỏi thành danh sách `tasks` → 2 NHÁNH SONG SONG (14/12/2026, `flight_graph.route_after_extract`):
  nhánh vé `search_flights` (Duffel) → `filter_sort_flights` → `analyze_flights` (tuần tự theo hàng đợi); nhánh tri
  thức `policy_retrieval`, `promo_retrieval` (file `pomo_retrieval_node.py`) — mỗi node 1 nhánh. `final_response`
  `defer=True`: chạy 1 lần khi mọi nhánh xong. Ghi state song song: node xoá task bằng `helpers.task_done(intent)`
  (reducer `merge_tasks`; KHÔNG trả cả danh sách còn lại — 2 nhánh ghi cùng bước sẽ đè nhau); `graph/turn_join`
  (final gọi đầu tiên) sắp `node_results` thứ tự cố định (phần chung + nhánh vé → chính sách → chuyến khách hỏi →
  khuyến mãi) và dựng `[THÔNG TIN CHUYẾN KHÁCH HỎI]` từ `state.policy_tasks` (cần kết quả tìm vé của lượt → không dựng
  trong policy_retrieval nữa); final ghi lại `node_results` (`replace_value`) → log `final_context` đủ. Test:
  `tests/graph/test_parallel_branches.py`.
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
  Tham số truy xuất ở `.env` (core/config.py): `RAG_CANDIDATES` 50, `RAG_TOP_K` 10, `RAG_MIN_RERANK` 0.02,
  `RAG_REL_THRESHOLD` 0.2 (giữ chunk ≥ 0.2 × điểm top-1 của từng hãng), `RAG_RERANK_WITH_TITLE` 1 (rerank chấm
  "<tiêu đề> > <mục>\n<nội dung>" — `retrieval.rerank_document`, evaluate_retrieval_dev_set dùng chung), `RAG_MAX_PER_URL` 3 (`RAG_BACKFILL_PER_URL` 1: chọn xong còn chỗ trong top_k → lấy bù chunk bị chặn vì trang đã đủ — câu Sky Care
  09/12/2026 chỉ dùng 6/10 chỗ; eval dev: Recall@10 0.63 → 0.64, chỉ số khác không đổi),
  `RAG_CONTEXT_MAX_TOKENS` 6000, `RAG_NEAR_DUP_RATIO` 0.9 (gần trùng chỉ khi dãy con số giống hệt); 3 giá trị đầu chọn
  theo bộ eval truy xuất dev 23/11/2026 (`scripts/evaluation/evaluate_retrieval_dev_set.py`). Model rerank: `RAG_RERANK_MAX_LEN` 512 (1024 →
  512 không đổi chỉ số eval, nhanh ~12 %), `RAG_RERANK_FP16` 1, `RAG_RERANK_BATCH` 32.
  Node policy: TÌM bằng query_context của model extract (extract-v4 / ft-v3 viết lại có dấu khi khách gõ không dấu; không còn
  bước thêm dấu riêng — gỡ 26/11/2026); dòng "CÂU HỎI:" của context giữ câu gốc khách gõ, cắt lại từ user_message
  (`graph/question_text.original_text` → `retrieve(question=…)`; node khuyến mãi dùng chung cho dòng "- CÂU HỎI:"). Ghi đè: `retrieve(settings=…)` hoặc
  `with retrieval.use_settings(…)`. Cấu hình cũ = 30 / 6 / 99 / 1.0 (min_rerank 0.05, không tiêu đề, rel 0).
  Nhiều hãng: embed câu hỏi 1 lần (truyền `query_vector` vào `hybrid_search`), tìm + rerank RIÊNG từng hãng. Policy:
  mỗi hãng top_k, ngân sách token và `candidates` chia đều (ceil — tổng cặp rerank như tìm 1 lần); hãng không có chunk qua `RAG_MIN_RERANK` → không đưa chunk của hãng đó
  (context ghi "Không tìm thấy dữ liệu cho hãng"), không hãng nào qua → 2 chunk rerank cao nhất xét chung. Promo
  (không hãng / nhiều hãng): mỗi hãng tối đa ceil(5 / số hãng) chương trình, thiếu thì nhường suất, gộp xen kẽ theo
  điểm. Hãng của node policy / promo CHỈ lấy từ entities của task / `action_targets` — không từ bộ lọc vé; không có
  → VN + VJ. Trước rerank (`retrieval.prune_chunks`): bỏ chunk < `RAG_MIN_CHUNK_WORDS` (15) từ nội dung, gộp chunk
  cùng URL có nội dung chứa nhau (`RAG_MERGE_CONTAINED`). `tests/conftest.py` thay `retrieval.aembed_query` bằng vector
  giả + TẮT 2 bước cắt này cho mọi test (chunk giả rất ngắn).
- QUY ĐỊNH CHUNG (28/11/2026): văn bản luật (NĐ 208/2026/NĐ-CP, TT 48/2026/TT-BXD) có payload `doc_type="legal"`,
  nạp 1 point / hãng (E4 `expand_legal`, cùng `content_hash`; `source_url` = trang văn bản trên chinhphu.vn, không phải
  trang chủ). `retrieval._policy_context` gom mọi chunk luật vào 1 mục "▶ QUY ĐỊNH CHUNG (áp dụng mọi hãng):" (lọc trùng
  content_hash, mã đoạn `[QD-n]` — `sources.CITATION` nhận QD), không theo hãng; bỏ trùng đoạn thường làm RIÊNG từng hãng
  (trước đó bản VJ của chunk luật bị coi trùng bản VN → VJ "chưa có thông tin", e8 câu 5). Hãng không có đoạn riêng mà
  có quy định chung → dòng "(Không có quy định riêng của hãng: …)" (không phải "Không tìm thấy dữ liệu"). `policy_by_airline`:
  có mục chung + khách KHÔNG gọi tên hãng + (hỏi luật — "nghị định / thông tư / luật…" trong câu khách gõ — hoặc không
  hãng nào có đoạn riêng) → 1 lần gọi; khi tách theo hãng, mục chung đi kèm mọi hãng, hãng chỉ có quy định chung vẫn gọi LLM.
- Kho v2 đang dùng (28/11/2026): `.env` `KB_COLLECTION=airline_kb_vi_v2` = ALIAS → `airline_kb_vi_v2_d` (6137 point: 5961
  dựng bằng E1–E4 — 100 luật, 5 khuyến mãi — + 176 point khuyến mãi chép từ v2_b 29/11/2026, `scripts/knowledge_base/16_copy_promotion_points`;
  khuyến mãi tổng 181 / 28 trang; E1–E3 sau sửa cây header formatter + format lại 6 trang; biến thể b: header +
  context_line + nội dung). Giữ `KB_COLLECTION` = tên ALIAS (không đặt thẳng `_v2_d`): đổi kho chỉ cần chuyển alias, worker
  ghi khuyến mãi qua alias vào đúng kho chatbot đọc.
  KHUYẾN MÃI kho v2 do WORKER nạp (luồng promo, ghi qua alias, payload định dạng v1 — không `embed_variant`), KHÔNG qua
  E1–E4 → đổi alias / dựng kho mới bằng E1–E4 phải ĐẾM `category=promotion` trước khi chuyển (28/11/2026 chuyển alias sang
  v2_d chỉ còn 5 point khuyến mãi / 1 trang; v2_b có 176 / 27) và chép sang (16_copy_promotion_points: mặc định chạy thử, dừng
  khi trùng url_id / id point) hoặc chạy lại luồng promo. Backup v2_d trước khi chép:
  `env_backup/qdrant/airline_kb_vi_v2_d_20261129_truoc_chep_promo.jsonl.gz`. Cấu hình D4
  (`.env`, chọn trên dev100 + giám khảo): `RAG_PREFETCH=60`, `RAG_RRF_KEEP=60`, `RAG_MAX_PER_FAMILY=3`,
  `RAG_FAMILY_CAP_PREFIXES=/buy-tickets-other-products/fare-conditions/fare-types/` (cap chỉ họ fare-types: cap mọi họ
  làm hỏng câu cẩm nang VJ); rerank p90 ≈ 2,1 s. Backup `.env` trước D4: `env_backup/backend.env.20261128_truoc_D4`.
  Đặt 2 biến kiểu đường dẫn trên dòng lệnh Git Bash → thêm `MSYS_NO_PATHCONV=1` (MSYS đổi "/buy-…" thành "C:/Program Files/Git/…").
  Quay về kho v2_b (v2_b vẫn giữ nguyên, 6077 point) — chạy từ backend/, rồi khởi động lại server:
  ```
  venv/Scripts/python.exe -c "from qdrant_client import models; from app.ai_orchestrator.rag.qdrant_store import get_client; get_client().update_collection_aliases(change_aliases_operations=[models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name='airline_kb_vi_v2')), models.CreateAliasOperation(create_alias=models.CreateAlias(collection_name='airline_kb_vi_v2_b', alias_name='airline_kb_vi_v2'))])"
  ```
  (cấu hình truy hồi cũ: chép lại `env_backup/backend.env.20261128_truoc_D4` hoặc xoá 4 dòng RAG_PREFETCH / RAG_RRF_KEEP /
  RAG_MAX_PER_FAMILY / RAG_FAMILY_CAP_PREFIXES.)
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
  (vd need_baggage) → `local_extract.sanitize` bỏ riêng trường đó (log info), không fallback cả lượt. analyze_flights có
  tiêu chí ngoài enum (model ft-v4 ghi "FEE" / "PROMO" cho câu "so sánh phí đổi vé / khuyến mãi của VN và VJ") → `_fix_unknown_criteria`
  đổi sang policy_question / promo_search (có compare_flights → chỉ bỏ giá trị lạ). Điểm đi = điểm đến → `validators.SAME_PLACE_PREFIX`
  (xoá destination → form + câu mẫu, không gọi Duffel — Duffel trả 422).
  Model extract đang dùng (09/12/2026): ft-v5 = `models/qwen35-2b-extract-v5.Q4_K_M.gguf` (container llama đọc
  `EXTRACT_GGUF_FILE` trong `project_3.1/.env`; `backend/.env` `EXTRACT_GGUF` chỉ cho llama-server chạy thẳng trên Windows),
  train trên `data/finetune/8_final` = 7_final + 348 mẫu ngoài phạm vi / đối chứng (`scripts/extract_model/17_write_out_of_scope_samples`
  specs → run → apply → build; quy ước nhãn l–p ở `prompts/training_label_oos_addendum.md`), checkpoint cuối 684.
  ft-v4 biến "Cảm ơn nhé" lúc đang có kết quả thành search_flight + reset_params departure_date (bot xoá ngày, hiện form).
  Bộ đo `python -m scripts.evaluation.evaluate_out_of_scope_probe` (95 câu `data/eval/oos_probe.json` × 2 trạng thái, KHÔNG
  train): BAD v4 6 / 9 → v5 2 / 1; golden_v2 state EM 0.805 → 0.807 (McNemar p = 1). Chốt chặn tạm theo từ khoá trong node
  (`unfounded_searches`) đã gỡ khi chuyển v5 — xử lý ngoài phạm vi bằng model, không bằng luật code.
  llama-server lỗi kết nối → down 60 s, log 1 lần. Giám sát (`llm/extract_health.py`, không nằm trong local_extract):
  khởi động `/health` lỗi → log ERROR dạng khung; `EXTRACT_REQUIRE_LOCAL=1` (.env, mặc định 0 — demo / eval) → server
  dừng trước khi nạp model RAG; kiểm `/health` mỗi 30 s, log khi đổi trạng thái; đếm lượt fallback (log lượt 1, mỗi 10).
  Fallback = OpenAI + prompt extract-v4 (KHÔNG thêm dấu câu không dấu) → số liệu eval sai: e8 lần 2 (28/11/2026) 12/12
  lượt fallback vì llama-server chết SAU lúc khởi động (máy cạn RAM). Trước khi chạy eval / demo: `curl -s
  http://127.0.0.1:8080/health` → `{"status":"ok"}` (503 = đang nạp), `Get-Process llama-server`, chat thử 1 câu → trace
  `extract_provider_used = llamacpp`. Script `smoke_test_chat_api`, `cache_extract_queries` (+ `evaluate_extract_intent --provider llamacpp`) tự
  kiểm `/health` trước khi chạy (`extract_health.require_llama_health`) và dừng nếu có lượt provider ≠ llamacpp
  (cache_extract_queries không ghi đè cache). Backend chạy bằng `venv/Scripts/python.exe` (Python toàn cục thiếu sentencepiece →
  reranker lỗi → mọi câu chính sách "Policy retrieval lỗi").
- final_response = final-v2 (`FINAL_PROMPT_VERSION`), model `FINAL_MODEL` (.env, mặc định gpt-5.6-luna từ 29/11/2026). Kết quả chọn model (đợt 2, 29/11/2026, `backups/2026-12-07_don_source/backend/data/eval/out/final_eval_report_20261129_1402|1405.md` (ngoài dự án), `v4-*-val_val_eval`):
  final-v2 gpt-5.6-luna coverage 0.963 cả 4 lượt (6-luna 0.898–0.926), p90 ca LLM 2,8 s, $0.025 / lượt 59 ca;
  extract (val_eval 450 câu) gpt-5.6-luna state EM 0.924, frame EM 0.880, thêm dấu EM 0.720, max 5,2 s < timeout 20 s;
  gpt-6-luna loại cho extract (entity precision 0.18 — điền ~13 trường thừa / câu). CODE chọn chế độ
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
  vé đắt nhất); tiện nghi Duffel (09/12/2026, `flight_parser`: `seat` / `power` / `wifi` / `advanceSeatSelection` /
  `emissionsKg`, null = hãng không trả) → hàng Ghế / Ổ cắm / Wifi / Chọn ghế trước / Phát thải CO₂ + ưu nhược (ghế chênh ≥ 2 inch, CO₂
  ≥ 5 kg/người; ổ cắm / wifi chỉ là ưu), thẻ vé KHÔNG hiện các trường này (chip làm vỡ layout, gỡ 09/12/2026) — nút "Phân tích chi tiết" + gợi ý "Xem ghế, tiện nghi, phí đổi / hoàn vé"). Trace span final_response: `final_prompt_version`,
  `response_mode`, `modules`, `cited_sources`, `policy_sources`; log thời gian "generate … (policy+asked_flight)".
  `FINAL_PROMPT_V1` / `V0` + `compose_reply(state, version, model)` giữ để so sánh: `python -m scripts.evaluation.build_final_response_cases`
  (dựng `data/eval/final_eval.jsonl`, đọc chat_turn_logs READ ONLY; ý bắt buộc của ca chính sách thật ở `MUST_INCLUDE_CASES`)
  → `python -m scripts.evaluation.evaluate_final_response --runs final-v2:gpt-5.6-luna [final-v2:<model khác> …] [--repeat 2]` (truyền nhiều
  `<bản>:<model>` để so sánh; kết quả `data/eval/out/`;
  GỌI OPENAI THẬT — hỏi trước khi chạy, tính cả giám khảo faithful = `JUDGE_MODEL` mỗi ca LLM / lượt; báo coverage,
  latency trung vị / p90, ca > 20 s kèm log timeout / retry của client OpenAI — llm_setup timeout 30 s, max_retries 2).
- In top-k truy vấn của bộ câu hỏi ra file text: `python -m scripts.evaluation.dump_retrieval_topk --group VN|VJ|GENERAL|all
  [--ids … --top-k … --candidates …]` (đúng `retrieve()` + điểm dense / BM25 riêng; ra `data/eval/topk/`). Chỉ đọc
  Qdrant nhưng NẠP MODEL — hỏi trước khi chạy.
- Feedback 👎 → test case intent → `data/eval/golden_feedback.json` (định dạng golden, intent viết thường = giá trị ChatIntent).
- Admin API ở `api/routes/admin/*`, `admin_crawler.py`; phân quyền `api/permissions.py` (cột `users.role`).

## Pipeline kho tri thức — `app/services/data_pipeline/`
jsonl (crawler NGOÀI repo) → `import` → `fetch` → `extract` → `format` (LLM) → `chunk` → `index` (Qdrant).
Chỉ hỗ trợ VN, VJ — không có lớp "chung" cho hãng khác. Cây file:
```
data_pipeline/  __main__ (CLI: chỉ `worker`) options config pipeline (điều phối) report (số liệu cho /admin)
                runs (theo dõi run + hàng đợi pipeline_runs + worker) storage (HTML gốc + thao tác tay URL)
                inspect (trace 1 URL + vì sao NEEDS_REVIEW)
  airlines/     base (adapter + PromoItem + trình duyệt) registry vn vj
  steps/        importer (+ phân loại category) fetcher (+ page_images) extractor (+ HTML → dòng) shared_faq
                formatter prompts chunker indexer
  promo/        discover sync (+ manual_overrides + ẩn chunk) run
  tools/        reset_tables
```
Import vòng được tránh bằng import kiểu module (`from … import registry` rồi `registry.get_adapter()`) hoặc import trong
hàm (có comment): extractor ↔ airlines, chunker ↔ promo/sync, storage → pipeline/runs, runs (worker) → pipeline.
- `airlines/` — MỌI logic riêng website: `base.py` (`AirlineAdapter`, `PromoItem`), `registry.get_adapter(code)` (hãng
  không có adapter, vd QH → `UnsupportedAirline`), `vn.py`, `vj.py`; trình duyệt mở trang danh sách khuyến mãi ở cuối `base.py`.
  Adapter: `normalize_url` / `canonical_host`, `is_vietnamese_url`, `needs_browser`, `categorize` (None → luật chung),
  `clean`, `main_content` (= `pick_main(main_selectors)` + `drop_shared_blocks`), `promo_list_pages`, `list_promos`,
  `promo_exclude`. Extract (D1, 26–27/11/2026, mọi danh sách đều người dùng đã duyệt): `boilerplate_lines` (dòng giao
  diện bỏ, so nguyên dòng chữ thường; `boilerplate_for(url)` thêm theo host), `image_only_exceptions` /
  `image_only_required` (không bao giờ / luôn IMAGE_ONLY, kèm lý do), `duplicate_preferred` (bản giữ khi trùng, trước
  luật chung) — 3 danh sách này khoá = ĐUÔI URL (`base.url_ends_with_any`; so "nằm trong" bắt nhầm trang con),
  `page_notes(url)` (dòng thêm sau H1), `fixed_title(url, h1, lead)` (tiêu đề ghi tay / dựng từ URL),
  `faq_group(url)` / `faq_index(url)` / `faq_heading` (steps/shared_faq). `base.drop_widget_blocks(soup, titles)`: bỏ
  khối có tiêu đề đúng tên widget (leo tổ tiên tới trước khối chứa <h1> hoặc > 40% chữ trang).
  - VN (AEM): `MAIN_SELECTORS` main/#main-content; `drop_shared_blocks` bỏ header/footer/popup AEM. VN dùng
    experience fragment cho CẢ nội dung (`site/fare-conditions/…`) → `is_content_fragment`: chỉ bỏ fragment có tên
    (sau `/site/` trong `/content/experience-fragments/`) khớp `header|footer|nav|menu|search|popup|more-support`;
    fragment không có đường dẫn (form khảo sát, ô đặt vé, đăng nhập) vẫn bỏ. Widget "Tìm chuyến bay"; 11 dòng giao
    diện ("Tìm hiểu thêm …" mất link, "Liên hệ với các chi nhánh…", "common detail page" — chữ mẫu AEM ở 206 trang,
    "- 1" phân trang, "Mục lục").
    `fixed_title`: `TITLE_OVERRIDES` (Sky Pass, Góp ý, Mua & chuyển nhượng dặm), "ACB – " + dòng đầu; nhóm
    `travel-information/DOT/*` (<title> chép sai) → H1 nếu khớp nghĩa slug (`DOT_SLUG_TITLES`), không thì nghĩa slug;
    `fare-types/fare-<khu vực>-<buz|eco|pre>[-popup]` → "Điều kiện giá vé – hạng <X> – <khu vực>" (`FARE_REGIONS`,
    `FARE_CABINS`; H1 vài trang chép từ trang khác; fare-Others-pre / fare-VN-Others-pre đã bỏ khỏi kho — nội dung mâu
    thuẫn URL). Ép IMAGE_ONLY: DOT/taxes-fee-charges-surcharges (bảng là ảnh); ngoại lệ: ticket-purchase-contact (ảnh
    đại diện thẻ link → HUB). FAQ: nhóm `help-desk/common-topics/<nhóm>`, mục lục = trang nhóm.
  - VJ (React/MUI): host chuẩn = `newweb.vietjetair.com` (www chỉ JS-redirect); luôn mở trình duyệt; vùng chính
    `.MuiGrid-container:has(h1)` → main → #root; `clean`: icon greenSuccess/redClose → [Bao gồm]/[Không bao gồm].
    Widget cuối bài ("Tin liên quan", "Tin nổi bật", "Đặt vé"…); 7 dòng cột bên của 19 trang FAQ (link hỗ trợ, mạng
    xã hội). Khuyến cáo di chuyển (`/news/khuyen-cao-di-chuyen-…`): thêm "Ngày đăng: dd/mm/yyyy" (mã bài = thời điểm
    tạo, giờ VN; trang không ghi ngày). Ngoại lệ IMAGE_ONLY: khuyến cáo Cambodia, Kazakhstan; ép IMAGE_ONLY: hướng dẫn
    mua ngoại tệ (các bước nằm trong ảnh). SkyJoy (cùng adapter VJ): `SKYJOY_FOOTER` 38 dòng chân trang chỉ bỏ trên
    host skyjoy (thể lệ là PDF nhúng → gold-plus chỉ còn ảnh = IMAGE_ONLY, terms-conditions EMPTY).
    `duplicate_preferred`: faqs-travel-care thay trang faq gốc.
- `steps/importer.py` (phần phân loại): `category_of` phân loại URL (RULES, NEWS_*, GUIDE, KEYWORD_FALLBACK, tiêu đề bỏ dấu);
  `category_rows` đưa URL về host chuẩn của adapter trước khi bỏ trùng. Cột `crawler_urls.category`.
  Danh sách URL đang dùng (lượt crawl 25/11/2026): `final_rows` đọc `data/kb/crawl/final_urls_{VN,VJ}.jsonl` (do
  `scripts/knowledge_base/02_build_url_list` dựng: DROP / MANUAL / OUTDATED… kèm lý do) → category, `tier`, `orphan`, `source`;
  URL không còn trong file → tắt; `crawler_urls.title` = tiêu đề lúc discover (h1 → title, import ghi đè mỗi lần) —
  KHÔNG phải tiêu đề kho (xem `crawler_staging.title` ở extractor).
  import + fetch theo lượt: `KB_DIR=data/kb KB_COLLECTION=airline_kb_vi_v2 python -m scripts.knowledge_base.03_crawl_pages --rounds … |
  --refetch <chuỗi URL>` (không qua worker; 2 biến đặt trên dòng lệnh — script từ chối chạy khi thiếu `KB_COLLECTION` hoặc
  `KB_COLLECTION` / `KB_DIR` trỏ kho cũ `airline_kb_vi` / `kb_data`).
- `config.py`: `PIPELINE_CATEGORIES` (KHÔNG có promotion), `FORMAT_PART_CHARS=6000`, `FORMAT_RETRY_PART_CHARS=2500`,
  `FORMAT_RETRY_MIN_CHARS=1500`, `LENGTH_RATIO_RANGE=(0.6, 2.5)`.
- `steps/extractor.py` phần 2 (HTML → dòng, chung mọi hãng; gọi adapter): dọn DOM, ảnh nội dung chỉ ĐẾM TRONG vùng chính
  (logo / icon / icon chia sẻ mạng xã hội — theo tên ảnh hoặc link bao ngoài — không tính), link tài liệu giữ dạng
  "tên (URL)", bỏ khối toàn link. Bảng dữ liệu: mỗi hàng 1 dòng, ô ghép tiêu đề cột "| Hạng: Eco | Mức: 7 kg |" (tiêu đề
  = hàng <thead> / toàn <th> / toàn in đậm / hàng đầu ≥ 3 ô ngắn không số; số ô các hàng lệch → bỏ nhãn); bảng dàn
  trang (1 cột hoặc chứa bảng con — email template VN) đọc như khối chữ. FAQ VJ "## 1" + câu hỏi dòng dưới →
  "### câu hỏi"; bỏ tiêu đề mục là slug. Sau cùng: `drop_pagination` (dãy ≥ 2 dòng nút phân trang "- <", "- 2",
  "Trang", "/ 1"… — "- …" đứng riêng là nội dung), `drop_redundant_toc` (danh sách dưới "Mục lục" bỏ khi MỌI mục trùng
  1 tiêu đề phía sau), `drop_boilerplate(adapter.boilerplate_for(url))`, `add_page_notes`.
  Tiêu đề (`choose_title` → `TitleChoice(title, source, review)`): adapter.fixed_title → H1 → breadcrumb (VN: aria-label
  của mục hiện tại — `[itemprop=name]` trong danh sách thả xuống là trang ANH EM) → tiêu đề cũ → <title> → tiêu đề
  mục / dòng đầu có chữ Việt; bỏ câu chung website, tên chung ("Trung tâm trợ giúp"), tiêu đề yếu (slug, số, ≤ 2 ký
  tự, tên trang trong URL kiểu mã "TBCS" / "Sacombank_cobrand", câu thân bài "…: a, b, c", "HomePage"). Tiêu đề mới
  không chung từ nội dung nào với tiêu đề cũ + slug → giữ cũ; breadcrumb là tập con của tiêu đề cũ (mục cha) → giữ cũ;
  `review` ghi log "[extract] tiêu đề cần xem". Tiêu đề KHO ghi ở `crawler_staging.title` (extract; text tay:
  `storage.write_manual_text` lấy dòng "# …" đầu) — extract KHÔNG ghi `crawler_urls.title`; format (dòng "TIÊU ĐỀ:"),
  chunk (`meta.title`), tên khuyến mãi dự phòng đọc `staging.title`; rỗng → `storage.require_kb_titles` báo
  `MissingKbTitle` và dừng cả bước (không lấy `crawler_urls.title` thay). Admin chỉ hiển thị `crawler_urls.title`.
  Phần 1: lọc, chỉ số, lý do bỏ (HUB/EMPTY/IMAGE_ONLY/DUPLICATE/NOT_VIETNAMESE; tỉ lệ chữ có dấu chỉ tính phần ngoài
  bảng) — IMAGE_ONLY chỉ SKIPPED, URL + HTML + `*.images.json` giữ nguyên để đọc ảnh ở D2 (fetch chỉ tải ảnh cho trang
  ít chữ; tải bù: `KB_DIR=data/kb python -m scripts.knowledge_base.06_fetch_page_images [--check]` — hàng đợi 27/11/2026: 8 trang, 75 ảnh).
  DUPLICATE (cùng hash) giữ bản theo `canonical_rank`: `duplicate_preferred` → không chuyển hướng (final_url == url)
  → tầng nhỏ → có link tới (orphan = False) → URL ngắn → id.
  `steps/shared_faq.py` (gọi trong Extractor, cần CẢ nhóm — trang cùng nhóm ngoài lượt chạy được đọc để so, không
  ghi): VN help-desk mỗi trang = bài của nó + accordion "Câu hỏi thường gặp" lặp bài anh em → câu hỏi ở ≥ 2 trang
  chỉ giữ ở trang "nhà" (bài chứa trọn câu trả lời → bỏ hẳn; chứa ≥ 1/2 đoạn câu riêng → nhà; tiêu đề / slug chung
  ≥ 1/2 từ → nhà; không có → trang mục lục nhóm "# Câu hỏi thường gặp – <nhóm>", nhóm không có mục lục → 1 trang
  đang chứa); câu chỉ ở 1 trang giữ tại chỗ trừ khi bài trang khác chứa trọn. `lost_segments` kiểm không mất đoạn
  câu nào (mất → giữ nguyên nhóm, log warning).
  Chạy thử (không ghi DB): `KB_DIR=data/kb python -m scripts.knowledge_base.05_dry_run_extract run | report` →
  `data/kb_stats/2026-11-26/d1g_dryrun/` (cùng hàm extractor + shared_faq; chỉ ĐỌC DB lấy id / final_url). Lần extract
  thật 27/11/2026 khớp chạy thử 749/749 trang: 711 EXTRACTED, 21 HUB, 8 IMAGE_ONLY, 6 DUPLICATE, 2 EMPTY, 1 NOT_VIETNAMESE.
  `storage.py`: đọc/ghi HTML gốc `.gz` + thao tác tay trên URL.
- Module khác chỉ import hàm công khai (không `_x`); `storage` không import `steps/*`.
- `steps/formatter.py` + `steps/prompts.py` (PROMPT_VERSION `kb-format-v6.2`; chạy thử 20 trang
  `scripts/knowledge_base/08_pilot_format_pages.py` → `data/kb_stats/2026-11-27/d2_pilot/`, chạy toàn bộ `scripts/knowledge_base/09_format_all_pages.py` → `d2_full/`;
  v5 giữ ở `SYSTEM_PROMPT_V5`) +
  `app/schemas/kb_format.py` (`PageDocV6`: section có `category` ∈ `config.SECTION_CATEGORIES`, `source` text | image):
  structured output (model `FORMAT_MODEL`, gpt-5.6-luna). Lịch sử: kho v2_d format bằng gpt-5.6-luna (`crawler_staging.format_model`,
  URL active, 30/11/2026: 711 trang 27/11/2026 — d2_full v6.2, nay 704 FORMATTED + 7 SKIPPED; 6 trang format lại 28/11;
  28 trang khuyến mãi format 28/11 — cột chỉ giữ lần format gần nhất);
  chữ ảnh chép bằng gpt-5.6-terra (187 / 191 bản cache 27/11, 4 bản cũ không ghi model). KHÔNG được tóm tắt bớt nội dung; trang dài
  chia phần, kết quả ngắn < 0.6 → chia nhỏ hơn và format lại. Sau LLM, CODE: `clean_doc` (bỏ ký hiệu Markdown trong
  path, section rỗng / "Nội dung không có", dòng [ẢNH…]), `enforce_faq` (path trùng "### câu hỏi" của extract → text
  "Hỏi: … / Đáp: …"). Validate: `length_ratio`, `llm_empty_long_page`, số liệu hai chiều `steps/number_check`
  (`numbers_extra` / `numbers_missing`, chuẩn hoá 1.000 / 1,000, ngày, giờ; bỏ số thứ tự / số hiệu mục, tên file ảnh,
  dòng ©). D2a `steps/image_reader.py`: chữ ảnh = alt (có số / ≥ 8 từ) hoặc `VISION_MODEL` chép nguyên văn (gpt-5.6-terra;
  có `IMAGE_FILTER_MODEL` thì lọc ảnh vô ích trước — tên model ghi ở `<sha1>.usage.json`), cache
  `{KB_DIR}/raw/images_text/<sha1>.md`; chèn đúng chỗ ảnh qua `extractor.html_to_lines(image_blocks=…)` →
  "[ẢNH: <file>] … [/ẢNH]" (dòng kind `img`, luật phân trang / dòng giao diện không đụng).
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
KHOÁ (08/12/2026): chạy lại pipeline kho tri thức từ admin bị chặn — `runs.run_allowed` (trong `enqueue_run` + worker huỷ run cũ) chỉ cho run promo và run theo bước mà mọi url_ids là category promotion; thêm URL / text tay / mở khoá / đổi category (`kb._require_kb_edit`, admin_crawler) → 403. Mở: `.env` `PIPELINE_KB_RERUN_ENABLED=1` (FE đọc `GET /admin/pipeline/settings`).
TỰ BẬT WORKER (08/12/2026, `worker_launcher.ensure_worker`, gọi sau mỗi lần xếp run): chưa có worker sống → backend chạy `worker --until-empty` làm tiến trình con (chạy hết hàng đợi rồi thoát; `EMBED_DEVICE` của worker = `PIPELINE_WORKER_EMBED_DEVICE`, mặc định auto = GPU — embedding CPU thêm ~2,2 GB sát trần RAM WSL). Tắt: `PIPELINE_AUTOSTART_WORKER=0`. `tests/conftest.py` chặn bật worker thật trong mọi test. Image backend cần Chromium + PyMuPDF (Dockerfile stage base).
Chạy bước / đồng bộ khuyến mãi: /admin/pipeline (`POST /admin/pipeline/runs`, `/runs/promo`); báo cáo trạng thái:
/admin/pipeline; trace 1 URL, text tay, chạy lại URL, duyệt NEEDS_REVIEW: /admin/kb. Không còn: chạy thử
`--sample` / `--until`, `promo --dry-run`, `inspect --extract-only`, xuất CSV phân loại.
Thử truy vấn RAG: trang admin Thử truy vấn (`/admin/playground`) hoặc `python -m scripts.evaluation.dump_retrieval_topk`.
3 lớp: logic (`steps/`, `airlines/`, `promo/`, `inspect.py` — chỉ đọc, trả dataclass; `tools/` — reset bảng) →
`pipeline.py` (điều phối) → `__main__.py` (DUY NHẤT dùng argparse / print / logging.basicConfig; `tests/data_pipeline/test_worker_cli_and_reset_tables.py`
kiểm `--help` của gốc + `worker`). Thêm lệnh CLI: chỉ khi admin cũng có chức năng đó — gọi đúng hàm admin dùng.
Điểm RRF hay hoà nhau và Qdrant trả điểm hoà theo thứ tự khác nhau mỗi lần gọi → `kb_search.hybrid_search` lấy hết điểm
sau gộp rồi tự sắp (−điểm, id), rerank hoà điểm → `retrieval.stable_ranking` (theo id): cùng câu → cùng kết quả (24/11/2026).

Chạy nền từ admin (không RQ): `pipeline_runs` là hàng đợi. API `/api/v1/admin/pipeline/*` (`api/routes/admin/pipeline.py`)
chỉ ghi dòng `queued`; `worker` (tiến trình riêng) lấy ra chạy bằng `pipeline.run_stage_list` /
`run_promo`. `runs.py` phần 2: enqueue / claim (SKIP LOCKED) / huỷ / run mất heartbeat > 2 phút → failed; mỗi lúc 1 run
(đang có run khác → 409). `runs.py` phần 1: log INFO+ → `pipeline_events`, heartbeat 10 s,
`progress`, huỷ giữa các lô (`report_progress` / `cancel_requested` / `raise_if_cancelled` trong steps). Trạng thái:
queued → running → completed | failed | cancelled (Ctrl+C ở worker: interrupted). `url_ids` lọc MỌI bước
(khác `only_ids` chỉ lọc fetch).

Admin đợt 2: `/admin/kb` (URL, trace `inspect.trace_url`, text tay, rerun, review-queue) và `/admin/promotions`.
Text tay: `storage.write_manual_text` (chung với `scripts/knowledge_base/import_manual_faq_text.py`, script KHÔNG khoá) → `crawler_staging.locked`:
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
Test offline: `tests/data_pipeline/test_promotion_sync_flow.py` dùng `tests/fixtures/vn_monthly_offers.html` (cắt từ trang thật 11/2026).

