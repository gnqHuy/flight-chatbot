# ✈️ Intelligent Flight Booking Chatbot — Version 4.0

> **Graduation Thesis Project**
> A Vietnamese conversational assistant for searching, comparing and analysing flights and for answering airline policy
> and promotion questions, built with LangGraph, a fine-tuned local intent-extraction model and hybrid RAG.

> [!NOTE]
> This README describes the **final version (4.0)**. Its source code is on the
> [`develop_4.0`](https://github.com/gnqHuy/flight-chatbot/tree/develop_4.0) branch.
> The previous version (ReAct Agent + MCP servers + PGVector) is documented on
> [`develop_3.1-ReAct`](https://github.com/gnqHuy/flight-chatbot/tree/develop_3.1-ReAct).

---

# 📖 Introduction

Booking a flight online still means filling search forms, comparing dozens of results, and opening each airline's website
to check baggage allowances, change and refund conditions, or current promotions. The information is scattered, and
important details are easy to miss.

This project lets users do all of that in one Vietnamese conversation. The chatbot understands requests that mix several
intents ("find flights Hà Nội – Đà Nẵng on Saturday and tell me Vietjet's checked baggage allowance"), searches real
flight offers, filters and compares them, and answers policy and promotion questions from a knowledge base built from the
airlines' official websites, citing the source page of every statement.

Supported airlines: **Vietnam Airlines (VN)** and **Vietjet (VJ)**.

---

# 🌟 Key Features

## 🔍 Conversational flight search
* Natural-language search: route, dates, one-way / round trip, passengers (adults, children, infants), cabin class,
  airline, time of day and price limits.
* Real flight offers from the **Duffel API**, cached in Redis; prices converted to VND (total and per passenger).
* Missing information is asked for with **interactive forms** (location, dates, child ages) instead of extra chat turns.
* Quick filter chips and follow-up refinements ("only morning flights", "cheaper than 2 million").

## ⚖️ Flight comparison and analysis
* "Cheapest / earliest / fastest" questions answered from the current results.
* Side-by-side comparison table built by code (price, duration, stops, baggage, change / refund rules, seat pitch, power,
  Wi-Fi, CO₂ emissions), with pros and cons; the LLM only writes the short recommendation.

## 📚 Policy and promotion answers with sources (RAG)
* Knowledge base of ~6,100 chunks from ~750 VN / VJ pages (baggage, fares, check-in, special services, FAQs, legal
  regulations) plus current promotions.
* Every statement links to the airline page it comes from.
* Questions about several airlines are answered airline by airline, in parallel.

## 🧠 Multi-intent understanding
* One message can contain several tasks (search + policy + promotion); each is routed to its own graph node and the
  results are combined in a single answer.
* Out-of-scope messages (chit-chat, other travel services, general knowledge) are recognised and answered politely
  without triggering a flight search.

## 🛠️ Admin site
* Knowledge-base pipeline runs (crawl → extract → format → chunk → index) with live progress and per-URL tracing.
* Promotion synchronisation, manual text overrides and review queue.
* Retrieval playground, conversation and turn logs with per-step latency, user feedback turned into test cases, usage
  statistics.

---

# 🏗️ System Architecture

```mermaid
flowchart LR
    U[User<br/>Next.js chat UI] -->|REST / SSE| API[FastAPI backend]
    API --> G[LangGraph flight graph]
    G --> E[extract_intent<br/>Qwen 3.5 2B fine-tuned<br/>llama.cpp]
    E --> R{route_tasks}
    R --> S[search_flights] --> D[(Duffel API)]
    S --> RC[(Redis cache)]
    R --> F[filter_sort_flights]
    R --> A[analyze_flights]
    R --> P[policy_retrieval]
    R --> PR[promo_retrieval]
    P & PR --> Q[(Qdrant<br/>dense + BM25)]
    P & PR --> RR[Vietnamese reranker]
    S & F & A & P & PR --> FR[final_response<br/>templates or GPT]
    G --> PG[(PostgreSQL<br/>users, conversations,<br/>checkpoints, logs)]
    ADM[Admin site] --> API
    API --> W[Pipeline worker<br/>Playwright crawler,<br/>LLM formatter, indexer]
    W --> Q
```

**Runtime flow of one message**

1. **extract_intent** — a fine-tuned **Qwen 3.5 2B** model (GGUF Q4_K_M, served by llama.cpp on the local GPU) turns the
   message and conversation state into a list of tasks with entities. If the local model is unavailable, OpenAI is used
   as a fallback.
2. **route_tasks** — sends each task to its node: `search_flights`, `filter_sort_flights`, `analyze_flights`,
   `policy_retrieval` or `promo_retrieval`. Nodes produce data and UI actions (forms, promotion cards, flight panels).
3. **Retrieval** — hybrid search in **Qdrant** (dense `AITeamVN/Vietnamese_Embedding` + sparse BM25, fused with RRF),
   per-airline reranking with `AITeamVN/Vietnamese_Reranker`, deduplication, per-page limits and a token budget.
4. **final_response** — code chooses the mode: fixed templates for pure search / filter / form turns (no LLM call), or a
   prompt assembled from modules for policy, promotion, comparison and out-of-scope turns (OpenAI). Citations are turned
   into links to the source pages.

**Knowledge-base pipeline** (admin-triggered, runs in a background worker): crawl URL lists → fetch pages (Playwright for
JavaScript sites) → extract main content with airline-specific adapters → read text in images → format with an LLM into
structured sections (numbers checked against the source) → chunk → embed and index in Qdrant. Promotions have their own
synchronisation flow that adds new offers and retires expired ones.

---

# 🛠️ Technology Stack

| Category | Technologies |
| --- | --- |
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4, Recharts |
| Backend | FastAPI, Python 3.13, SQLAlchemy |
| AI orchestration | LangGraph (Postgres checkpointer), LangChain |
| Intent extraction | Qwen 3.5 2B fine-tuned with Unsloth, GGUF Q4_K_M, llama.cpp server |
| Answer generation | OpenAI GPT models (configurable) |
| Retrieval | Qdrant (hybrid dense + BM25, RRF), sentence-transformers, `AITeamVN/Vietnamese_Embedding`, `AITeamVN/Vietnamese_Reranker` |
| Data | PostgreSQL, Redis |
| Crawling | Playwright (Chromium), BeautifulSoup |
| Flight data | Duffel API |
| Deployment | Docker Compose, NVIDIA GPU |

---

# 📊 Evaluation highlights

| Component | Benchmark | Result |
| --- | --- | --- |
| Intent extraction (Qwen 3.5 2B, v5) | Golden test set, conversation state exact match | 0.807 |
| Intent extraction | 95 out-of-scope probes × 2 conversation states, wrong actions | 2 / 95 and 1 / 95 |
| Retrieval | Policy dev set, Recall@10 | 0.64 |
| Answer generation | 59 answer cases, coverage of required facts | 0.963 |

---

# 🚀 Installation & Setup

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

# 🗂️ Versions

| Branch | Version |
| --- | --- |
| [`develop_4.0`](https://github.com/gnqHuy/flight-chatbot/tree/develop_4.0) | **Final version (4.0)** — described in this README |
| [`develop_3.1-ReAct`](https://github.com/gnqHuy/flight-chatbot/tree/develop_3.1-ReAct) | ReAct Agent + MCP servers + PGVector |
| [`develop_3.1`](https://github.com/gnqHuy/flight-chatbot/tree/develop_3.1), [`develop_2.0`](https://github.com/gnqHuy/flight-chatbot/tree/develop_2.0) | Earlier iterations |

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

The thesis applies Large Language Models, a fine-tuned small language model for intent extraction, LangGraph task
orchestration and hybrid Retrieval-Augmented Generation to a real-world conversational flight search assistant.
