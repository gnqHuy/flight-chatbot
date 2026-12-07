"""
scripts/evaluation/export_chat_turns.py — xuất các lượt chat thật của 1 tài khoản ra JSONL để xem lại / làm dữ liệu chấm.
CHỈ ĐỌC: mọi câu lệnh là SELECT, chạy trong transaction READ ONLY (Postgres từ chối mọi lệnh ghi). Chạy trong backend:

    python -m scripts.evaluation.export_chat_turns --email a@b.com --since 2026-11-18
    python -m scripts.evaluation.export_chat_turns --email a@b.com --since 2026-11-18 --out out/turns_test.jsonl
    python -m scripts.evaluation.export_chat_turns --conversation <conversation_id>     # 1 hội thoại, mọi lượt

Đọc: users, conversations (của user), chat_turn_logs (1 dòng / lượt, turn_logger ghi), messages (ui_actions của câu
trả lời bot, nối qua chat_turn_logs.message_id). --since = 00:00 giờ Việt Nam của ngày đó, so với giờ tạo lượt.
--conversation <id>: chỉ hội thoại đó, mọi lượt — bỏ qua --email / --since (không cần truyền).
Ghi: --out (mặc định data/eval/out/turns_<ngày xuất>.jsonl; đường dẫn tương đối tính từ data/eval/).

Mỗi dòng 1 lượt, theo thời gian. extract_output (task JSON đầy đủ model trả) đọc từ span extract_intent trong
chat_turn_logs.node_spans — lượt ghi trước 21/11/2026 chưa có → null. Trường DB chưa lưu → null (xem NOT_STORED):
  flights_found       số chuyến — vé nằm trong Redis theo search_id (có hạn), DB không lưu số lượng
"""
import argparse
import json
import uuid
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import text

from app.core.constants import VN_TZ, ContextTag
from app.database.database import engine
from scripts.evaluation import paths as eval_paths

OUT_DIR = eval_paths.OUT_DIR
BOT_RESPONSE_MAX_CHARS = 500
EXTRACT_NODE = "extract_intent"
FLIGHT_LIST_ACTION = "flight_list"
# trường xuất ra nhưng DB chưa lưu → luôn null; lý do ở docstring đầu file
NOT_STORED = ("flights_found",)

USER_SQL = text("SELECT id FROM users WHERE lower(email) = lower(:email)")
CONVERSATION_SQL = text("SELECT id FROM conversations WHERE id = :conversation_id")
TURNS_SELECT = """
    SELECT t.id, t.conversation_id, t.created_at, t.user_message, t.response_text, t.intents,
           t.filters_before, t.filters_after, t.node_spans, t.final_context, t.outcome, t.error,
           m.ui_actions, m.action
    FROM chat_turn_logs t
    JOIN conversations c ON c.id = t.conversation_id
    LEFT JOIN messages m ON m.id = t.message_id
"""
TURNS_SQL = text(TURNS_SELECT + """
    WHERE c.user_id = :user_id AND t.created_at >= :since
    ORDER BY t.created_at, t.id
""")
TURNS_OF_CONVERSATION_SQL = text(TURNS_SELECT + """
    WHERE t.conversation_id = :conversation_id
    ORDER BY t.created_at, t.id
""")
# câu trả lời bot không có dòng chat_turn_logs (lượt trước khi có turn_logger, hoặc ghi log lỗi) → không xuất được
UNLOGGED_SELECT = """
    SELECT count(*)
    FROM messages m
    JOIN conversations c ON c.id = m.conversation_id
    WHERE lower(m.role::text) = 'assistant'
      AND NOT EXISTS (SELECT 1 FROM chat_turn_logs t WHERE t.message_id = m.id)
"""
UNLOGGED_SQL = text(UNLOGGED_SELECT + " AND c.user_id = :user_id AND m.created_at >= :since")
UNLOGGED_OF_CONVERSATION_SQL = text(UNLOGGED_SELECT + " AND m.conversation_id = :conversation_id")


def main() -> None:
    args = _parse_args()
    if args.conversation:
        turns, unlogged = fetch_conversation_turns(args.conversation)
    else:
        since = datetime.combine(args.since, datetime.min.time(), tzinfo=VN_TZ)
        turns, unlogged = fetch_turns(args.email, since)
    rows = [to_row(turn) for turn in turns]
    out_path = write_jsonl(args.out, rows)
    print(summary_text(rows, unlogged, out_path))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Xuất lượt chat của 1 tài khoản / 1 hội thoại ra JSONL (chỉ đọc DB)")
    parser.add_argument("--email", help="email tài khoản (bắt buộc nếu không có --conversation)")
    parser.add_argument("--since", type=date.fromisoformat,
                        help="YYYY-MM-DD giờ Việt Nam (bắt buộc nếu không có --conversation)")
    parser.add_argument("--conversation", type=uuid.UUID,
                        help="id hội thoại: chỉ xuất hội thoại này, bỏ qua --email / --since")
    parser.add_argument("--out", type=Path, help="file ra (mặc định data/eval/out/turns_<ngày xuất>.jsonl; tương đối tính từ data/eval/)")
    args = parser.parse_args()
    if not args.conversation and not (args.email and args.since):
        parser.error("cần --conversation <id>, hoặc cả --email và --since")
    if args.out is None:
        args.out = OUT_DIR / f"turns_{date.today():%Y-%m-%d}.jsonl"
    elif not args.out.is_absolute():
        args.out = eval_paths.EVAL_DATA / args.out
    return args


