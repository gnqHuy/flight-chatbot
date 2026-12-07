# Dữ liệu finetune extract_intent

Sinh dữ liệu train / val cho model bóc tách ý định (Qwen, prompt `EXTRACT_PROMPT_FT`) và bộ test riêng.
Nhãn do code sinh (`scenarios.py`); LLM chỉ viết câu nói của khách, sau đó luật + judge lọc câu sai kịch bản.
Mọi đường dẫn khai báo ở `paths.py` — script không ghi đường dẫn cứng.

Code ở `backend/scripts/extract_model/` (lên git), dữ liệu ở `backend/data/finetune/`: chỉ `4_final/` và `test/` lên git
(`.gitignore`), các bước trung gian (1_scenarios, 2_gemini, 3_verified, archive) không. Đường dẫn trong file này tính từ
`backend/`. Script train QLoRA đời đầu (Qwen2.5-7B) cất ở `../../backups/2026-12-07_don_source/backend/data/archive/legacy_train_7b/` (ngoài dự án), không dùng nữa.

## Cây thư mục

```
scripts/extract_model/
  README.md
  paths.py                          đường dẫn dữ liệu ft-v1…v3 (ROOT, DATA, SCENARIOS, REALIZED, VERIFIED, TRAIN, VAL, GOLDEN_TEST…)
  golden_and_training_paths.py      đường dẫn dữ liệu golden_test_v2 + 7_final (data/finetune/v4/)
  01_generate_scenarios.py          1.  sinh kịch bản + nhãn
  02_generate_gemini_batches.py     2.  chia lô cho Gemini web / ghép câu trả lời
  03_verify_teacher_samples.py      3.  luật + judge OpenAI
  04_build_base_dataset.py          4.  dựng file chat train / val → 4_final (ft-v1)
  05_label_accented_queries.py      5a. nhãn query_context có dấu (CHAT_MODEL, gpt-5.6-luna)
  06_build_accented_dataset.py      5b. 4_final + nhãn có dấu + tăng cường → 5_final (ft-v2)
  07_build_augmented_dataset.py     6.  5_final + sửa nhãn + biến thể luật thiếu mẫu + bỏ dấu 30 % / 10 % → 6_final (ft-v3)
  08_build_validation_eval_set.py   bộ ĐO val_eval (val 5_final + bản bỏ dấu, không train)
  09_analyze_validation_errors.py   C0: điểm yếu của ft-v3 trên val_eval
  10_audit_labels_with_llm.py       bước 1 v4: LLM rà nhãn 6_final
  11_build_golden_test_set.py       bước 2 v4: golden_test_v2 (400 ô)
  12_apply_golden_test_review.py    áp quyết định duyệt golden_test_v2
  13_generate_scenario_samples.py   C1 / C3: kịch bản + nhãn code cho train A / val kịch bản
  14_write_free_form_samples.py     C2 / C3: câu viết tự do
  15_apply_free_form_review.py      áp duyệt câu viết tự do
  16_build_training_dataset.py      C4–C6: dựng 7_final (ft-v4)
  dataset_utils.py                  tiện ích chung (cache jsonl, retry, chỉ mục gần trùng)
  label_rules.py                    luật nhãn kiểm bằng code (golden_test_v2, 7_final)
  label_conventions.py              quy ước nhãn a–k chốt khi duyệt
  generate_test_set_batches.py      bộ test: chia lô / ghép vào golden_test.json
  check_golden_test.py              kiểm nhãn golden_test.json
  smoke_test_local_model.py         thử nhanh model local (Ollama / llama-server) trên val
  prompts/
    gemini_instructions.md          hướng dẫn cho Gem "Realize vé máy bay" (bước 2)
    teacher_prompts.py              REALIZE_PROMPT, JUDGE_PROMPT (bước 3)
    test_set_generation_prompt.md   prompt sinh bộ test
    golden_*.md                     prompt dựng golden_test_v2 (viết câu, thêm dấu, gán nhãn, yêu cầu)
    training_*.md, free_form_write_prompt.md   prompt dựng 7_final
Đánh giá model (evaluate_extract_intent, evaluate_extract_checkpoints, compare_extract_models): scripts/evaluation/.
data/finetune/
  1_scenarios/scenarios.jsonl
  2_gemini/in/  out/  realized.jsonl
  3_verified/verified.jsonl
  4_final/train.jsonl  val.jsonl  build_stats.json        (ft-v1)
  accents/labels.jsonl  corrections.jsonl  review.jsonl
  5_final/train.jsonl  val.jsonl  build_stats.json        (ft-v2)
  6_final/train.jsonl  val.jsonl  build_stats.json        (ft-v3, đang dùng)
  val_eval/val_eval.json                                  (chỉ để đo v2 / v3)
  test/in/  out/  golden_test_skeleton.json  golden_test.json
  review/                     ghi chú duyệt tay (review_*.md, redo_ids.txt)
  archive/                    verified.jsonl cũ (03_verify_teacher_samples --fresh chuyển vào đây)
```

## Dữ liệu train / val

Chạy trong thư mục `backend/`.

