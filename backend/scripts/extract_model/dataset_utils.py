"""
scripts/extract_model/dataset_utils.py — tiện ích chung của bước 1 (10_audit_labels_with_llm) và bước 2 (golden_v2): cache jsonl theo id, retry,
run_config.json, chỉ mục gần trùng, chuyển dòng golden ↔ bản ghi chat để chạy 07_build_augmented_dataset.rule_violations.

Không gọi API, không ghi DB. Ghi file chỉ qua các hàm append_jsonl / write_json (đường dẫn do script gọi truyền vào).
"""
import importlib
import asyncio
import bisect
import hashlib
import json
import logging
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import app.ai_orchestrator.graph.nodes.extract_intent_node as extract_mod
from scripts import vietnamese_accents
build_base_dataset = importlib.import_module("scripts.extract_model.04_build_base_dataset")

logger = logging.getLogger(__name__)

RETRY_WAITS_S = (5.0, 20.0)          # lỗi mạng / 429 / 5xx: thử lại 2 lần, giãn dần
NEAR_DUP = 0.85                      # gần trùng (sau fold) — chốt 30/11/2026 cho golden_v2


# ── file ──────────────────────────────────────────────────────────────────────────────────────────────────────

def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def latest_by_id(rows: list[dict]) -> dict[str, dict]:
    """Cache nối thêm: cùng id nhiều dòng → dòng sau thắng."""
    return {row["id"]: row for row in rows}


def update_run_config(path: Path, stage: str, info: dict, inputs: dict[str, Path]) -> None:
    """run_config.json: mỗi giai đoạn 1 mục (model, phiên bản prompt, tham số, thời gian, sha256 đầu vào). Không có key."""
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    config[stage] = {**info, "time": datetime.now().isoformat(timespec="seconds"),
                     "inputs_sha256": {name: sha256_of(file) for name, file in inputs.items() if file.exists()}}
    write_json(path, config)


# ── console + chi phí ─────────────────────────────────────────────────────────────────────────────────────────

def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")


@dataclass
class Usage:
    """Token cộng dồn theo model; cost() = giá chuẩn (vào, ra) / 1M token, token cache tính như thường (cận trên)."""
    by_model: dict = field(default_factory=dict)

    def add(self, model: str, tokens_in: int, tokens_out: int, cached: int = 0, thinking: int = 0) -> None:
        part = self.by_model.setdefault(model, {"calls": 0, "in": 0, "cached": 0, "out": 0, "thinking": 0})
        part["calls"] += 1
        part["in"] += tokens_in
        part["cached"] += cached
        part["out"] += tokens_out
        part["thinking"] += thinking

    def cost(self, prices: dict[str, tuple[float, float]]) -> dict[str, float]:
        out = {model: round((part["in"] * prices[model][0] + part["out"] * prices[model][1]) / 1e6, 4)
               for model, part in self.by_model.items()}
        out["tổng"] = round(sum(out.values()), 4)
        return out


# ── retry ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def with_retry(call, label: str):
    """Gọi coroutine factory `call()`; lỗi tạm thời (mạng, quá giờ, 429, 5xx) → thử lại theo RETRY_WAITS_S. Lỗi khác ném tiếp."""
    for wait in (*RETRY_WAITS_S, None):
        try:
            return await call()
        except Exception as error:  # noqa: BLE001 — phân loại ngay dưới
            if wait is None or not is_transient(error):
                raise
            logger.warning("%s: %s → thử lại sau %.0f s", label, type(error).__name__, wait)
            await asyncio.sleep(wait + random.random())


def is_transient(error: Exception) -> bool:
    text = f"{type(error).__name__} {error}".lower()
    return any(word in text for word in ("timeout", "timed out", "connection", "429", "rate", "500", "502", "503", "504",
                                         "unavailable", "overloaded", "resource_exhausted"))


# ── gần trùng ─────────────────────────────────────────────────────────────────────────────────────────────────

