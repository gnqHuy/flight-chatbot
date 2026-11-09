from langchain_openai import ChatOpenAI

from app.core.config import OPENAI_API_KEY

_common = dict(api_key=OPENAI_API_KEY, temperature=0, timeout=30, max_retries=2, stream_usage=True)

llm = ChatOpenAI(model="gpt-4o-mini", **_common)
llm_as_judge = ChatOpenAI(model="gpt-4o", **_common)
