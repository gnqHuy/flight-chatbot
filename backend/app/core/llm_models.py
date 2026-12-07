"""
app/core/llm_models.py — thông tin dùng chung về model OpenAI: dòng model (suy luận hay không) và bảng giá.

Dùng ở: core/llm_setup (dựng ChatOpenAI theo dòng model), tracing/trace_collector + admin/playground (chi phí lượt chat),
data_pipeline (formatter, image_filter, 13_add_chunk_context / judge_retrieval_with_llm qua data_pipeline.config.MODEL_PRICES). Trước 29/11/2026:
is_reasoning_model nằm ở data_pipeline/steps/image_filter, 2 bảng giá riêng (trace_collector.PRICES thiếu model mới →
cost_usd = 0 cho gpt-5.6 / gpt-6). Không đọc / ghi DB, file.
"""
import os

# dòng gpt-5* / gpt-6* / o*: tham số suy luận reasoning_effort (thấp nhất "none"; "minimal" bị từ chối — thử 27/11/2026).
REASONING_PREFIXES = ("gpt-5", "gpt-6", "o1", "o3", "o4")
# temperature với model suy luận — gọi API thật 29/11/2026 (gpt-5.6-luna, gpt-5.6-terra, gpt-6-luna, câu "Trả lời: OK"):
#   effort "none" + temperature 0 → 200 (cả 3 model);
#   effort "low"  + temperature 0 → 400 "'temperature' does not support 0 with this model. Only the default (1) value is
#   supported." (cả 3 model).
# → chỉ gửi temperature khi effort "none" (giữ temperature 0 = câu trả lời ổn định giữa các lần hỏi, xem FINAL_TEMPERATURE).
NO_REASONING_EFFORT = "none"

# Giá USD / 1 triệu token (vào, ra), giá standard (không batch / fast mode, prompt ≤ 272K token). Tra trang giá OpenAI
# 29/11/2026: gpt-5.6-luna 0,20 / 1,20, gpt-5.6-terra 2,00 / 12,00 là giá CHUẨN hiện hành sau đợt giảm giá (giá lúc ra
# mắt: luna 1,00 / 6,00, terra 2,50 / 15,00) — không phải giá khuyến mãi. gpt-6-luna 0,10 / 0,50: giá API OpenAI (ra mắt
# 22/09/2026), người dùng xác minh 29/11/2026. 3 giá cũ giữ biến .env PRICE_* để ghi đè như trước.
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (float(os.getenv("PRICE_4O_MINI_IN", "0.15")), float(os.getenv("PRICE_4O_MINI_OUT", "0.60"))),
    "gpt-4o": (float(os.getenv("PRICE_4O_IN", "2.50")), float(os.getenv("PRICE_4O_OUT", "10.00"))),
    "gpt-4.1-mini": (float(os.getenv("PRICE_41_MINI_IN", "0.40")), float(os.getenv("PRICE_41_MINI_OUT", "1.60"))),
    "gpt-4.1": (2.00, 8.00),
    "gpt-5.6-luna": (0.20, 1.20),
    "gpt-5.6-terra": (2.00, 12.00),
    "gpt-6-luna": (0.10, 0.50),
}
TOKENS_PER_PRICE_UNIT = 1_000_000


def is_reasoning_model(model: str) -> bool:
    """gpt-5* / gpt-6* / o*: dùng reasoning_effort; temperature chỉ nhận khi effort "none" (accepts_temperature)."""
    return model.startswith(REASONING_PREFIXES)


def accepts_temperature(model: str, reasoning_effort: str | None) -> bool:
    """Model có nhận temperature khác mặc định không: model thường → có; model suy luận → chỉ khi effort "none"
    (đo 29/11/2026, xem NO_REASONING_EFFORT)."""
    if not is_reasoning_model(model):
        return True
    return reasoning_effort == NO_REASONING_EFFORT


def price_of(model: str) -> tuple[float, float] | None:
    """(giá vào, giá ra) / 1 triệu token. Tên có hậu tố phiên bản ("gpt-5.6-luna-2026-09-01") → tên dài nhất khớp đầu
    (tên có hậu tố "-mini" trước tên gốc cùng tiền tố). Không biết → None."""
    if model in MODEL_PRICES:
        return MODEL_PRICES[model]
    for name in sorted(MODEL_PRICES, key=len, reverse=True):
        if model.startswith(name):
            return MODEL_PRICES[name]
    return None


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    """Chi phí 1 lượt gọi; model không có giá → 0."""
    price = price_of(model)
    if price is None:
        return 0.0
    return tokens_in / TOKENS_PER_PRICE_UNIT * price[0] + tokens_out / TOKENS_PER_PRICE_UNIT * price[1]
