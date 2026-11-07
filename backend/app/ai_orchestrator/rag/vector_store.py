"""
app/ai_orchestrator/rag/vector_store.py
"""
from langchain_openai import OpenAIEmbeddings

from app.core.config import OPENAI_API_KEY

shared_embeddings = OpenAIEmbeddings(model="text-embedding-3-small", api_key=OPENAI_API_KEY)