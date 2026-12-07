"""
scripts/extract_model/paths.py — MỌI đường dẫn của dữ liệu finetune extract_intent (một chỗ duy nhất; xem README.md).

Chỉ khai báo, không tạo thư mục lúc import — script ghi file gọi ensure_dir / ensure_parent ngay trước khi ghi.
Code ở scripts/extract_model/, dữ liệu ở backend/data/finetune/ (scripts/paths.DATA) — đánh số theo thứ tự các bước:
1_scenarios → 2_gemini → 3_verified → 4_final (ft-v1) → accents + 5_final (ft-v2) → 6_final (ft-v3, đang dùng).
"""
from pathlib import Path

from scripts import paths as common_paths
from scripts.evaluation import paths as eval_paths

ROOT = common_paths.BACKEND / "scripts" / "extract_model"
DATA = common_paths.DATA / "finetune"
PROMPTS_DIR = ROOT / "prompts"

# bước 1 — pipeline/scenarios.py
SCENARIOS = DATA / "1_scenarios" / "scenarios.jsonl"
# bước 2 — pipeline/gemini_batches.py: lô dán vào Gemini (in) / câu trả lời dán về (out) → realized.jsonl
GEMINI_DIR = DATA / "2_gemini"
GEMINI_IN = GEMINI_DIR / "in"
GEMINI_OUT = GEMINI_DIR / "out"
REALIZED = GEMINI_DIR / "realized.jsonl"
# bước 3 — pipeline/verify.py
VERIFIED = DATA / "3_verified" / "verified.jsonl"
# bước 4 — pipeline/build.py
FINAL_DIR = DATA / "4_final"
TRAIN = FINAL_DIR / "train.jsonl"
VAL = FINAL_DIR / "val.jsonl"
BUILD_STATS = FINAL_DIR / "build_stats.json"
# bước 5 — model extract v2 (query_context có dấu): pipeline/accents.py gán nhãn, pipeline/build_v2.py dựng 5_final từ 4_final
ACCENT_DIR = DATA / "accents"
ACCENT_LABELS = ACCENT_DIR / "labels.jsonl"
ACCENT_CORRECTIONS = ACCENT_DIR / "corrections.jsonl"   # sửa tay nhãn sai nghĩa: {"key", "accented"}
ACCENT_REVIEW = ACCENT_DIR / "review.jsonl"       # nhãn model thêm dấu sai chữ — người dùng điền "approved"
V2_DIR = DATA / "5_final"
V2_TRAIN = V2_DIR / "train.jsonl"
V2_VAL = V2_DIR / "val.jsonl"
V2_STATS = V2_DIR / "build_stats.json"
# bước 6 — model extract v3: pipeline/build_v3.py dựng 6_final từ 5_final (sửa nhãn thay hãng, biến thể luật thiếu mẫu,
# bỏ dấu 30 % / 10 %); val = val 5_final. tools/val_eval.py dựng bộ ĐO val_eval (không train) — so v2 / v3 trên cùng file
V3_DIR = DATA / "6_final"
V3_TRAIN = V3_DIR / "train.jsonl"
V3_VAL = V3_DIR / "val.jsonl"
V3_STATS = V3_DIR / "build_stats.json"
VAL_EVAL = DATA / "val_eval" / "val_eval.json"

# bộ test — testset/test_batches.py, testset/check_test.py; evaluate_extract_intent.py --set test đọc GOLDEN_TEST
TEST_DIR = DATA / "test"
TEST_IN = TEST_DIR / "in"
TEST_OUT = TEST_DIR / "out"
TEST_SKELETON = TEST_DIR / "golden_test_skeleton.json"
GOLDEN_TEST = TEST_DIR / "golden_test.json"

REVIEW_DIR = DATA / "review"        # ghi chú duyệt tay (review_*.md, redo_ids.txt)
ARCHIVE_DIR = DATA / "archive"      # verified.jsonl cũ khi verify --fresh

# bộ dev chấm prompt (data/eval/) — build.py gộp vào val
EVAL_DEV = eval_paths.DEV_SET
# đường dẫn tính từ backend/ cho --help / thông báo (dữ liệu giờ nằm ngoài thư mục code finetune/)
short = common_paths.short


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_parent(path: Path) -> Path:
    """Tạo thư mục chứa file sắp ghi; trả lại chính path để viết gọn: ensure_parent(TRAIN).open("w")."""
    ensure_dir(path.parent)
    return path
