"""
scripts/maintenance/seed_fake_turn_logs.py — sinh dữ liệu GIẢ để làm/thử giao diện admin khi chưa có người dùng thật.

    python -m scripts.maintenance.seed_fake_turn_logs              # ~2.000 lượt trải đều 30 ngày
    python -m scripts.maintenance.seed_fake_turn_logs --turns 500 --days 14
    python -m scripts.maintenance.seed_fake_turn_logs --clear      # xoá toàn bộ dữ liệu giả

Toàn bộ dữ liệu giả gắn với các tài khoản email đuôi @seed.local và hội thoại tiêu đề bắt đầu "[SEED]",
nên xoá được bằng một lệnh. KHÔNG BAO GIỜ dùng số liệu này cho báo cáo.
"""
import argparse
import random
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlmodel import Session

from app.database.database import engine
from app.database.models import ChatTurnLog, Conversation, Message, MessageFeedback, User

SEED_DOMAIN = "@seed.local"
QUESTIONS = {
    "policy_question": ["Hành lý xách tay {a} được bao nhiêu kg?", "Đổi vé {a} mất phí bao nhiêu?",
                        "Trẻ em 2 tuổi bay {a} cần giấy tờ gì?", "Hoàn vé {a} có được không?"],
    "search_flight": ["Tìm vé Hà Nội đi Đà Nẵng ngày mai", "Vé SGN-HAN cuối tuần này", "Bay Huế thứ 6 tuần sau"],
    "promo_search": ["{a} có khuyến mãi gì tháng này?", "Mã giảm giá {a} còn không?"],
    "filter_sort_flights": ["Lọc chuyến bay thẳng thôi", "Sắp xếp theo giá rẻ nhất"],
    "analyze_flights": ["So sánh 2 chuyến đầu giúp tôi", "Chuyến nào tiện hơn?"],
    "out_of_scope": ["Thời tiết Đà Nẵng thế nào?", "Kể chuyện cười đi"],
}
INTENT_WEIGHTS = {"policy_question": 34, "search_flight": 30, "promo_search": 12, "filter_sort_flights": 10,
                  "analyze_flights": 8, "out_of_scope": 6}
AIRLINES = ["VN", "VJ"]          # đã gỡ Bamboo (QH) khỏi chatbot
NODES = {"policy_question": "policy_retrieval", "search_flight": "search_flights", "promo_search": "promo_retrieval",
         "filter_sort_flights": "filter_sort_flights", "analyze_flights": "analyze_flights"}
ERRORS = ["TimeoutError: OpenAI request timed out", "ConnectError: Qdrant unreachable", "HTTPStatusError: Duffel 503"]


def _hour() -> int:
    # đông vào giờ hành chính và buổi tối
    return random.choices(range(24), weights=[1, 1, 1, 1, 1, 2, 3, 5, 8, 10, 10, 9, 7, 8, 9, 9, 8, 7, 8, 10, 11, 9, 5, 2])[0]


def seed(turns: int, days: int) -> None:
    rnd = random.Random(42)
    random.seed(42)
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        users = []
        for i in range(25):
            u = User(email=f"khach{i:02d}{SEED_DOMAIN}", full_name=f"Khách {i:02d}", hashed_password="seed", role="user")
            db.add(u)
            users.append(u)
        db.commit()
        made = 0
        while made < turns:
            user = rnd.choice(users)
            day = now - timedelta(days=rnd.randint(0, days - 1))
            start = day.replace(hour=_hour(), minute=rnd.randint(0, 59), second=0) - timedelta(hours=7)
            convo = Conversation(id=uuid.uuid4(), title=f"[SEED] Hội thoại {made}", user_id=user.id,
                                 created_at=start, updated_at=start)
            db.add(convo)
            for k in range(rnd.randint(1, 6)):
                if made >= turns:
                    break
                t = start + timedelta(minutes=2 * k)
                intent = rnd.choices(list(INTENT_WEIGHTS), weights=list(INTENT_WEIGHTS.values()))[0]
                airline = rnd.choices(AIRLINES, weights=[40, 40, 20])[0]
                q = rnd.choice(QUESTIONS[intent]).format(a={"VN": "Vietnam Airlines", "VJ": "Vietjet", "QH": "Bamboo"}[airline])
                outcome = rnd.choices(["ok", "not_found", "error"], weights=[86, 10, 4])[0]
                extract = rnd.randint(700, 1600)
                middle = 0 if intent == "out_of_scope" else (rnd.randint(1500, 5000) if intent == "search_flight" else rnd.randint(300, 1400))
                final = rnd.randint(1200, 4200)
                spans = [{"node": "extract_intent", "start_ms": 0, "end_ms": extract}]
                if middle:
                    spans.append({"node": NODES[intent], "start_ms": extract, "end_ms": extract + middle})
                spans.append({"node": "final_response", "start_ms": extract + middle, "end_ms": extract + middle + final})
                retrieved = [{"node": "policy_retrieval", "chunk_id": str(uuid.uuid4()), "airline": airline,
                              "section": "Hành lý > Xách tay", "url": "https://example.com/policy",
                              "dense": round(rnd.uniform(0.4, 0.8), 3), "rerank": round(rnd.uniform(0.1, 0.95), 3),
                              "used": i < 3} for i in range(6)] if intent == "policy_question" and outcome == "ok" else []
                tin, tout = rnd.randint(1500, 5000), rnd.randint(120, 600)
                um = Message(id=uuid.uuid4(), conversation_id=convo.id, role="user", content=q, created_at=t)
                bm = Message(id=uuid.uuid4(), conversation_id=convo.id, role="assistant",
                             content="(câu trả lời giả để thử giao diện)", created_at=t + timedelta(seconds=5))
                db.add_all([um, bm])
                db.add(ChatTurnLog(message_id=bm.id, conversation_id=convo.id, user_id=user.id, created_at=t,
                                   user_message=q, response_text=bm.content,
                                   intents=[intent], airlines=[] if intent in ("out_of_scope", "search_flight") else [airline],
                                   node_spans=spans, retrieved=retrieved, tokens_in=tin, tokens_out=tout,
                                   cost_usd=round(tin / 1e6 * 0.15 + tout / 1e6 * 0.6, 6),
                                   latency_ms=extract + middle + final, outcome=outcome,
                                   error=rnd.choice(ERRORS) if outcome == "error" else None))
                if rnd.random() < 0.25:
                    db.add(MessageFeedback(message_id=bm.id, user_id=user.id, created_at=t,
                                           rating=-1 if (outcome != "ok" or rnd.random() < 0.15) else 1))
                made += 1
            db.commit()
    print(f"Đã tạo {turns} lượt giả trong {days} ngày (xoá bằng --clear)")


def clear() -> None:
    stmts = [
        "DELETE FROM message_feedback WHERE user_id IN (SELECT id FROM users WHERE email LIKE :d)",
        "DELETE FROM chat_turn_logs WHERE user_id IN (SELECT id FROM users WHERE email LIKE :d)",
        "DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE title LIKE '[SEED]%')",
        "DELETE FROM conversations WHERE title LIKE '[SEED]%'",
        "DELETE FROM users WHERE email LIKE :d",
    ]
    with engine.begin() as conn:
        for sql in stmts:   # từng câu một (psycopg 3 không cho nhiều câu trong một lệnh có tham số)
            conn.execute(text(sql), {"d": f"%{SEED_DOMAIN}"} if ":d" in sql else {})
    print("Đã xoá toàn bộ dữ liệu giả")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns", type=int, default=2000)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args()
    clear() if a.clear else seed(a.turns, a.days)
