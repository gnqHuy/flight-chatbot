"""
scripts/extract_model/golden_and_training_paths.py — đường dẫn của dữ liệu extract v4 (một chỗ duy nhất). Chỉ khai báo, không tạo thư mục.

Đầu vào cũ chỉ ĐỌC: 6_final (train / val), golden_test cũ, rag_eval, rag_eval_v2. Mọi đầu ra mới nằm dưới data/finetune/v4/.
"""
from scripts.evaluation import paths as eval_paths
from scripts.extract_model import paths as finetune_paths
from scripts.paths import BACKEND

V4_DATA = finetune_paths.DATA / "v4"
PROMPTS_DIR = BACKEND / "scripts" / "extract_model" / "prompts"

# bước 1 — Luna rà nhãn 6_final (10_audit_labels_with_llm.py)
AUDIT_DIR = V4_DATA / "audit"
AUDIT_CACHE = AUDIT_DIR / "luna_cache.jsonl"          # đầu ra thô của Luna theo id — chạy lại không gọi lại
AUDIT_JSONL = AUDIT_DIR / "luna_audit.jsonl"
AUDIT_SUMMARY = AUDIT_DIR / "audit_summary.md"
AUDIT_REVIEW = AUDIT_DIR / "disagreements_review.md"
AUDIT_CONFIG = AUDIT_DIR / "run_config.json"

# bước 2 — golden_test_v2 (golden_v2.py)
TEST_V2_DIR = V4_DATA / "test_v2"
SKELETON = TEST_V2_DIR / "golden_test_v2_skeleton.json"
# sha256 người dùng chốt — file khác → dừng (không chạy trên khung đã bị sửa ngoài ý muốn). 30/11/2026: a6e1b70b…;
# 01/12/2026: sửa chat_history 5 ô khứ hồi (G376, G382, G388, G394, G400) cho khớp current_filters
SKELETON_SHA256 = "14df46866fd39c51f24cbd187e850cdccf1ede553a8f92cfe8366ff357c1259a"
WRITTEN = TEST_V2_DIR / "written.jsonl"                 # Terra: user_message + message_accented
ACCENT_CHECK = TEST_V2_DIR / "accent_check.jsonl"      # Gemini soát message_accented của câu noisy
LABELED = TEST_V2_DIR / "labeled.jsonl"                 # Gemini: expected_output (mỗi lần thử 1 dòng)
REQUIREMENT_CHECK = TEST_V2_DIR / "requirement_check.jsonl"    # Gemini chấm câu khớp requirement
GOLDEN_V2_DRAFT = TEST_V2_DIR / "golden_test_v2_draft.json"   # golden_v2.py ghép từ cache (trước duyệt)
GOLDEN_V2 = TEST_V2_DIR / "golden_test_v2.json"               # apply_review.py: bản nháp + quyết định duyệt
REVIEW_DECISIONS = TEST_V2_DIR / "golden_v2_review_decisions.md"
REVIEW_REWRITES = TEST_V2_DIR / "review_rewrite.jsonl"        # Terra viết lại câu theo quyết định duyệt
REVIEW_LABELS = TEST_V2_DIR / "review_label.jsonl"            # Gemini gán nhãn câu mới / viết lại
CHANGES_V2 = TEST_V2_DIR / "changes_v2.md"
GOLDEN_V2_CARD = TEST_V2_DIR / "golden_test_v2_card.md"
# sha256 golden_test_v2.json khi người dùng chốt (rỗng = chưa khoá). Đã khoá → apply_review từ chối ghi đè.
GOLDEN_V2_SHA256 = "dc44c1c5e01de891d12e5ee8ebb230cb98a0cdd13f0f26db35ec8b769b78fafe"    # khoá 01/12/2026
REVIEW_V2 = TEST_V2_DIR / "review_v2.md"
STATS_V2 = TEST_V2_DIR / "stats_v2.json"
GOLDEN_V2_CONFIG = TEST_V2_DIR / "run_config.json"

WRITE_PROMPT = PROMPTS_DIR / "golden_write_prompt.md"
ACCENT_PROMPT = PROMPTS_DIR / "golden_accent_prompt.md"
LABEL_PROMPT = PROMPTS_DIR / "golden_label_prompt.md"
REQUIREMENT_PROMPT = PROMPTS_DIR / "golden_requirement_prompt.md"

# bộ đối chiếu gần trùng (chỉ đọc)
TRAIN_6, VAL_6 = finetune_paths.V3_TRAIN, finetune_paths.V3_VAL
GOLDEN_OLD = finetune_paths.GOLDEN_TEST
RAG_EVAL = eval_paths.RAG_EVAL
RAG_EVAL_V2 = BACKEND.parent.parent / "thesis_eval_export_20261130" / "rag_eval_v2" / "rag_eval_v2.jsonl"
