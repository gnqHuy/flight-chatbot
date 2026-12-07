# backend/scripts — công cụ ngoài luồng chạy của app

Script phụ trợ để dựng kho tri thức, dựng dữ liệu cho mô hình trích xuất, đánh giá và vận hành. Code app (`app/`) KHÔNG import
thư mục này. Mọi lệnh chạy từ `backend/` bằng Python của venv:

```
venv/Scripts/python.exe -m scripts.<nhóm>.<tên script> [tham số]
```

- Script có tiền tố số (`01_`, `02_`…) chạy theo đúng thứ tự trong nhóm. Tên bắt đầu bằng số nên không viết được
  `from scripts.<nhóm> import 01_…`; script khác cần dùng thì `importlib.import_module("scripts.<nhóm>.01_…")`.
  Chạy bằng `python -m` vẫn bình thường.
- Đường dẫn dữ liệu khai báo một chỗ: `scripts/paths.py` (gốc `BACKEND`, `DATA` = `backend/data`) và `paths.py` của từng nhóm.
- Ký hiệu: **[OpenAI]** gọi API trả tiền · **[DB ghi]** ghi PostgreSQL · **[Qdrant ghi]** ghi Qdrant · **[model]** nạp model
  embedding / rerank. Script có các nhãn này: hỏi người dùng trước khi chạy (xem "An toàn dữ liệu" trong `CLAUDE.md`).
- Nhiều script kho tri thức yêu cầu `KB_DIR=data/kb` (và có khi `KB_COLLECTION=airline_kb_vi_v2`) trên dòng lệnh; thiếu thì
  script tự dừng và in hướng dẫn.

Tên file dữ liệu đầu ra giữ như lúc tạo (`e1_chunks.jsonl`, `d2_pilot/`, `5_final/`…) — tên script đổi ngày 07/12/2026,
dữ liệu không đổi.

## Gốc

| Script | Tác dụng |
|---|---|
| `paths.py` | Gốc đường dẫn chung (`BACKEND`, `DATA`). |
| `vietnamese_accents.py` | Bỏ dấu tiếng Việt, so câu "cùng chữ khác dấu" (dùng chung cho đánh giá và dữ liệu extract). |

## knowledge_base/ — dựng kho tri thức v2

Chuỗi chạy: thu thập URL (01–04) → trích xuất, ảnh, format (05–09) → nguồn ngoài, chunk, index (10–16).
Bước trong app (`import → fetch → extract → format → chunk → index`) vẫn chạy bằng worker; các script dưới đây là luồng
dựng kho v2 ngoài worker.

