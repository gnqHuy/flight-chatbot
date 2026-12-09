"""
app/core/config.py
"""
import os

from dotenv import load_dotenv

load_dotenv()


def get_env(name: str, default: str | None = None, required: bool = False) -> str | None:
    """Đọc biến môi trường, coi chuỗi rỗng như chưa đặt; báo lỗi nếu biến bắt buộc bị thiếu."""
    value = os.getenv(name)
    if value not in (None, ""):
        return value
    if required:
        raise ValueError(f"Thiếu biến môi trường bắt buộc '{name}' trong .env")
    return default


OPENAI_API_KEY = get_env("OPENAI_API_KEY", required=True)
# model OpenAI của bước tách ý (extract_intent: chính, hoặc dự phòng khi model local lỗi). gpt-5.6-luna 29/11/2026
# (val_eval 450 câu, extract-v4, function_calling, effort "none"): state EM 0.924, frame EM 0.880, entity F1 0.957, thêm
# dấu (EM) 0.720, latency p90 1,71 s (max 5,2 s < timeout 20 s). gpt-6-luna loại: entity precision 0.18 (điền ~13 trường
# thừa / câu)
CHAT_MODEL = get_env("CHAT_MODEL", default="gpt-5.6-luna")
# model soạn câu trả lời cuối (final_response_node, playground). Tách khỏi CHAT_MODEL (extract) để thử model mạnh hơn cho
# phần chính sách mà không đổi bước tách ý; evaluate_final_response --model ghi đè cho từng lần chạy.
# gpt-5.6-luna 29/11/2026 (evaluate_final_response final-v2, 4 lượt / model): coverage 0.963 cả 4 lượt, latency p90 ca LLM 2,8 s,
# chi phí / lượt 59 ca $0.025; gpt-6-luna rẻ nhất nhưng coverage 0.898–0.926
FINAL_MODEL = get_env("FINAL_MODEL", default="gpt-5.6-luna")
# temperature của model soạn câu trả lời cuối (llm_setup.chat_model). 0 = ổn định nhất giữa các lần hỏi giống nhau — eval
# 2 lần liên tiếp vẫn lệch ý (health-clearance mất mốc 07 / 14 ngày ở lần 2, 23/11/2026) nên giữ 0, chỉ đổi khi thử nghiệm
FINAL_TEMPERATURE = float(get_env("FINAL_TEMPERATURE", default="0"))
# mức suy luận khi model là dòng suy luận (gpt-5* / gpt-6* / o* — core/llm_models.is_reasoning_model): llm_setup truyền
# reasoning_effort, temperature chỉ khi effort "none" (effort khác → API chỉ nhận temperature mặc định 1 — đo 29/11/2026).
# "none" = thấp nhất ("minimal" bị từ chối, 27/11/2026).
# FINAL_*: final_response (chat_model) + llm_as_judge; EXTRACT_*: extract_llm (đường OpenAI của tách ý) + llm
FINAL_REASONING_EFFORT = get_env("FINAL_REASONING_EFFORT", default="none").strip().lower()
EXTRACT_REASONING_EFFORT = get_env("EXTRACT_REASONING_EFFORT", default="none").strip().lower()
# 1 → final_response_node log (INFO) đủ input gửi LLM mỗi lượt: context, known_info, history (không cắt). chat_turn_logs
# chỉ lưu final_context = node_results đã cắt, thiếu ghi chú giao diện / known_info / history. Mặc định tắt (log dài).
DEBUG_FINAL_PROMPT = get_env("DEBUG_FINAL_PROMPT", default="0").strip() == "1"
# giám khảo (llm_setup.llm_as_judge, evaluate_final_response faithful): gpt-5.6-terra (người dùng chọn 29/11/2026)
JUDGE_MODEL = get_env("JUDGE_MODEL", default="gpt-5.6-terra")

# ── model extract_intent (ai_orchestrator/llm/local_extract.py) ──
# llamacpp = Qwen finetune chạy local bằng llama-server, lỗi → fallback CHAT_MODEL; openai = chỉ CHAT_MODEL (mặc định,
# để máy chưa bật llama-server chạy như cũ)
EXTRACT_PROVIDERS = ("openai", "llamacpp")
EXTRACT_PROVIDER = get_env("EXTRACT_PROVIDER", default="openai").strip().lower()
if EXTRACT_PROVIDER not in EXTRACT_PROVIDERS:
    raise ValueError(f"EXTRACT_PROVIDER='{EXTRACT_PROVIDER}' không hợp lệ — chọn {' | '.join(EXTRACT_PROVIDERS)}")