# ── đọc DB ────────────────────────────────────────────────────────────────────────────────────────────────────

def fetch_turns(email: str, since: datetime) -> tuple[list, int]:
    """(các lượt, số câu trả lời bot không có log lượt). Transaction READ ONLY: lỡ có lệnh ghi → Postgres báo lỗi."""
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))      # lệnh đầu của transaction (autobegin)
        user_id = connection.execute(USER_SQL, {"email": email}).scalar()
        if user_id is None:
            raise SystemExit(f"Không có tài khoản email {email}")
        params = {"user_id": user_id, "since": since}
        turns = connection.execute(TURNS_SQL, params).mappings().all()
        unlogged = connection.execute(UNLOGGED_SQL, params).scalar() or 0
        connection.rollback()
    return turns, unlogged


def fetch_conversation_turns(conversation_id: uuid.UUID) -> tuple[list, int]:
    """Mọi lượt của 1 hội thoại (như fetch_turns, cùng transaction READ ONLY)."""
    params = {"conversation_id": conversation_id}
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        if connection.execute(CONVERSATION_SQL, params).scalar() is None:
            raise SystemExit(f"Không có hội thoại {conversation_id}")
        turns = connection.execute(TURNS_OF_CONVERSATION_SQL, params).mappings().all()
        unlogged = connection.execute(UNLOGGED_OF_CONVERSATION_SQL, params).scalar() or 0
        connection.rollback()
    return turns, unlogged


# ── dựng dòng xuất ────────────────────────────────────────────────────────────────────────────────────────────

def to_row(turn) -> dict:
    span = _extract_span(turn["node_spans"])
    ui_actions = _ui_actions(turn)
    return {
        "conversation_id": str(turn["conversation_id"]),
        "turn_id": str(turn["id"]),
        "created_at": turn["created_at"].astimezone(VN_TZ).isoformat(timespec="seconds"),
        "user_message": turn["user_message"],
        "extract_output": span.get("extract_output"),              # null: lượt cũ / lượt không qua extract
        "intents": turn["intents"] or [],                          # tên intent — phần duy nhất của output được lưu
        "extract_provider_used": span.get("extract_provider_used"),
        "extract_latency_ms": span.get("latency_ms"),
        "extract_node_ms": _span_ms(span),
        "extract_prompt_version": span.get("prompt_version"),
        "filters_before": turn["filters_before"],
        "filters_after": turn["filters_after"],
        "flights_found": None,                                     # NOT_STORED
        "flight_search": _flight_search(turn, ui_actions),
        "bot_response": (turn["response_text"] or "")[:BOT_RESPONSE_MAX_CHARS],
        "ui_actions": [action.get("type") for action in ui_actions] or None,
        "outcome": turn["outcome"],
        "error": turn["error"],
    }


def _extract_span(node_spans: list | None) -> dict:
    """Span của node extract_intent (lượt resume / form không qua extract → {})."""
    for span in node_spans or []:
        if span.get("node") == EXTRACT_NODE:
            return span
    return {}


def _span_ms(span: dict) -> int | None:
    """Thời gian cả node extract_intent (có ở mọi lượt, kể cả lượt cũ chưa ghi latency_ms)."""
    if "start_ms" not in span or "end_ms" not in span:
        return None
    return span["end_ms"] - span["start_ms"]


def _ui_actions(turn) -> list[dict]:
    """messages.ui_actions (mọi action của lượt); bản cũ chỉ có cột action (1 phần tử)."""
    if turn["ui_actions"]:
        return list(turn["ui_actions"])
    return [turn["action"]] if turn["action"] else []


def _flight_search(turn, ui_actions: list[dict]) -> str | None:
    """found = có danh sách vé (flight_list); not_found = node tìm vé báo không có chuyến; null = lượt không tìm vé."""
    if any(action.get("type") == FLIGHT_LIST_ACTION for action in ui_actions):
        return "found"
    if ContextTag.SYS_NOT_FOUND in (turn["final_context"] or ""):
        return "not_found"
    return None


# ── ghi + tóm tắt ─────────────────────────────────────────────────────────────────────────────────────────────

def write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    return path


def summary_text(rows: list[dict], unlogged: int, out_path: Path) -> str:
    conversations = {row["conversation_id"] for row in rows}
    providers = Counter(row["extract_provider_used"] or "chưa ghi" for row in rows if row["extract_node_ms"] is not None)
    lines = [f"Xuất {len(rows)} lượt / {len(conversations)} hội thoại → {out_path}",
             f"extract_provider_used: {dict(providers)}  (\"chưa ghi\" = lượt trước khi có trường này)",
             f"Trường chưa lưu trong DB (luôn null): {', '.join(NOT_STORED)}"]
    if unlogged:
        lines.append(f"Cảnh báo: {unlogged} câu trả lời bot không có dòng chat_turn_logs → không xuất được")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