| Script | Tác dụng | Lệnh mẫu | Đầu vào → đầu ra chính |
|---|---|---|---|
| `01_discover_urls.py` | Dò URL chính sách / dịch vụ / hội viên của VN, VJ bằng trình duyệt | `-m scripts.knowledge_base.01_discover_urls VN` | website hãng → `data/kb/crawl/discovered_{HÃNG}.jsonl`, `.links.jsonl` |
| `02_build_url_list.py` | Chốt danh sách URL cho lượt crawl (lý do bỏ / giữ từng URL) | `-m scripts.knowledge_base.02_build_url_list` | `discovered_*`, danh sách cũ → `data/kb/crawl/final_urls_{VN,VJ}.jsonl`, `pending_urls_VJ.jsonl` |
| `03_crawl_pages.py` | Chạy bước import + fetch của pipeline theo lượt, kiểm chất lượng sau mỗi lượt **[DB ghi]** | `KB_DIR=data/kb KB_COLLECTION=airline_kb_vi_v2 … 03_crawl_pages --rounds 2,3,4` | `final_urls_*.jsonl` → `crawler_urls`, `crawler_staging`, `{KB_DIR}/raw` |
| `04_fetch_external_documents.py` | Tải PDF thể lệ SkyJoy, chép văn bản pháp luật vào kho | `… 04_fetch_external_documents skyjoy` / `legal --from <thư mục>` | web / file tải tay → `data/kb/raw/VJ/*.pdf`, `data/kb/raw/chung/*.pdf` |
| `05_dry_run_extract.py` | Chạy thử bước extract trên mọi trang, không ghi DB | `KB_DIR=data/kb … 05_dry_run_extract run` / `report` | HTML gốc → `data/kb_stats/<ngày>/d1*_dryrun/` (trang `.md`, `summary.md`) |
| `06_fetch_page_images.py` | Tải đủ ảnh cho trang IMAGE_ONLY trước bước đọc ảnh | `KB_DIR=data/kb … 06_fetch_page_images [--check]` | DB (chỉ đọc), HTML gốc → `{KB_DIR}/raw/images/`, `*.images.json` |
| `07_filter_images.py` | Lọc ảnh vô ích (Tesseract, tuỳ chọn LLM) trước khi đọc chữ ảnh | `KB_DIR=data/kb … 07_filter_images` | ảnh trang → cache `images_ocr/`, `images_filter/` |
| `08_pilot_format_pages.py` | Thử đọc ảnh + format trên 20 trang, không ghi DB **[OpenAI]** | `KB_DIR=data/kb … 08_pilot_format_pages [report]` | bản extract, ảnh → `data/kb_stats/2026-11-27/d2_pilot/` |
| `09_format_all_pages.py` | Đọc ảnh + format toàn bộ trang **[OpenAI] [DB ghi]** | `FORMAT_MODEL=… KB_DIR=data/kb KB_COLLECTION=airline_kb_vi_v2 … 09_format_all_pages images\|format\|report` | `crawler_staging` → `crawler_staging.formatted`, `data/kb_stats/2026-11-27/d2_full/` |
| `10_ocr_legal_decree.py` | OCR Nghị định 208 (bản scan), đối chiếu 2 bản, ghép bản cuối **[OpenAI ở bước gpt]** | `… 10_ocr_legal_decree render\|locate\|gpt\|diff\|assemble` | `data/kb/raw/chung/208-ndcp.signed.pdf` → `208_final.md` + dòng manifest |
| `11_prepare_external_sources.py` | E0: dựng nguồn ngoài crawl (Thông tư 48, PDF SkyJoy) | `KB_DIR=data/kb … 11_prepare_external_sources tt48\|skyjoy` | PDF → `data/kb/raw/chung/48_final.md`, `data/kb/raw/VJ/pdf_docs/*.format.json` |
| `12_chunk_documents.py` | E1: chunk toàn kho (trang đã format + nguồn ngoài), không gọi LLM | `KB_DIR=data/kb … 12_chunk_documents` | `crawler_staging`, `manual_manifest.jsonl` → `data/kb/chunks/e1_chunks.jsonl`, `e1_dropped.jsonl` |
| `13_add_chunk_context.py` | E2: viết câu ngữ cảnh cho từng chunk **[OpenAI]** | `CONTEXT_MODEL=… KB_DIR=data/kb … 13_add_chunk_context` | `e1_chunks.jsonl` → `e2_chunks.jsonl` (+ cache `e2_context_cache.jsonl`) |
| `14_deduplicate_chunks.py` | E3: khử trùng chunk trong cùng hãng **[model]** | `EMBED_DEVICE=cuda KB_DIR=data/kb … 14_deduplicate_chunks` | `e2_chunks.jsonl` → `e3_chunks.jsonl`, báo cáo `e3_dedup/` |
| `15_index_qdrant.py` | E4: nạp chunk vào collection Qdrant thử nghiệm (biến thể a / b / c) **[model] [Qdrant ghi]** | `EMBED_DEVICE=cuda KB_DIR=data/kb … 15_index_qdrant b` | `e3_chunks.jsonl` → collection `airline_kb_vi_v2_<biến thể>` |
| `16_copy_promotion_points.py` | Chép point khuyến mãi sang kho đang dùng (mặc định chạy thử) **[Qdrant ghi với --apply]** | `… 16_copy_promotion_points [--apply]` | `airline_kb_vi_v2_b` → `airline_kb_vi_v2_d` |
| `restore_vn_faq.py` | Khôi phục FAQ chép tay của VN cho kho v2 (`compare` trước E1, `covered` sau E2) | `KB_DIR=data/kb … restore_vn_faq compare\|covered` | FAQ cũ trên Qdrant v1 (chỉ đọc) → `data/kb/raw/VN/manual_faq/vn_faq.json`, `covered_questions.json` |
| `import_manual_faq_text.py` | Nạp nội dung FAQ chép tay (markdown) vào pipeline **[DB ghi]** | `python scripts/knowledge_base/import_manual_faq_text.py vn_faq.md --airline VN --page <url> [--dry-run]` | file markdown → `crawler_staging` (khoá text tay) |
| `mark_pages_reviewed.py` | Đánh dấu trang NEEDS_REVIEW đã duyệt tay **[DB ghi]** | `KB_DIR=data/kb … mark_pages_reviewed <url> …` | → `crawler_staging.status` |
| `check_dead_urls.py` | Lọc link chết trong file `*_all.jsonl` của crawler cũ | `python scripts/knowledge_base/check_dead_urls.py crawler_logs/VN_all.jsonl [--apply --yes]` | `*_all.jsonl` → `*.check.csv` (sửa file khi `--apply --yes`) |
| `url_discovery_rules.py` | Thư viện luật của bước 01: chuẩn hoá URL, URL được phép / bị loại | (không chạy riêng) | — |
| `extract_dry_run_reports/` | 4 module báo cáo cho bước 05, mỗi module so với lần chạy thử trước | (bước 05 gọi) | `d1*_dryrun/summary.md` |
| `paths.py` | Đường dẫn `data/kb/` của nhóm | — | — |