# gốc server, không kèm /completion. 127.0.0.1 chứ không localhost: Windows thử IPv6 ::1 trước → chậm ~2 s mỗi request
LLAMACPP_URL = get_env("LLAMACPP_URL", default="http://127.0.0.1:8080").rstrip("/")
LLAMACPP_TIMEOUT = float(get_env("LLAMACPP_TIMEOUT", default="10"))    # giây; quá → fallback OpenAI cho lượt đó
# 1 = demo / eval: llama-server không sẵn sàng lúc khởi động → server dừng (llm/extract_health) thay vì âm thầm fallback
EXTRACT_REQUIRE_LOCAL = get_env("EXTRACT_REQUIRE_LOCAL", default="0").strip() == "1"

# ── truy xuất kho tri thức (rag/retrieval.py) — đổi qua .env để thử cấu hình, script đánh giá ghi đè từng lần chạy ──
RAG_CANDIDATES = int(get_env("RAG_CANDIDATES", default="50"))            # ứng viên hybrid đưa vào rerank (trước: 30)
RAG_TOP_K = int(get_env("RAG_TOP_K", default="10"))                      # tối đa chunk đưa cho LLM (trước: 6)
# dưới ngưỡng coi như không liên quan. 0.05 → 0.02 (23/11/2026, bộ eval dev, rerank kèm tiêu đề): điểm top-1 câu có đáp án
# p10 0.017, câu không có đáp án p50 0.008 → 0.05 cắt mất > 10 % câu có đáp án; báo thiếu sai 0.17 → 0.11
RAG_MIN_RERANK = float(get_env("RAG_MIN_RERANK", default="0.02"))
# giữ chunk có điểm rerank ≥ RAG_REL_THRESHOLD × điểm top-1 của từng hãng (bỏ đuôi điểm thấp xa top-1). 0 = tắt.
# 0.2: độ chính xác context 0.27 → 0.33, Recall@10 không đổi (eval dev 23/11/2026); 0.3 làm Recall VJ giảm
RAG_REL_THRESHOLD = float(get_env("RAG_REL_THRESHOLD", default="0.2"))
# rerank chấm "<tiêu đề> > <mục>\n<nội dung>" thay vì chỉ nội dung (rag/retrieval.rerank_document): FAQ để câu hỏi trong
# tên mục → chỉ nội dung thì rerank không thấy câu hỏi. Hit@1 dev 0.50 → 0.64. 0 = tắt (như trước 23/11/2026)
RAG_RERANK_WITH_TITLE = get_env("RAG_RERANK_WITH_TITLE", default="1").strip() == "1"
# model rerank (rag/embeddings.py): độ dài tối đa 1 cặp (câu hỏi + chunk, token; dài hơn bị cắt), nạp fp16 khi chạy
# GPU (CPU luôn fp32), số cặp mỗi lô predict. 24/11/2026: chuỗi rerank kèm tiêu đề > 512 token = 4,6 % chunk chính sách;
# 1024 → 512: eval dev mọi chỉ số giữ nguyên, rerank trung vị 0,98 → 0,86 s / câu, p90 1,73 → 1,52 s (fp16, batch 32)
RAG_RERANK_MAX_LEN = int(get_env("RAG_RERANK_MAX_LEN", default="512"))
RAG_RERANK_FP16 = get_env("RAG_RERANK_FP16", default="1").strip() == "1"
RAG_RERANK_BATCH = int(get_env("RAG_RERANK_BATCH", default="32"))
RAG_MAX_PER_URL = int(get_env("RAG_MAX_PER_URL", default="3"))           # 1 trang không chiếm hết top (fare-* dài)
# Chọn xong mà còn chỗ trống trong top_k → lấy bù chunk từng bị chặn vì trang đã đủ RAG_MAX_PER_URL (vẫn qua mọi ngưỡng).
# Vì sao (09/12/2026, câu Sky Care "chuyến bay bị huỷ"): mọi thông tin nằm ở 2 trang → chỉ 6/10 chỗ được dùng, đoạn FAQ
# "bị thay đổi chuyến bay" (rerank 0.60) bị bỏ, còn đoạn danh sách link (ngoài top 10) lại được dùng. 0 = tắt.
RAG_BACKFILL_PER_URL = get_env("RAG_BACKFILL_PER_URL", default="1").strip() == "1"
RAG_CONTEXT_MAX_TOKENS = int(get_env("RAG_CONTEXT_MAX_TOKENS", default="6000"))   # cắt context theo thứ tự rerank
# 2 chunk giống nhau ≥ tỉ lệ này (sau chuẩn hoá khoảng trắng / dấu câu) → giữ 1 (vd trang fare-…-eco và …-eco-popup).
# 1.0 = chỉ bỏ trùng khớp tuyệt đối (như trước)
RAG_NEAR_DUP_RATIO = float(get_env("RAG_NEAR_DUP_RATIO", default="0.9"))
# chunk chính sách có nội dung (đoạn cha hoặc chính nó) ít hơn chừng này từ → bỏ trước rerank: đoạn chỉ có tiêu đề
# ("Hành khách cần xác nhận sức khỏe") chiếm suất top_k, LLM không dùng được. 0 = tắt
RAG_MIN_CHUNK_WORDS = int(get_env("RAG_MIN_CHUNK_WORDS", default="15"))
# cùng trang (URL) + nội dung trùng / nằm trọn trong chunk khác → giữ 1 (bản dài hơn). 0 = tắt
RAG_MERGE_CONTAINED = get_env("RAG_MERGE_CONTAINED", default="1").strip() == "1"
# sau rerank: chunk cùng payload content_hash (kho v2 — scripts/knowledge_base/14_deduplicate_chunks) chỉ giữ bản điểm cao nhất, trước luật tối đa
# / trang và top_k. auto = bật khi collection là kho v2 (tên bắt đầu airline_kb_vi_v2); 1 = luôn bật; 0 = tắt.
# Kho v1 không có content_hash → không đổi gì.
RAG_DEDUP_CONTENT_HASH = get_env("RAG_DEDUP_CONTENT_HASH", default="auto").strip().lower()
# truy hồi chính sách (28/11/2026 — câu 1 e8: chunk số kg xách tay VN ở RRF hạng 53 bị cắt, top-10 bị 8 trang
# fare-types chiếm). 0 (mặc định) = như cũ: theo RAG_CANDIDATES (prefetch mỗi nhánh max(40, …), giữ sau RRF = …).
RAG_PREFETCH = int(get_env("RAG_PREFETCH", default="0"))      # điểm mỗi nhánh dense / sparse lấy trước khi gộp RRF
RAG_RRF_KEEP = int(get_env("RAG_RRF_KEEP", default="0"))      # ứng viên giữ sau RRF (= số cặp đưa vào rerank)
# tối đa chunk / "họ trang" (cùng đường dẫn cha của URL, vd …/fare-types/) trong context; 0 = tắt
RAG_MAX_PER_FAMILY = int(get_env("RAG_MAX_PER_FAMILY", default="0"))
# chỉ áp RAG_MAX_PER_FAMILY cho họ có URL chứa 1 trong các đoạn này (cách nhau dấu phẩy, vd
# "/fare-conditions/fare-types/"); rỗng = áp mọi họ. Vì sao (dev100 28/11/2026): cap mọi họ chặn cả bài cẩm nang VJ
# (cùng thư mục cam-nang-du-lich) → câu check-in VJ đúng → sai; ~40 trang fare-types mới là họ chiếm hết top-10
RAG_FAMILY_CAP_PREFIXES = tuple(item.strip() for item in get_env("RAG_FAMILY_CAP_PREFIXES", default="").split(",")
                                if item.strip())
