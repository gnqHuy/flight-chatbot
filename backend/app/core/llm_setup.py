from functools import lru_cache

from langchain_openai import ChatOpenAI

from app.core.config import (CHAT_MODEL, FINAL_MODEL, FINAL_TEMPERATURE, JUDGE_MODEL, OPENAI_API_KEY,
                             QUERY_ACCENT_MODEL, QUERY_ACCENT_TIMEOUT)

_common = dict(api_key=OPENAI_API_KEY, temperature=0, timeout=30, max_retries=2, stream_usage=True)

llm = ChatOpenAI(model=CHAT_MODEL, **_common)
# extract_intent chạy đầu MỌI lượt chat, đầu ra ngắn (JSON vài trăm token) → chờ lâu hơn 20 s thì thử lại còn hơn
EXTRACT_TIMEOUT_SECONDS = 20
extract_llm = ChatOpenAI(model=CHAT_MODEL, **{**_common, "timeout": EXTRACT_TIMEOUT_SECONDS, "max_retries": 2})
llm_as_judge = ChatOpenAI(model=JUDGE_MODEL, **_common)
# thêm dấu câu hỏi không dấu trước khi tìm chính sách (rag/retrieval.restore_accents): nằm trên đường chờ của lượt chat →
# không thử lại, quá QUERY_ACCENT_TIMEOUT thì tìm bằng câu gốc
accent_llm = ChatOpenAI(model=QUERY_ACCENT_MODEL, **{**_common, "timeout": QUERY_ACCENT_TIMEOUT, "max_retries": 0})


@lru_cache(maxsize=8)
def chat_model(model: str) -> ChatOpenAI:
    """ChatOpenAI theo tên model cho final_response (FINAL_MODEL; eval_final --model ghi đè) — tham số chung, riêng
    temperature = FINAL_TEMPERATURE (.env)."""
    return ChatOpenAI(model=model, **{**_common, "temperature": FINAL_TEMPERATURE})


final_llm = chat_model(FINAL_MODEL)