## extract_model/ — dữ liệu cho mô hình trích xuất (extract_intent)

Chi tiết từng bước, cấu trúc `data/finetune/` và tiêu chí chọn model: `extract_model/README.md`.
Hai đợt dữ liệu: 01–08 dựng 4_final → 5_final → 6_final (ft-v1 … ft-v3); 09–16 dựng golden_test_v2 và 7_final (ft-v4,
model đang dùng). Trong repo không có script train / lượng tử hoá GGUF.

| Script | Tác dụng | Lệnh mẫu | Đầu vào → đầu ra chính |
|---|---|---|---|
| `01_generate_scenarios.py` | Sinh kịch bản + nhãn đúng (code sinh) | `-m scripts.extract_model.01_generate_scenarios --n 2300 --seed 1` | → `data/finetune/1_scenarios/scenarios.jsonl` |
| `02_generate_gemini_batches.py` | Chia lô cho Gemini web viết câu, rồi ghép kết quả | `… 02_generate_gemini_batches split --size 50` / `merge` | kịch bản → `data/finetune/2_gemini/in/`, `realized.jsonl` |
| `03_verify_teacher_samples.py` | Kiểm câu teacher viết bằng luật + judge **[OpenAI]** | `… 03_verify_teacher_samples [--limit 20]` | `scenarios.jsonl`, `realized.jsonl` → `3_verified/verified.jsonl` |
| `04_build_base_dataset.py` | Dựng file chat train / val | `… 04_build_base_dataset [--seed 1]` | `verified.jsonl`, `data/eval/dev.json` → `4_final/` |
| `05_label_accented_queries.py` | Gán nhãn query_context có dấu cho câu gõ không dấu **[OpenAI]** | `… 05_label_accented_queries [--stats]` | `4_final/`, `golden_test.json` → `accents/labels.jsonl`, `review.jsonl` |
| `06_build_accented_dataset.py` | 4_final + nhãn có dấu + tăng cường | `… 06_build_accented_dataset [--seed 1]` | `4_final/`, `accents/` → `5_final/` |
| `07_build_augmented_dataset.py` | Sửa nhãn, thêm biến thể luật thiếu mẫu, bỏ dấu một phần | `… 07_build_augmented_dataset [--seed 3]` | `5_final/` → `6_final/` |
| `08_build_validation_eval_set.py` | Dựng bộ đo val_eval (val 5_final + bản bỏ dấu) | `… 08_build_validation_eval_set [--share 0.3]` | `5_final/val.jsonl` → `val_eval/val_eval.json` |
| `09_analyze_validation_errors.py` | Phân tích lỗi ft-v3 trên val_eval để chọn dữ liệu v4 | `… 09_analyze_validation_errors [--pred <file dự đoán>]` | kết quả `evaluate_extract_intent` → báo cáo `.md` |
| `10_audit_labels_with_llm.py` | LLM rà nhãn code của 6_final **[OpenAI]** | `… 10_audit_labels_with_llm [--limit 20]` | `6_final/` → `data/finetune/v4/audit/` |
| `11_build_golden_test_set.py` | Dựng golden_test_v2 (400 ô) từ khung **[OpenAI]** | `… 11_build_golden_test_set [--stages write,accent,label,check]` | `golden_test_v2_skeleton.json` → `golden_test_v2_draft.json` |
| `12_apply_golden_test_review.py` | Áp quyết định duyệt golden_test_v2 **[OpenAI khi viết lại câu]** | `… 12_apply_golden_test_review [--offline]` | bản nháp + file duyệt → `golden_test_v2.json` |
| `13_generate_scenario_samples.py` | Kịch bản + nhãn code cho train A / val kịch bản của 7_final | `… 13_generate_scenario_samples [--train 250 --val 165]` | → `data/finetune/v4/1_scenarios_v4/` |
| `14_write_free_form_samples.py` | Câu viết tự do + nhãn 2 model cho 7_final **[OpenAI]** | `… 14_write_free_form_samples --split train --n 230` | → `data/finetune/v4/free_{train,val}/` |
| `15_apply_free_form_review.py` | Áp duyệt câu viết tự do + quy ước nhãn | `… 15_apply_free_form_review` | `free_*/` → `free_*/reviewed.json` |
| `16_build_training_dataset.py` | Gộp, kiểm, thêm dấu, dựng 7_final **[OpenAI ở bước accent]** | `… 16_build_training_dataset [--stages merge,verify,accent,build]` | các nguồn trên → `7_final/` (`train`, `val`, `card.md`) |
| `generate_test_set_batches.py` | Chia lô / ghép bộ test viết bằng LLM web | `… generate_test_set_batches split\|merge` | → `data/finetune/test/golden_test.json` |
| `check_golden_test.py` | Kiểm nhãn bộ test tự viết | `… check_golden_test [file]` | `golden_test.json` → báo lỗi ra màn hình |
| `smoke_test_local_model.py` | Thử nhanh model local (llama-server / Ollama) trên val | `… smoke_test_local_model --backend llama --n 50` | GGUF đang chạy → kết quả ra màn hình |
| `dataset_utils.py`, `label_rules.py`, `label_conventions.py` | Thư viện chung: cache, luật nhãn, quy ước nhãn | (không chạy riêng) | — |
| `paths.py`, `golden_and_training_paths.py` | Đường dẫn dữ liệu (`data/finetune/`, `data/finetune/v4/`) và thư mục `prompts/` | — | — |
| `prompts/` | Prompt teacher, prompt Gemini, prompt dựng golden / 7_final | — | — |