DUFFEL_ACCESS_TOKEN = get_env("DUFFEL_ACCESS_TOKEN", required=True)
# Duffel trả giá bằng USD (đã kiểm tra 11/2026: SGN–BKK, HAN–DAD đều USD) → flight_parser đổi sang VND lúc parse, để
# max_price (VNĐ, do extract ghi), thẻ vé và câu trả lời của bot cùng 1 đơn vị. Tỷ giá cố định (không gọi API tỷ giá).
USD_TO_VND_RATE = float(get_env("USD_TO_VND_RATE", default="25450"))
SECRET_KEY = get_env("SECRET_KEY", required=True)

DATABASE_URL = get_env("DATABASE_URL") or get_env("BACKEND_DATABASE_URL", required=True)
# Checkpoint LangGraph dùng chung DB với app (giống bản cũ). Muốn tách DB riêng thì đặt CHECKPOINT_DATABASE_URL.
# (Không đọc BACKEND_CHECKPOINT_DATABASE_URL: biến này trong .env đang trỏ host Docker "backend_db".)
CHECKPOINT_DATABASE_URL = get_env("CHECKPOINT_DATABASE_URL", default=DATABASE_URL)

ALGORITHM = get_env("ALGORITHM", default="HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(get_env("ACCESS_TOKEN_EXPIRE_MINUTES", default="60"))
