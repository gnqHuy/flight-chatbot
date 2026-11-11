from langchain_openai import ChatOpenAI

from app.core.config import CHAT_MODEL, JUDGE_MODEL, OPENAI_API_KEY

_common = dict(api_key=OPENAI_API_KEY, temperature=0, timeout=30, max_retries=2, stream_usage=True)

llm = ChatOpenAI(model=CHAT_MODEL, **_common)
llm_as_judge = ChatOpenAI(model=JUDGE_MODEL, **_common)