## evaluation/ — đánh giá trích xuất, truy xuất, sinh câu trả lời

| Script | Tác dụng | Lệnh mẫu | Đầu vào → đầu ra chính |
|---|---|---|---|
| `evaluate_extract_intent.py` | Chấm bước extract_intent (prompt OpenAI hoặc model local) **[OpenAI / llama-server]** | `-m scripts.evaluation.evaluate_extract_intent --provider llamacpp --label ft-v4-q4 --set test` | `data/eval/dev.json` / bộ test → `data/eval/out/<nhãn>_<bộ>.jsonl`, `_summary.json` |
| `evaluate_extract_checkpoints.py` | Chấm các checkpoint GGUF trên 7_final/val, chọn checkpoint, chấm golden_test_v2 | `… evaluate_extract_checkpoints val --gguf <*.gguf>` / `select` / `golden --label …` | GGUF → kết quả trong `data/eval/out/` |
| `compare_extract_models.py` | So 2 model extract trên golden_test_v2 (F1, EM, McNemar) | `… compare_extract_models --a ft-v3-q4 --b ft-v4-q4` | kết quả đã chạy → `data/finetune/v4/eval_golden_v2/compare_*.md` |
| `build_extract_comparison_table.py` | Dựng bảng 4.4 của khoá luận | `… build_extract_comparison_table` | kết quả đã chạy → `table_4_4.md` |
| `build_retrieval_dev_set.py` | Dựng bộ câu hỏi đánh giá truy xuất (bản cũ, dev / test) **[model] [OpenAI trừ --no-llm]** | `… build_retrieval_dev_set --no-llm` / `--apply-review` | câu hỏi, Qdrant → `data/eval/rag_eval.jsonl` |
| `evaluate_retrieval_dev_set.py` | Đo truy xuất trên `rag_eval.jsonl` với cấu hình .env hoặc tham số ghi đè **[model]** | `… evaluate_retrieval_dev_set [--set test]` | Qdrant → `data/eval/out/rag_eval_<tập>_<giờ>.md`, `.jsonl` |
| `cache_extract_queries.py` | Chạy extract thật một lần cho câu biến thể, lưu câu truy vấn | `… cache_extract_queries [--set all]` | `rag_eval.jsonl` → `data/eval/extract_cache.jsonl` |
| `dump_retrieval_topk.py` | In top-k truy xuất của bộ câu hỏi ra file để đọc tay **[model]** | `… dump_retrieval_topk --group VN` | Qdrant → `data/eval/topk/*.txt` |
| `map_faq_answer_chunks.py` | Benchmark 2.1b: ghép câu FAQ với chunk đáp án theo metadata | `… map_faq_answer_chunks` | FAQ, `e3_chunks.jsonl` → `faq_mapping.jsonl` |
| `build_retrieval_benchmark.py` | Benchmark 2.2: chốt câu, viết lại câu hỏi **[OpenAI ở rewrite]** | `… build_retrieval_benchmark plan` / `rewrite` | → `rag_eval_v2_draft.jsonl` |
| `rewrite_flagged_benchmark_questions.py` | Benchmark 2.2b: gắn cờ trùng chữ, viết lại câu bị cờ **[OpenAI ở rerun]** | `… rewrite_flagged_benchmark_questions reflag` / `rerun` | `rag_eval_v2_draft.jsonl` (cập nhật) |
| `evaluate_retrieval_benchmark.py` | Benchmark 2.3: chạy truy xuất trên rag_eval_v2 đã chốt và tính độ đo **[model]** | `… evaluate_retrieval_benchmark extract` / `retrieve` | `rag_eval_v2.jsonl`, Qdrant → `results/` |
| `report_retrieval_benchmark.py` | Benchmark 2.3: đối chứng "cận trên", báo cáo tổng hợp | `… report_retrieval_benchmark control` / `report` | `results/` → `results_summary.md` |
| `judge_retrieval_with_llm.py` | Giám khảo LLM chấm top-10 chunk theo ý bắt buộc **[OpenAI]** | `JUDGE_MODEL=… KB_DIR=data/kb … judge_retrieval_with_llm` | kết quả truy xuất → báo cáo `.md` |
| `build_final_response_cases.py` | Dựng bộ ca đánh giá bước trả lời | `… build_final_response_cases` | `chat_turn_logs` (chỉ đọc) → `data/eval/final_eval.jsonl` |
| `evaluate_final_response.py` | Chấm bước trả lời theo tổ hợp bản prompt × model **[OpenAI]** | `… evaluate_final_response --runs final-v2:gpt-5.6-luna [--repeat 2]` | `final_eval.jsonl` → `data/eval/out/final_eval_report_*.md` |
| `export_chat_turns.py` | Xuất lượt chat thật của 1 tài khoản / hội thoại | `… export_chat_turns --email a@b.com --since 2026-11-18` | DB (chỉ đọc) → `data/eval/out/turns_*.jsonl` |
| `smoke_test_chat_api.py` | Thử chatbot qua API đang chạy (server :8000) | `… smoke_test_chat_api` | API, `chat_turn_logs` → báo cáo `.md` |
| `extract_prompt_versions/` | Bản sao prompt extract cũ (original, v1, v2) để `evaluate_extract_intent --prompt` so sánh | — | — |
| `paths.py` | Đường dẫn `data/eval/` của nhóm | — | — |