class NearIndex:
    """Câu đã chuẩn hoá (build.normalize_text: chữ thường, bỏ dấu, bỏ dấu câu) kèm nhãn nguồn; tìm câu gần trùng nhất ≥ ngưỡng."""

    def __init__(self, items: list[tuple[str, str]]) -> None:
        self._keys = sorted((len(norm), norm, source) for source, text in items if (norm := build_base_dataset.normalize_text(text)))

    def nearest(self, text: str, ratio: float = NEAR_DUP, skip: str | None = None) -> tuple[float, str] | None:
        """(tỉ lệ, nguồn) của câu giống nhất đạt ngưỡng; skip = nguồn bỏ qua (chính câu đó khi so nội bộ)."""
        found = self.matches(text, ratio, skip)
        return found[0] if found else None

    def matches(self, text: str, ratio: float = NEAR_DUP, skip: str | None = None) -> list[tuple[float, str]]:
        """MỌI câu đạt ngưỡng, giống nhất trước (báo đủ trùng của 1 câu — nearest chỉ thấy câu đầu)."""
        norm = build_base_dataset.normalize_text(text)
        factor = 2 / ratio - 1
        start = bisect.bisect_left(self._keys, (int(len(norm) / (1 + factor)), "", ""))
        found = []
        for length, other, source in self._keys[start:]:
            if length > len(norm) * (1 + factor) + 1:
                break
            if source == skip:
                continue
            matcher = SequenceMatcher(None, norm, other, autojunk=False)
            if matcher.real_quick_ratio() < ratio or matcher.quick_ratio() < ratio:
                continue
            score = matcher.ratio()
            if score >= ratio:
                found.append((round(score, 3), source))
        return sorted(found, key=lambda hit: -hit[0])


def chat_message(record: dict) -> str:
    """user_message của 1 bản ghi chat (khối <user_message> cuối)."""
    return record["messages"][1]["content"].rpartition("<user_message>")[2].removesuffix("</user_message>")


# ── dòng golden ↔ bản ghi chat (cho 07_build_augmented_dataset.rule_violations) ─────────────────────────────────────────────────

def golden_as_record(row: dict, tasks: list[dict] | None = None) -> dict:
    """Dòng định dạng golden → bản ghi chat như 6_final: user = build_user_text (cùng hàm node), assistant = nhãn.
    query_context dùng bản CÓ DẤU khi có (query_context_accented) — rule_violations đọc cụm có dấu ("bỏ hết bộ lọc"…)."""
    tasks = [dict(task) for task in (tasks if tasks is not None else row["expected_output"]["tasks"])]
    for task, accented in zip(tasks, row.get("query_context_accented") or []):
        task["query_context"] = accented
    turns = [f"User: {turn['user']}{extract_mod.BOT_PREFIX}{turn['bot']}" for turn in row.get("chat_history") or []]
    state = {"search_filters": row.get("current_filters") or {}, "chat_history": {"messages": turns},
             "user_message": row["user_message"]}
    moment = datetime.fromisoformat(row["current_time"])
    user = extract_mod.build_user_text(state, extract_mod.format_current_time(moment))
    return {"id": row["id"], "messages": [{"role": "system", "content": ""}, {"role": "user", "content": user},
                                          {"role": "assistant", "content": build_base_dataset.assistant_content({"tasks": tasks})}]}


def slice_accented(message: str, accented_message: str, context: str) -> str | None:
    """Phần có dấu của query_context: vị trí context trong message (so sau bỏ dấu + chữ thường; strip_marks giữ độ dài
    từng ký tự NFC) → cắt đúng vị trí đó trong bản có dấu. 2 câu lệch chữ / độ dài → None."""
    message, accented_message, context = (vietnamese_accents.nfc(text) for text in (message, accented_message, context))
    plain = vietnamese_accents.strip_marks(message).lower()
    if plain != vietnamese_accents.strip_marks(accented_message).lower():
        return None
    start = plain.find(vietnamese_accents.strip_marks(context).lower())
    if start < 0:
        return None
    return accented_message[start:start + len(context)]
