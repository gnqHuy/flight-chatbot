"""
app/core/llm_setup.py — client ChatOpenAI dùng chung của chatbot: extract_llm (đường OpenAI của bước tách ý), chat_model()
(final_response, evaluate_final_response --model), llm_as_judge, llm.

Dựng theo dòng model (openai_chat): model suy luận (gpt-5* / gpt-6* / o* — core/llm_models.is_reasoning_model) → truyền
reasoning_effort (.env FINAL_REASONING_EFFORT / EXTRACT_REASONING_EFFORT, mặc định "none"), temperature CHỈ khi effort
"none"; model khác → temperature như cũ (0; final_response: FINAL_TEMPERATURE), không reasoning_effort. Vì sao (gọi API
thật 29/11/2026, gpt-5.6-luna / gpt-5.6-terra / gpt-6-luna): effort "none" + temperature 0 → 200; effort "low" + temperature
0 → 400 "only the default (1) value is supported". Trước 29/11/2026 mọi client đều truyền temperature, không reasoning_effort.
Không đọc / ghi DB, file.
"""
from functools import lru_cache

from langchain_openai import ChatOpenAI

from app.core import llm_models
from app.core.config import (CHAT_MODEL, EXTRACT_REASONING_EFFORT, FINAL_MODEL, FINAL_REASONING_EFFORT,
                             FINAL_TEMPERATURE, JUDGE_MODEL, OPENAI_API_KEY)

COMMON_OPTIONS = dict(api_key=OPENAI_API_KEY, timeout=30, max_retries=2, stream_usage=True)
DEFAULT_TEMPERATURE = 0
# extract_intent chạy đầu MỌI lượt chat, đầu ra ngắn (JSON vài trăm token) → chờ lâu hơn 20 s thì thử lại còn hơn
EXTRACT_TIMEOUT_SECONDS = 20


def openai_chat(model: str, *, temperature: float = DEFAULT_TEMPERATURE, reasoning_effort: str = "none",
                **overrides) -> ChatOpenAI:
    """ChatOpenAI theo dòng model: suy luận → reasoning_effort, + temperature khi effort "none" (effort khác → API chỉ
    nhận temperature mặc định 1, gửi 0 bị 400); còn lại → temperature (không reasoning_effort — model thường không nhận).
    overrides: ghi đè tham số chung (timeout, max_retries…)."""
    options = {**COMMON_OPTIONS, **overrides}
    if llm_models.is_reasoning_model(model):
        options["reasoning_effort"] = reasoning_effort
    if llm_models.accepts_temperature(model, reasoning_effort):
        options["temperature"] = temperature
    return ChatOpenAI(model=model, **options)


llm = openai_chat(CHAT_MODEL, reasoning_effort=EXTRACT_REASONING_EFFORT)
extract_llm = openai_chat(CHAT_MODEL, reasoning_effort=EXTRACT_REASONING_EFFORT, timeout=EXTRACT_TIMEOUT_SECONDS)
llm_as_judge = openai_chat(JUDGE_MODEL, reasoning_effort=FINAL_REASONING_EFFORT)


@lru_cache(maxsize=8)
def chat_model(model: str) -> ChatOpenAI:
    """ChatOpenAI theo tên model cho final_response (FINAL_MODEL; evaluate_final_response --model ghi đè) — tham số chung, riêng
    temperature = FINAL_TEMPERATURE (.env) hoặc reasoning_effort = FINAL_REASONING_EFFORT (model suy luận)."""
    return openai_chat(model, temperature=FINAL_TEMPERATURE, reasoning_effort=FINAL_REASONING_EFFORT)


final_llm = chat_model(FINAL_MODEL)
