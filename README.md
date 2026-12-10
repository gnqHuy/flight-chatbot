# ✈️ Intelligent Flight Booking Chatbot

> **Graduation Thesis Project**
> Building an Intelligent Chatbot System for Flight Search and Booking using Large Language Models (LLMs), ReAct Agent, Retrieval-Augmented Generation (RAG), and Model Context Protocol (MCP).

> [!IMPORTANT]
> **The latest version lives on the [`develop_4.0`](https://github.com/gnqHuy/flight-chatbot/tree/develop_4.0) branch.**
> This `main` branch keeps the previous version (ReAct Agent + MCP servers + PGVector), described in the sections below.
> Version 4.0 replaces it with a LangGraph task pipeline, a fine-tuned local intent-extraction model (Qwen 3.5 2B, GGUF via llama.cpp),
> hybrid RAG on Qdrant (dense + BM25, Vietnamese reranker), generative UI forms and an admin site for the knowledge-base pipeline.
> To run the current version, follow **[Installation & Setup (develop_4.0)](#-installation--setup-develop_40)**.

---

# 📖 Introduction

The rapid growth of online flight booking platforms has significantly improved accessibility for travelers. However, the overall user experience of existing systems remains fragmented and inefficient when users need to search, compare, analyze, and verify information across multiple airlines simultaneously.

Traditional Online Travel Agency (OTA) platforms still require users to manually:

* fill search forms,
* compare dozens of flight results,
* check baggage policies,
* verify refund conditions,
* and search for promotions across different airline websites.

This process is time-consuming, repetitive, and often causes users to miss important information or promotional offers.

To address these limitations, this project proposes an **Intelligent Flight Booking Chatbot** that allows users to interact entirely through natural language instead of traditional forms and filters.

Rather than acting as a simple FAQ chatbot, the system is designed as an AI-powered conversational assistant capable of:

* understanding complex user intents,
* orchestrating multiple business workflows,
* retrieving real-time flight information,
* analyzing and comparing flights,
* and answering airline policy or promotion-related questions within a single conversation flow.

---

# 🎯 Project Objectives

The project aims to build a conversational AI system capable of:

* Searching and filtering flights using natural language
* Comparing and analyzing flight options across airlines
* Handling multiple intents within a single user message
* Retrieving airline policies and promotions through RAG
* Reducing hallucination by grounding responses on real retrieved data
* Providing a scalable AI architecture using MCP and LangGraph

---

# 🌟 Key Features

## 🔍 Natural Language Flight Search

Users can search flights conversationally without manually filling traditional forms.

Example:

> “Find me the cheapest flight from Hanoi to Phu Quoc tomorrow morning.”

The chatbot automatically extracts:

* departure and destination,
* travel dates,
* passenger information,
* airline preferences,
* seat classes,
* and additional constraints.

---

## ⚖️ Flight Analysis & Comparison

The system supports:

* flight comparison,
* ticket analysis,
* baggage comparison,
* transit evaluation,
* and price optimization.

Users can save flights into a personal comparison cart and ask the chatbot to analyze trade-offs between different options.

---

## 🧠 Multi-Intent Conversational AI

One of the core contributions of the thesis is the ability to process **multiple intents simultaneously within a single conversation turn**.

Example:

> “Find flights from Hanoi to Da Nang this weekend and tell me which airlines currently have baggage promotions.”

Instead of forcing users to ask separate questions step-by-step, the system can:

* search flights,
* retrieve promotions,
* and combine results coherently in one response.

---

## 🔗 ReAct Agent with MCP Architecture

The system is implemented using the **ReAct (Reasoning + Acting)** approach combined with the **Model Context Protocol (MCP)** architecture.

The ReAct Agent:

1. analyzes the user request,
2. determines which tools should be executed,
3. calls external systems through MCP Servers,
4. receives results,
5. continues reasoning if necessary,
6. and finally generates the response.

This architecture separates:

* AI reasoning,
* business logic,
* and external integrations

into independent services for better scalability and maintainability.

---

## 📚 Retrieval-Augmented Generation (RAG)

The chatbot uses RAG to answer questions related to:

* baggage policies,
* refund conditions,
* check-in procedures,
* airline regulations,
* and promotions.

Instead of relying solely on the LLM’s internal knowledge, the system retrieves real airline information from an internal knowledge base before generating responses, helping reduce hallucination and improve factual accuracy.

---

## 🔄 Automated ETL Pipeline

The project includes an automated ETL pipeline for collecting airline knowledge.

The pipeline performs:

* web crawling,
* data cleaning,
* LLM-based normalization,
* document chunking,
* embedding generation,
* and vector storage.

Collected data is stored in PostgreSQL + PGVector for semantic retrieval.

---

# 🏗️ System Architecture

The system follows a microservice-oriented architecture using Docker containers.

Core architectural components include:

* **Frontend (Next.js)**
  Conversational UI and interactive flight display.

* **FastAPI Backend**
  API Gateway and AI orchestration layer.

* **LangGraph ReAct Agent**
  State-based AI workflow management and tool orchestration.

* **Flight MCP Server**
  Handles flight search, filtering, caching, and flight analysis.

* **Knowledge MCP Server**
  Handles RAG retrieval for airline policies and promotions.

* **Redis Cache**
  Stores temporary flight search results to reduce API latency and cost.

* **PostgreSQL + PGVector**
  Stores user data, conversations, and semantic embeddings.

---

# 🛠️ Technology Stack

| Category           | Technologies                                     |
| ------------------ | ------------------------------------------------ |
| Frontend           | Next.js, React, TailwindCSS                      |
| Backend            | FastAPI, Python                                  |
| AI Frameworks      | LangChain, LangGraph                             |
| LLMs               | GPT-4o-mini, Gemini 2.5 Flash, DeepSeek V4 Flash |
| AI Architecture    | ReAct Agent                                      |
| Communication      | MCP (Model Context Protocol)                     |
| Database           | PostgreSQL                                       |
| Vector Storage     | PGVector                                         |
| Cache              | Redis                                            |
| Containerization   | Docker, Docker Compose                           |
| Flight Data Source | Duffel API                                       |

---

# 🚀 Research Contributions

This thesis contributes several important aspects:

* Applying ReAct Agent architecture to flight booking conversations
* Integrating MCP into a real-world AI application
* Supporting multi-intent execution in conversational workflows
* Combining RAG with airline knowledge retrieval
* Building a modular AI microservice architecture
* Evaluating multiple LLM candidates based on:

  * response quality,
  * hallucination rate,
  * latency,
  * and operational cost

---

# 🚀 Installation & Setup (develop_4.0)

These steps run the **current version** from the [`develop_4.0`](https://github.com/gnqHuy/flight-chatbot/tree/develop_4.0) branch.
The old setup of this `main` branch (MCP servers, PGVector) is no longer maintained.

## Prerequisites

* Docker Desktop (on Windows: WSL 2 backend) with **NVIDIA GPU support**. The intent-extraction model, the embedding model and
  the reranker run on the GPU: an NVIDIA card with **≥ 4 GB VRAM** and a recent driver.
* About 6 GB of RAM for Docker (WSL 2: `memory=6GB` in `%UserProfile%\.wslconfig`).
* Git.
* API keys: **OpenAI** (final answers) and **Duffel** (flight search, a test token is enough).

## 1️⃣ Clone the `develop_4.0` branch

```bash
git clone -b develop_4.0 https://github.com/gnqHuy/flight-chatbot.git project
mkdir models          # next to the clone: docker-compose mounts ../models into the llama.cpp container
cd project
```

Resulting layout:

```
<workspace>/
├── models/      # GGUF files of the intent-extraction model
└── project/     # this repository (backend/, frontend/, docker-compose.yml)
```

## 2️⃣ Models and data that are not in the repository

| What | Where it goes | Notes |
| --- | --- | --- |
| Intent-extraction model `qwen35-2b-extract-v5.Q4_K_M.gguf` | `<workspace>/models/` | Fine-tuned Qwen 3.5 2B, served by llama.cpp. Without it, set `EXTRACT_PROVIDER=openai` (slower, uses OpenAI instead). |
| Embedding `AITeamVN/Vietnamese_Embedding` and reranker `AITeamVN/Vietnamese_Reranker` | Hugging Face cache (`~/.cache/huggingface`, or `HF_CACHE_DIR`) | The backend container runs with `HF_HUB_OFFLINE=1`, so download them once beforehand: `huggingface-cli download AITeamVN/Vietnamese_Embedding` and `huggingface-cli download AITeamVN/Vietnamese_Reranker`. |
| Knowledge base (Qdrant collection, alias `airline_kb_vi_v2`) | `project/qdrant_data/` | Restore a Qdrant snapshot of the collection, or rebuild it with the knowledge-base pipeline from the admin site (crawl → extract → format → chunk → index; calls OpenAI, takes hours). |

## 3️⃣ Configure environment variables

### Root — `project/.env` (read by docker-compose)

```env
DB_PASSWORD=your_postgres_password
EXTRACT_GGUF_FILE=qwen35-2b-extract-v5.Q4_K_M.gguf
# HF_CACHE_DIR=C:/Users/<you>/.cache/huggingface   # only if the cache is not in the default location
```

### Backend — `project/backend/.env`

```env
OPENAI_API_KEY=your_openai_api_key
DUFFEL_ACCESS_TOKEN=your_duffel_token
SECRET_KEY=a_long_random_string
DATABASE_URL=postgresql://postgres:your_postgres_password@localhost:5432/flight_chatbot   # overridden inside Docker

EXTRACT_PROVIDER=llamacpp          # or "openai" if you do not have the GGUF model
KB_COLLECTION=airline_kb_vi_v2
EMBED_DEVICE=cuda
PIPELINE_WORKER_EMBED_DEVICE=cpu   # the pipeline worker leaves the 4 GB GPU to the chatbot
ADMIN_EMAILS=you@example.com       # accounts promoted to admin at startup (comma-separated)
```

The frontend needs no `.env` when run with Docker: the API URL (`http://localhost:8000/api/v1`) is set at build time.

## 4️⃣ Start the system

```bash
docker compose up -d                          # PostgreSQL, Redis, Qdrant
docker compose --profile app up -d --build    # llama.cpp server, FastAPI backend, Next.js frontend
```

Database tables are created automatically when the backend starts. The first build downloads PyTorch (CUDA) and Chromium,
so it takes a while.

## 5️⃣ Check that everything is running

| Service | URL / command | Expected |
| --- | --- | --- |
| Chat UI | http://localhost:3000 | Chat page, admin pages under `/admin` |
| Backend API | http://localhost:8000/docs | Swagger UI |
| Extraction model | `curl http://127.0.0.1:8080/health` | `{"status":"ok"}` (`503` while loading) |
| Backend logs | `docker logs -f flight_chatbot_backend` | `RAG models ready: embed on cuda …, rerank on cuda …` then `Application startup complete` |
| Containers | `docker compose --profile app ps` | all `Up` |

Then ask the chatbot a policy question (e.g. *"Hành lý xách tay của Vietjet được bao nhiêu kg?"*) and a flight search
(e.g. *"Tìm vé Hà Nội đi Đà Nẵng ngày mai"*).

More details (local development without Docker, running the extraction model on Windows, evaluation scripts) are in
[`backend/README.md`](https://github.com/gnqHuy/flight-chatbot/blob/develop_4.0/backend/README.md) and
[`backend/scripts/README.md`](https://github.com/gnqHuy/flight-chatbot/blob/develop_4.0/backend/scripts/README.md) on the `develop_4.0` branch.

---

# 👨‍💻 Author

* **Author:** Mễ Quang Huy
* **University:** VNU University of Engineering and Technology
* **Major:** Information Technology
* **Supervisor:** TS. Lê Phê Đô
* **Timeline:** 2025 – 2026

---

# 📄 Thesis Information

This project was developed as a Bachelor's Graduation Thesis titled:

> **“Xây dựng hệ thống Chatbot hỗ trợ tìm kiếm và đặt vé máy bay”**

The thesis focuses on applying Large Language Models, ReAct Agents, MCP architecture, and RAG systems into a real-world conversational flight booking assistant.