## maintenance/ — vận hành và công cụ phát triển

| Script | Tác dụng | Lệnh mẫu | Đầu vào → đầu ra chính |
|---|---|---|---|
| `start_llama_server.sh` | Bật llama-server cho model extract local (terminal riêng ngoài VS Code) | `bash scripts/maintenance/start_llama_server.sh` | `LLAMA_SERVER_BIN`, `EXTRACT_GGUF` → server :8080 |
| `seed_fake_turn_logs.py` | Sinh lượt chat GIẢ để thử giao diện admin **[DB ghi]** | `-m scripts.maintenance.seed_fake_turn_logs --turns 500 --days 14` | → `chat_turn_logs` (dữ liệu giả) |
| `run_duffel_search_e2e.py` | Gọi Duffel + Redis thật để thử luồng tìm vé (đang lỗi import `validate_filter_params` từ trước, cần sửa trước khi chạy) | `-m scripts.maintenance.run_duffel_search_e2e` | Duffel → in kết quả |
| `check_duffel_airline_coverage.py` | Kiểm hãng nào có chuyến trên Duffel theo chặng / ngày | `python scripts/maintenance/check_duffel_airline_coverage.py --direct-only` | Duffel → `duffel_coverage.csv` |
| `probe_stream_events.py` | Kiểm chứng sự kiện streaming của LangGraph (không gọi OpenAI, không DB) | `-m scripts.maintenance.probe_stream_events` | → in kết quả |
| `export_source_code.py` | Gom mã nguồn dự án vào 1 file Markdown (che khoá bí mật) | `python scripts/maintenance/export_source_code.py --only app/services` | mã nguồn → `code_export.md` |
| `export_qdrant_collection.py` | Xuất / nạp lại collection Qdrant dạng JSONL nén **[Qdrant ghi khi import]** | `-m scripts.maintenance.export_qdrant_collection export <collection> <file.jsonl.gz>` | collection ↔ file `.jsonl.gz` |
