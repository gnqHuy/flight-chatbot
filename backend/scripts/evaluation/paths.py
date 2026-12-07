"""
scripts/evaluation/paths.py — MỌI đường dẫn dữ liệu / kết quả của các script đánh giá (evaluate_final_response, build_final_response_cases,
evaluate_extract_intent, dump_retrieval_topk, export_chat_turns). Dữ liệu ở backend/data/eval/ (lên git), kết quả ở data/eval/out/ và
data/eval/topk/ (KHÔNG lên git — .gitignore). Chỉ khai báo, không tạo thư mục lúc import.
"""
from scripts.paths import DATA

EVAL_DATA = DATA / "eval"
FINAL_EVAL = EVAL_DATA / "final_eval.jsonl"            # build_final_response_cases ghi, evaluate_final_response đọc
DEV_SET = EVAL_DATA / "dev.json"                       # evaluate_extract_intent --set dev; finetune build gộp vào val
QUESTIONS = EVAL_DATA / "eval_questions_90.json"       # dump_retrieval_topk
GOLDEN_100 = EVAL_DATA / "golden_dataset_100.json"     # 100 câu intent chuẩn (giữ nguyên để so qua các lần chạy)
# admin 👎 → app/services/admin/intent_dataset.DATASET_PATH ghi file này lúc chạy (app không import scripts/)
GOLDEN_FEEDBACK = EVAL_DATA / "golden_feedback.json"
# bộ đánh giá truy xuất (RAG giai đoạn A): build_retrieval_dev_set ghi bản nháp + CSV duyệt → --apply-review ghi RAG_EVAL
RAG_EVAL_DRAFT = EVAL_DATA / "rag_eval_draft.jsonl"
RAG_EVAL_REVIEW = EVAL_DATA / "rag_eval_review.csv"
RAG_EVAL = EVAL_DATA / "rag_eval.jsonl"                # bản đã duyệt — rag_eval đọc
EXTRACT_CACHE = EVAL_DATA / "extract_cache.jsonl"      # cache_extract_queries ghi (gọi extract thật), rag_eval --use-extract-cache đọc
FAQ_QUESTIONS = DATA / "archive" / "dum_data" / "faq_questions.md"   # 1–107: Vietjet (kể cả Thai Vietjet), 108+: VNA
KB_STATS_DIR = DATA / "kb_stats"                       # thống kê kho theo ngày (08_topic_coverage.csv: chủ đề thiếu)
OUT_DIR = EVAL_DATA / "out"                           # kết quả evaluate_final_response / evaluate_extract_intent / export_chat_turns
TOPK_DIR = EVAL_DATA / "topk"                          # kết quả dump_retrieval_topk