```
# 1. Kịch bản + nhãn → data/finetune/1_scenarios/scenarios.jsonl (file đã có → dừng; --force để sinh lại)
python -m scripts.extract_model.01_generate_scenarios --n 2300 --seed 1

# 2. Gemini web viết câu
python -m scripts.extract_model.02_generate_gemini_batches split --size 50   # → data/finetune/2_gemini/in/batch_001.txt …
#    dán từng file in/ vào Gem (scripts/extract_model/prompts/gemini_instructions.md), dán câu trả lời vào out/ cùng tên file
python -m scripts.extract_model.02_generate_gemini_batches merge             # → data/finetune/2_gemini/realized.jsonl

# 3. Kiểm câu (GỌI OPENAI, JUDGE_MODEL trong .env) → data/finetune/3_verified/verified.jsonl
python -m scripts.extract_model.03_verify_teacher_samples --rules-only    # miễn phí: chỉ luật, không ghi
python -m scripts.extract_model.03_verify_teacher_samples --limit 20      # thử 20 mẫu
python -m scripts.extract_model.03_verify_teacher_samples                 # chấm hết; dừng giữa chừng / hết credit → chạy lại để chấm tiếp
python -m scripts.extract_model.03_verify_teacher_samples --stats         # tỉ lệ loại theo group + lý do
python -m scripts.extract_model.03_verify_teacher_samples --fresh         # chấm lại từ đầu (file cũ → data/finetune/archive/)

# 4. File chat → data/finetune/4_final/train.jsonl, val.jsonl, build_stats.json (không gọi API)
python -m scripts.extract_model.04_build_base_dataset [--seed 1] [--val-ratio 0.12]
```

### Bước 5 — model extract v2 (query_context có dấu, prompt extract-v4)

`4_final` giữ làm đầu vào (nhãn nguyên văn, đã train ft-v1). ĐỪNG chạy lại `04_build_base_dataset`: sẽ ghi đè `4_final` bằng prompt mới.

```
python -m scripts.extract_model.05_label_accented_queries                # GỌI OPENAI (CHAT_MODEL, gpt-5.6-luna): nhãn có dấu → data/finetune/accents/labels.jsonl
python -m scripts.extract_model.05_label_accented_queries --stats        # đếm + in nhãn chờ duyệt (accents/review.jsonl: điền "approved" rồi chạy lại)
python -m scripts.extract_model.05_label_accented_queries --apply-golden # thêm query_context_accented vào golden_test.json
python -m scripts.extract_model.06_build_accented_dataset [--seed 1]    # 4_final + nhãn có dấu + tăng cường → data/finetune/5_final (không gọi API)
```

Sửa nhãn sai nghĩa bằng tay: thêm dòng `{"key", "accented"}` vào `accents/corrections.jsonl` rồi chạy lại `--apply-golden` / `06_build_accented_dataset`.

### Bước 6 — model extract v3 (cùng prompt FT với v2)

Không đụng `4_final`, `5_final`; val của `6_final` = val `5_final` (giữ nguyên, biến thể chỉ sinh từ train).

```
python -m scripts.extract_model.07_build_augmented_dataset [--seed 3]    # 5_final → data/finetune/6_final (không gọi API)
python -m scripts.extract_model.08_build_validation_eval_set [--seed 7]       # bộ ĐO data/finetune/val_eval/val_eval.json (đã dựng — không dựng lại khi so v2 / v3)
python -m scripts.evaluation.evaluate_extract_intent --provider llamacpp --label ft-v3-q4 --data data/finetune/val_eval/val_eval.json
```

`07_build_augmented_dataset`:
1) mẫu gốc = train 5_final bỏ bản -nd / -pd;
2) sửa nhãn thay hãng (`LABEL_FIXES`): reset ĐÚNG trường đang chứa hãng cũ — đang loại X → chỉ xem Y: `["excluded_airlines"]`,
   đang chỉ xem X → loại Y: `["preferred_airlines"]`, cùng loại trường: chính trường đó;
3) biến thể bằng code cho luật thiếu mẫu (bỏ hết bộ lọc, thay hãng, ngày N thiếu tháng, khung giờ, trẻ không rõ tuổi,
   trẻ < 2 tuổi). Biến thể phải qua `rule_violations` (luật của `EXTRACT_PROMPT_FT`), không gần trùng golden_test /
   rag_eval (≥ 0.85, mẫu gốc 0.9) → không thì loại, báo số;
4) bỏ dấu 30 % hết dấu (-nd) + 10 % một phần (-pd) trên các mẫu có dấu: đủ tối thiểu khung giờ trước, rồi chọn tham lam mẫu
   có nhiều từ có dấu chưa từng gặp ở dạng không dấu nhất.
Luật chọn model đã chốt (val_eval): `qc_accent_word_acc` ≥ 0.938 và `state_em` ≥ 0.914 — v3 đạt 0.970 / 0.940.

`04_build_base_dataset` gộp `data/eval/dev.json` vào val và bỏ mẫu gần trùng `data/finetune/test/golden_test.json`.

## Bộ test

```
python -m scripts.extract_model.generate_test_set_batches split [--size 25]    # → data/finetune/test/in/batch_01.txt …
#    dán scripts/extract_model/prompts/test_set_generation_prompt.md + từng lô vào LLM web, dán câu trả lời vào data/finetune/test/out/ cùng tên
python -m scripts.extract_model.generate_test_set_batches merge                # → data/finetune/test/golden_test.json
python -m scripts.extract_model.check_golden_test                        # kiểm nhãn (mặc định golden_test.json)
```

Chấm prompt trên bộ test: `python -m scripts.evaluation.evaluate_extract_intent --prompt v4 --set test`.
Chấm model đã finetune (llama-server đang chạy, `LLAMACPP_URL` mặc định `http://127.0.0.1:8080`; prompt thô dựng bằng `app/ai_orchestrator/llm/local_extract.py`
như node chạy thật):
`python -m scripts.evaluation.evaluate_extract_intent --provider llamacpp --label ft-v1-q4 --set test` → `data/eval/out/ft-v1-q4_test.jsonl`.
