"""
scripts/evaluation/simulate_user_sessions.py — mô phỏng 6 người dùng chat THẬT qua API (backend đang chạy) để có số liệu
cho trang admin, rồi GHI LÙI thời gian các hội thoại về khoảng ngày chỉ định (mặc định 01–07/12/2026, ~100 lượt / ngày).
Khoảng khác: --start / --days / --turns-first / --turns-last (số lượt / ngày tăng tuyến tính từ first tới last, như
sản phẩm mới ra mắt). Đợt 2 (09/12/2026): --start 2026-10-11 --days 51 --turns-first 15 --turns-last 45 — để mốc 30 ngày
của trang admin có "kỳ trước" mà so. plan_id theo ngày → không trùng hội thoại các đợt khác trong manifest.

    python -m scripts.evaluation.simulate_user_sessions plan                      # in kế hoạch, KHÔNG gọi API / DB
    python -m scripts.evaluation.simulate_user_sessions run --limit 1             # chạy thử 1 hội thoại
    python -m scripts.evaluation.simulate_user_sessions run [--budget-usd 2]      # chạy hết (bỏ qua hội thoại đã xong)
    python -m scripts.evaluation.simulate_user_sessions report                    # tổng hợp các lượt đã chạy
    python -m scripts.evaluation.simulate_user_sessions plan --start 2026-10-11 --days 51 --turns-first 15 --turns-last 45

GỌI THẬT: backend (http://localhost:8000) → model extract local, OpenAI (FINAL_MODEL), Duffel (token test). GHI DB thật:
users / conversations / messages / chat_turn_logs / message_feedback qua API; sau mỗi hội thoại script UPDATE created_at
của đúng các dòng thuộc hội thoại đó (giữ latency_ms thật, chỉ dời thời điểm). Danh sách hội thoại đã tạo:
data/eval/out/sim_users/manifest.jsonl → dùng để xoá / dời lại chính xác, không lẫn dữ liệu thật.
Tài khoản + mật khẩu: <thư mục khoá luận>/env_backup/sim_users.credentials.json (ngoài repo). Tài khoản có "joined"
(YYYY-MM-DD, ngày đăng ký đã ghi trong users.created_at — 10 tài khoản thêm 09/12/2026) chỉ chat từ ngày đó trở đi và
KHÔNG bị backdate_accounts dời ngày đăng ký.
Dừng khi: tổng chi phí các lượt mô phỏng ≥ --budget-usd, có lượt extract KHÔNG chạy bằng llamacpp (số liệu lệch),
hoặc 3 lỗi HTTP liên tiếp.
"""
import argparse
import json
import random
import statistics
import sys
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2
import requests
from dotenv import dotenv_values

from scripts import vietnamese_accents
from scripts.evaluation.user_simulation import question_bank as bank
from scripts.paths import BACKEND, DATA

API = "http://localhost:8000/api/v1"
LLAMA_HEALTH_URL = "http://127.0.0.1:8080/health"
CREDENTIALS = BACKEND.parent.parent / "env_backup" / "sim_users.credentials.json"
OUT_DIR = DATA / "eval" / "out" / "sim_users"
MANIFEST = OUT_DIR / "manifest.jsonl"         # 1 dòng / hội thoại đã chạy xong
TURNS_LOG = OUT_DIR / "turns.jsonl"           # 1 dòng / lượt
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

START_DAY = date(2026, 12, 1)                 # mặc định = đợt 1 (giữ nguyên để kế hoạch đợt 1 không đổi)
DAYS = 7
TURNS_PER_DAY = 100
TURNS_PER_DAY_SPREAD_RATIO = 0.15             # ±15 % lượt / ngày cho tự nhiên (đợt 1: ±15 lượt quanh 100)
ACCOUNT_CREATED_BEFORE_DAYS = (2, 7)          # tài khoản mô phỏng "đăng ký" vài ngày trước ngày đầu kế hoạch
WEEKEND_FACTOR = 0.8                          # cuối tuần ít người hỏi hơn
SEED = 20261201
# giờ trong ngày (giờ VN) → trọng số: cao điểm sáng 9–11h, tối 19–22h
HOUR_WEIGHTS = {7: 2, 8: 4, 9: 7, 10: 8, 11: 7, 12: 4, 13: 3, 14: 5, 15: 5, 16: 5, 17: 4, 18: 4, 19: 7, 20: 9,
                21: 8, 22: 6, 23: 3}
THINK_SECONDS = (20, 180)                     # khách đọc + gõ giữa 2 lượt trong 1 hội thoại
# số lượt / hội thoại → trọng số (trung bình ~3,5)
LENGTH_WEIGHTS = {1: 20, 2: 20, 3: 20, 4: 12, 5: 10, 6: 8, 7: 4, 8: 3, 9: 2, 10: 1}
MULTI_INTENT_SHARE = (0.10, 0.03)             # tỉ lệ tin nhắn gõ tay có 2 ý / 3 ý
DATE_AHEAD_DAYS = (3, 50)                     # ngày bay tính từ hôm nay THẬT (Duffel / form từ chối ngày đã qua)
REQUEST_TIMEOUT_S = 180
SLOW_TURN_MS = 15000                          # chậm hơn → khách dễ 👎 hơn
MAX_HTTP_ERRORS = 3
MAX_FALLBACK_STREAK = 2                       # extract lùi về OpenAI 2 lượt liên tiếp → dừng
TRACE_WAIT_TRIES = 20                        # chờ log lượt tối đa 20 × 0,5 s
TRACE_WAIT_SECONDS = 0.5
FORM_TYPES = {"require_location", "require_date", "require_age_confirmation"}


@dataclass(frozen=True)
class PlanRange:
    """Khoảng ngày mô phỏng + số lượt / ngày (tăng tuyến tính từ turns_first tới turns_last)."""
    start: date = START_DAY
    days: int = DAYS
    turns_first: int = TURNS_PER_DAY
    turns_last: int = TURNS_PER_DAY

    def base_turns(self, day_index: int) -> int:
        """Số lượt dự kiến (chưa cộng dao động) của ngày thứ day_index."""
        if self.days <= 1:
            return self.turns_first
        step = (self.turns_last - self.turns_first) / (self.days - 1)
        return round(self.turns_first + step * day_index)


@dataclass(frozen=True)
class Persona:
    """Cách một người dùng mô phỏng hỏi: kiểu gõ, loại hội thoại hay mở, hãng hay hỏi."""
    name: str
    no_accent: float                          # xác suất gõ không dấu cả câu
    abbreviate: float                         # xác suất viết tắt (ko, dc, bn…)
    typo: float                               # xác suất gõ sai 1 từ
    flows: dict[str, int]                     # loại hội thoại → trọng số
    domains: dict[str, int]                   # miền câu hỏi nghiệp vụ → trọng số
    daily_conversations: tuple[int, int]      # số hội thoại / ngày khi hoạt động
    active_rate: float                        # xác suất hoạt động trong 1 ngày


PERSONAS = {
    "student_budget": Persona("student_budget", 0.6, 0.5, 0.15,
                              {"search": 6, "promo": 3, "policy": 2, "multi": 2, "chat": 1, "edge": 1},
                              {"policy": 3, "ancillary": 2, "promotion": 4, "support": 1}, (3, 7), 0.9),
    "business": Persona("business", 0.1, 0.2, 0.05, {"search": 7, "policy": 2, "multi": 2, "edge": 1},
                        {"policy": 3, "ancillary": 3, "support": 2, "loyalty": 2}, (2, 5), 0.85),
    "policy_careful": Persona("policy_careful", 0.0, 0.0, 0.02, {"policy": 8, "multi": 2, "search": 2, "chat": 1},
                              {"policy": 5, "support": 3, "legal": 2, "ancillary": 2}, (2, 5), 0.8),
    "family": Persona("family", 0.1, 0.1, 0.05, {"search": 5, "policy": 4, "multi": 2, "chat": 1, "edge": 1},
                      {"support": 4, "policy": 3, "ancillary": 2}, (2, 4), 0.75),
    "promo_loyalty": Persona("promo_loyalty", 0.2, 0.2, 0.05, {"promo": 6, "policy": 2, "search": 2, "multi": 1},
                             {"promotion": 5, "loyalty": 4, "ancillary": 1}, (2, 5), 0.8),
    "chaotic": Persona("chaotic", 0.4, 0.4, 0.3, {"search": 3, "chat": 3, "edge": 3, "policy": 2, "multi": 1},
                       {"policy": 2, "support": 2, "ancillary": 1, "promotion": 1}, (4, 7), 0.9),
}
QUESTION_ENDINGS = ["", "", " ạ", " vậy", " bạn"]
ABBREVIATIONS = {"không": "ko", "được": "dc", "bao nhiêu": "bn", "vé máy bay": "vé mb", "như thế nào": "ntn",
                 "mình": "mk", "với": "vs", "Hà Nội": "HN", "Sài Gòn": "SG"}


@dataclass
class PlannedConversation:
    """Một hội thoại trong kế hoạch: ai chat, ngày giờ (sẽ ghi lùi), loại hội thoại, số lượt dự kiến."""
    plan_id: str
    email: str
    persona: str
    flow: str
    target_turns: int
    start_vn: str                             # ISO, giờ Việt Nam


@dataclass
class TurnRecord:
    """Một lượt đã chạy: câu gửi, intent dự kiến / thực tế, độ trễ, chi phí, đánh giá."""
    plan_id: str
    conversation_id: str
    email: str
    persona: str
    turn_index: int
    kind: str                                 # message | form | compare
    text: str
    expected_intents: list[str]
    actual_intents: list[str] = field(default_factory=list)
    outcome: str = ""
    latency_ms: int = 0
    cost_usd: float = 0.0
    provider: str = ""
    ui_actions: list[str] = field(default_factory=list)
    rating: int = 0
    http_status: int = 0


def main() -> int:
    """Điểm vào CLI: plan / run / report."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Mô phỏng người dùng chat thật + ghi lùi thời gian cho trang admin")
    parser.add_argument("command", choices=["plan", "run", "report"])
    parser.add_argument("--limit", type=int, help="chỉ chạy N hội thoại chưa xong (chạy thử)")
    parser.add_argument("--budget-usd", type=float, default=2.0,
                        help="dừng khi tổng chi phí lượt mô phỏng (MỌI đợt trong manifest) đạt mức này")
    parser.add_argument("--start", type=date.fromisoformat, default=START_DAY, help="ngày đầu (YYYY-MM-DD)")
    parser.add_argument("--days", type=int, default=DAYS)
    parser.add_argument("--turns-first", type=int, default=TURNS_PER_DAY, help="lượt / ngày ở ngày đầu")
    parser.add_argument("--turns-last", type=int, default=TURNS_PER_DAY, help="lượt / ngày ở ngày cuối")
    args = parser.parse_args()
    credentials = json.loads(CREDENTIALS.read_text(encoding="utf-8"))
    plan_range = PlanRange(args.start, args.days, args.turns_first, args.turns_last)
    plan = build_plan(credentials["accounts"], plan_range)
    if args.command == "plan":
        print_plan(plan)
        return 0
    if args.command == "report":
        print_report()
        return 0
    return run(plan, credentials, args.limit, args.budget_usd, plan_range.start)


# ── Kế hoạch ───────────────────────────────────────────────────────────────────────────────────────────────────

def build_plan(accounts: list[dict], plan_range: PlanRange) -> list[PlannedConversation]:
    """Kế hoạch cố định theo SEED: mỗi ngày ~plan_range.base_turns lượt, chia cho các tài khoản hoạt động hôm đó."""
    rng = random.Random(SEED)
    plan: list[PlannedConversation] = []
    for day_index in range(plan_range.days):
        day = plan_range.start + timedelta(days=day_index)
        base = plan_range.base_turns(day_index)
        spread = round(base * TURNS_PER_DAY_SPREAD_RATIO)
        target = base + rng.randint(-spread, spread)
        if day.weekday() >= 5:
            target = int(target * WEEKEND_FACTOR)
        plan += plan_day(rng, day, target, accounts)
    return plan


def plan_day(rng: random.Random, day: date, target_turns: int, accounts: list[dict]) -> list[PlannedConversation]:
    """Các hội thoại của 1 ngày: chọn tài khoản hoạt động (đã đăng ký tới ngày đó), rải giờ theo HOUR_WEIGHTS."""
    registered = [account for account in accounts if joined_by(account, day)]
    active = [account for account in registered if rng.random() < PERSONAS[account["persona"]].active_rate]
    if len(active) < 3:
        active = rng.sample(registered, min(3, len(registered)))
    day_plan, total = [], 0
    while total < target_turns:
        account = rng.choices(active, weights=[sum(PERSONAS[a["persona"]].daily_conversations) for a in active])[0]
        persona = PERSONAS[account["persona"]]
        length = rng.choices(list(LENGTH_WEIGHTS), weights=list(LENGTH_WEIGHTS.values()))[0]
        length = min(length, target_turns - total) or 1
        flow = rng.choices(list(persona.flows), weights=list(persona.flows.values()))[0]
        hour = rng.choices(list(HOUR_WEIGHTS), weights=list(HOUR_WEIGHTS.values()))[0]
        start = datetime(day.year, day.month, day.day, hour, rng.randint(0, 59), rng.randint(0, 59), tzinfo=VN_TZ)
        day_plan.append(PlannedConversation("", account["email"], persona.name, flow, length, start.isoformat()))
        total += length
    day_plan.sort(key=lambda conversation: conversation.start_vn)
    for index, conversation in enumerate(day_plan):
        conversation.plan_id = f"{day.isoformat()}#{index:03d}"
    return day_plan


def joined_by(account: dict, day: date) -> bool:
    """Tài khoản đã đăng ký tới ngày `day` chưa (không có "joined" = có từ đầu)."""
    joined = account.get("joined")
    return joined is None or date.fromisoformat(joined) <= day


def print_plan(plan: list[PlannedConversation]) -> None:
    """In tóm tắt kế hoạch theo ngày / persona / loại hội thoại."""
    by_day = Counter()
    for conversation in plan:
        by_day[conversation.plan_id[:10]] += conversation.target_turns
    print(f"{len(plan)} hội thoại, {sum(c.target_turns for c in plan)} lượt dự kiến")
    for day, turns in sorted(by_day.items()):
        convs = [c for c in plan if c.plan_id.startswith(day)]
        print(f"  {day}: {turns:3d} lượt / {len(convs):2d} hội thoại / {len({c.email for c in convs})} tài khoản")
    print("theo persona:", dict(Counter(c.persona for c in plan)))
    print("theo loại hội thoại:", dict(Counter(c.flow for c in plan)))


# ── Chạy ───────────────────────────────────────────────────────────────────────────────────────────────────────

def run(plan: list[PlannedConversation], credentials: dict, limit: int | None, budget_usd: float,
        start_day: date) -> int:
    """Chạy các hội thoại chưa xong theo thứ tự thời gian; mỗi hội thoại xong thì ghi lùi thời gian của nó."""
    preflight()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    done = finished_plan_ids()
    todo = [conversation for conversation in plan if conversation.plan_id not in done][:limit]
    print(f"còn {len(todo)} hội thoại (đã xong {len(done)})")
    conn = psycopg2.connect(dotenv_values(BACKEND / ".env")["DATABASE_URL"])
    try:
        original_accounts = [account["email"] for account in credentials["accounts"] if "joined" not in account]
        backdate_accounts(conn, original_accounts, start_day)
        tokens = {account["email"]: login(account["email"], credentials["password"])
                  for account in credentials["accounts"]}
        spent = spent_usd(conn)
        for number, planned in enumerate(todo, 1):
            if spent >= budget_usd:
                print(f"DỪNG: đã tiêu ${spent:.3f} ≥ ngân sách ${budget_usd}")
                return 2
            session = ConversationRunner(planned, tokens[planned.email], conn)
            records = session.run()
            backdate_conversation(conn, session.conversation_id, planned, records)
            append_jsonl(MANIFEST, {"plan_id": planned.plan_id, "conversation_id": session.conversation_id,
                                    "email": planned.email, "start_vn": planned.start_vn, "turns": len(records)})
            spent = spent_usd(conn)
            print(f"[{number}/{len(todo)}] {planned.plan_id} {planned.persona:15s} {planned.flow:7s} "
                  f"{len(records)} lượt | tổng ${spent:.3f}")
            if session.stop_reason:
                print("DỪNG:", session.stop_reason)
                return 3
    finally:
        conn.close()
    return 0


def preflight() -> None:
    """Backend trả lời và llama-server sẵn sàng — không thì extract lùi về OpenAI, số liệu lệch."""
    health = requests.get(LLAMA_HEALTH_URL, timeout=10)
    if health.status_code != 200:
        raise SystemExit(f"llama-server chưa sẵn sàng ({health.status_code}) — dừng")
    requests.get(f"{API.rsplit('/api', 1)[0]}/docs", timeout=10).raise_for_status()


def login(email: str, password: str) -> str:
    """JWT của tài khoản mô phỏng."""
    response = requests.post(f"{API}/auth/login", data={"username": email, "password": password}, timeout=30)
    response.raise_for_status()
    return response.json()["access_token"]


class ConversationRunner:
    """Chạy 1 hội thoại: gửi tin nhắn / điền form / chọn chuyến theo phản hồi của bot, đánh giá 👍 / 👎."""

    fallback_streak = 0                       # số lượt extract lùi về OpenAI liên tiếp — đếm XUYÊN hội thoại

    def __init__(self, planned: PlannedConversation, token: str, conn):
        """Chuẩn bị phiên với RNG riêng theo plan_id (chạy lại cho cùng câu hỏi)."""
        self.planned = planned
        self.persona = PERSONAS[planned.persona]
        self.rng = random.Random(f"{SEED}:{planned.plan_id}")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.conn = conn
        self.conversation_id = ""
        self.route = self.rng.choice(bank.ROUTES)
        self.flight_date = self._future_date()
        self.search_id: str | None = None
        self.pending_forms: list[dict] = []
        self.pending_selection: dict | None = None
        self.last_question: bank.DomainQuestion | None = None
        self.used_questions: set[str] = set()
        self.http_errors = 0
        self.stop_reason = ""

    def run(self) -> list[TurnRecord]:
        """Chạy đủ số lượt dự kiến (dừng sớm khi lỗi). Như frontend: tự sinh id, tin nhắn đầu tạo hội thoại → tiêu đề
        lấy từ câu đầu (POST /conversations/ trước sẽ để tiêu đề "New Chat")."""
        self.conversation_id = str(uuid.uuid4())
        records = []
        for turn_index in range(self.planned.target_turns):
            record = self._one_turn(turn_index)
            records.append(record)
            append_jsonl(TURNS_LOG, asdict(record))
            if self.stop_reason:
                break
        return records

    def _one_turn(self, turn_index: int) -> TurnRecord:
        """Ưu tiên trả lời form / chọn chuyến bot đang chờ; không thì gửi tin nhắn tiếp theo của kịch bản."""
        if self.pending_forms:
            return self._submit_form(turn_index, self.pending_forms.pop(0))
        if self.pending_selection:
            return self._submit_selection(turn_index)
        text, expected = self._next_message(turn_index)
        return self._send(turn_index, "message", text, expected, "messages", {"message": text})

    # ── gửi ────────────────────────────────────────────────────────────────────────────────────────────────
    def _send(self, turn_index: int, kind: str, text: str, expected: list[str], path: str, body: dict) -> TurnRecord:
        """Gọi API, đọc trace của lượt trong chat_turn_logs, quyết định đánh giá."""
        record = TurnRecord(self.planned.plan_id, self.conversation_id, self.planned.email, self.planned.persona,
                            turn_index, kind, text, expected)
        try:
            response = requests.post(f"{API}/conversations/{self.conversation_id}/{path}", headers=self.headers,
                                     json=body, timeout=REQUEST_TIMEOUT_S)
        except requests.RequestException as error:
            record.http_status = -1
            self._count_error(f"lỗi mạng: {error}")
            return record
        record.http_status = response.status_code
        if response.status_code != 200:
            self._count_error(f"HTTP {response.status_code}: {response.text[:200]}")
            return record
        self.http_errors = 0
        data = response.json()
        self._read_actions(data.get("ui_actions") or [], record)
        self._read_trace(data.get("message_id"), record)
        self._give_feedback(data, record)
        return record

    def _count_error(self, message: str) -> None:
        """Đếm lỗi HTTP liên tiếp; quá ngưỡng thì dừng cả lần chạy."""
        self.http_errors += 1
        print("  !", message)
        if self.http_errors >= MAX_HTTP_ERRORS:
            self.stop_reason = f"{MAX_HTTP_ERRORS} lỗi HTTP liên tiếp"

    def _read_actions(self, actions: list[dict], record: TurnRecord) -> None:
        """Ghi lại form / danh sách vé bot vừa hiện để lượt sau phản ứng."""
        for action in actions:
            kind = action.get("type")
            record.ui_actions.append(kind)
            payload = action.get("payload") or {}
            if kind in FORM_TYPES and not action.get("submitted"):
                self.pending_forms.append(action)
            elif kind == "require_flight_selection":
                self.pending_selection = payload
            elif kind == "flight_list" and payload.get("search_id"):
                self.search_id = payload["search_id"]

    def _read_trace(self, message_id: str | None, record: TurnRecord) -> None:
        """Intent, kết quả, độ trễ, chi phí, model extract của lượt — đọc chat_turn_logs (chỉ đọc).
        Backend ghi log SAU khi trả response → chờ đúng dòng của message_id (chạy thử 08/12: đọc ngay ra rỗng)."""
        row = None
        for _attempt in range(TRACE_WAIT_TRIES):
            with self.conn.cursor() as cursor:
                cursor.execute(
                    """SELECT intents, outcome, latency_ms, cost_usd,
                              (SELECT s->>'extract_provider_used' FROM jsonb_array_elements(node_spans) s
                               WHERE s ? 'extract_provider_used' LIMIT 1)
                       FROM chat_turn_logs WHERE message_id::text = %s""", (message_id or "",))
                row = cursor.fetchone()
            self.conn.rollback()
            if row:
                break
            time.sleep(TRACE_WAIT_SECONDS)
        if not row:
            print(f"  ! chưa thấy log lượt của message {message_id}")
        if row:
            record.actual_intents, record.outcome, record.latency_ms = list(row[0] or []), row[1], int(row[2] or 0)
            record.cost_usd, record.provider = float(row[3] or 0), row[4] or ""
        self._check_extract_provider(record)

    def _check_extract_provider(self, record: TurnRecord) -> None:
        """Fallback OpenAI lẻ (model local trả sai schema 1 câu) là hành vi thật → giữ, chạy tiếp. Dừng khi fallback
        LIÊN TIẾP hoặc llama-server không trả /health: khi đó mọi lượt sau đều lệch (sự cố e8 28/11/2026).
        Chạy 08/12: dừng nhầm ở 1 câu "so sánh phí đổi vé VN và VJ" bị hiểu thành analyze_flights."""
        if not record.provider:
            return
        if record.provider == "llamacpp":
            ConversationRunner.fallback_streak = 0
            return
        ConversationRunner.fallback_streak += 1
        print(f"  ! extract lùi về {record.provider} ({ConversationRunner.fallback_streak} lượt liên tiếp): "
              f"{record.text[:80]}")
        llama_ok = requests.get(LLAMA_HEALTH_URL, timeout=10).status_code == 200
        if ConversationRunner.fallback_streak >= MAX_FALLBACK_STREAK or not llama_ok:
            self.stop_reason = (f"extract lùi về {record.provider} {ConversationRunner.fallback_streak} lượt liên tiếp"
                                f" / llama /health {'ok' if llama_ok else 'LỖI'} — số liệu sẽ lệch")

    def _give_feedback(self, data: dict, record: TurnRecord) -> None:
        """👎 nhiều hơn khi lỗi / không tìm thấy / chậm / bot báo thiếu thông tin; còn lại phần lớn 👍 hoặc bỏ qua."""
        message_id = data.get("message_id")
        if not message_id:
            return
        content = (data.get("content") or "").lower()
        down = 0.06
        if record.outcome in ("error", "not_found"):
            down = 0.6
        elif "chưa có thông tin" in content or "không tìm thấy" in content:
            down = 0.4
        if record.latency_ms > SLOW_TURN_MS:
            down += 0.2
        roll = self.rng.random()
        if roll < down:
            record.rating = -1
        elif roll < down + 0.45:
            record.rating = 1
        else:
            return
        comment = self.rng.choice(bank.NEGATIVE_COMMENTS) if record.rating < 0 else ""
        body = {"rating": record.rating, "comment": comment or None}
        requests.put(f"{API}/conversations/{self.conversation_id}/messages/{message_id}/feedback",
                     headers=self.headers, json=body, timeout=30)

    # ── form / chọn chuyến ─────────────────────────────────────────────────────────────────────────────────
    def _submit_form(self, turn_index: int, action: dict) -> TurnRecord:
        """Điền form bot hiện (sân bay / ngày / tuổi trẻ em) bằng giá trị hợp lý với hành trình của phiên."""
        kind, payload = action["type"], action.get("payload") or {}
        if kind == "require_location":
            wanted = self.route[0] if payload.get("target_field") == "origin" else self.route[1]
            codes = [item["iata"] for item in payload.get("suggestions") or []]
            values = {"iata": wanted if wanted in codes or not codes else self.rng.choice(codes)}
        elif kind == "require_date":
            chosen = max(self.flight_date, date.fromisoformat(payload.get("min_date") or self.flight_date.isoformat()))
            if payload.get("field") == "return_date":
                chosen += timedelta(days=self.rng.randint(2, 7))
            values = {"field": payload.get("field"), "date": chosen.isoformat()}
        else:
            count = payload.get("count_hint") or self.rng.randint(1, 2)
            values = {"ages": [self.rng.randint(0, 11) for _ in range(count)]}
        body = {"action_id": action["id"], "type": kind, "values": values}
        return self._send(turn_index, "form", json.dumps(values, ensure_ascii=False), [bank.SEARCH], "ui-submit", body)

    def _submit_selection(self, turn_index: int) -> TurnRecord:
        """Bot hỏi chọn chuyến để so sánh → chọn 2 chuyến trong danh sách vé vừa tìm."""
        search_id = self.pending_selection.get("search_id") or self.search_id
        self.pending_selection = None
        flights = requests.get(f"{API}/flights/cache/{search_id}", headers=self.headers, timeout=30).json()
        ids = [flight["id"] for flight in (flights.get("flights") or [])[:6]]
        chosen = self.rng.sample(ids, 2) if len(ids) >= 2 else ids
        return self._send(turn_index, "compare", f"chọn {chosen}", [bank.ANALYZE], "resume",
                          {"selected_flight_ids": chosen})

    # ── tin nhắn ───────────────────────────────────────────────────────────────────────────────────────────
    def _next_message(self, turn_index: int) -> tuple[str, list[str]]:
        """Câu tiếp theo theo loại hội thoại; lượt đầu có thể gộp 2–3 ý."""
        flow = self.planned.flow
        if turn_index == 0:
            text, expected = self._opening(flow)
        elif flow in ("search", "multi") and self.search_id and self.rng.random() < 0.6:
            text, expected = self._after_search()
        elif self.last_question and self.last_question.follow_ups and self.rng.random() < 0.5:
            text, expected = self.rng.choice(self.last_question.follow_ups), [self.last_question.intent]
        elif flow == "promo":
            text, expected = self._domain_question(prefer="promotion")
        elif flow == "edge" and self.rng.random() < 0.5:
            text, expected = self._search_message(complete=True)
        else:
            text, expected = self._domain_question()
        return self._style(text), expected

    def _opening(self, flow: str) -> tuple[str, list[str]]:
        """Câu mở đầu theo loại hội thoại."""
        if flow == "multi" or self.rng.random() < MULTI_INTENT_SHARE[0] + MULTI_INTENT_SHARE[1]:
            return self._multi_intent()
        if flow == "search":
            return self._search_message(complete=self.rng.random() < 0.6)
        if flow == "promo":
            return self._domain_question(prefer="promotion")
        if flow == "chat":
            pool = bank.SMALL_TALK if self.rng.random() < 0.5 else bank.OUT_OF_SCOPE_MESSAGES
            return self.rng.choice(pool), [bank.OUT_OF_SCOPE]
        if flow == "edge":
            text, intent = self.rng.choice(bank.EDGE_MESSAGES)
            return text.format(date=self._date_text(self.flight_date)), [intent]
        return self._domain_question()

    def _multi_intent(self) -> tuple[str, list[str]]:
        """Một tin nhắn 2 ý (hoặc 3 ý): tìm vé / chính sách / khuyến mãi ghép bằng từ nối tự nhiên."""
        three = self.rng.random() < MULTI_INTENT_SHARE[1] / sum(MULTI_INTENT_SHARE)
        parts = [self._search_message(complete=True), self._domain_question()]
        if three:
            parts.append(self._domain_question(prefer="promotion"))
        else:
            self.rng.shuffle(parts)
        text = parts[0][0]
        for part_text, _ in parts[1:]:
            text += self.rng.choice(bank.CONNECTORS) + part_text[0].lower() + part_text[1:]
        expected = sorted({intent for _, intents in parts for intent in intents})
        return text, expected

    def _search_message(self, complete: bool) -> tuple[str, list[str]]:
        """Câu tìm vé (đủ thông tin hoặc thiếu để bot hiện form)."""
        templates = bank.SEARCH_TEMPLATES if complete else bank.SEARCH_INCOMPLETE
        return self.rng.choice(templates).format(
            from_city=self.rng.choice(bank.CITY_NAMES[self.route[0]]),
            to_city=self.rng.choice(bank.CITY_NAMES[self.route[1]]),
            date=self._date_text(self.flight_date),
            return_date=self._date_text(self.flight_date + timedelta(days=self.rng.randint(2, 7))),
            adults=self.rng.randint(1, 3)), [bank.SEARCH]

    def _after_search(self) -> tuple[str, list[str]]:
        """Đã có danh sách vé: lọc / so sánh / đổi ý / hỏi chính sách liên quan chuyến bay."""
        roll = self.rng.random()
        if roll < 0.45:
            text, intent = self.rng.choice(bank.FILTER_MESSAGES)
            return text, [intent]
        if roll < 0.7:
            return self.rng.choice(bank.COMPARE_MESSAGES), [bank.ANALYZE]
        if roll < 0.85:
            self.flight_date = self._future_date()
            return self.rng.choice(bank.CHANGE_MIND).format(
                to_city=self.rng.choice(bank.CITY_NAMES[self.rng.choice(bank.ROUTES)[1]]),
                date=self._date_text(self.flight_date)), [bank.SEARCH]
        return self._domain_question(prefer="policy")

    def _domain_question(self, prefer: str | None = None) -> tuple[str, list[str]]:
        """Câu hỏi nghiệp vụ theo miền persona hay hỏi; không lặp câu trong cùng hội thoại."""
        domain = prefer or self.rng.choices(list(self.persona.domains), weights=list(self.persona.domains.values()))[0]
        pool = [q for q in bank.DOMAIN_QUESTIONS if q.domain == domain and q.text not in self.used_questions]
        pool = pool or [q for q in bank.DOMAIN_QUESTIONS if q.text not in self.used_questions] or bank.DOMAIN_QUESTIONS
        question = self.rng.choice(pool)
        self.used_questions.add(question.text)
        self.last_question = question
        airlines = list(question.airlines) or ["VN", "VJ"]
        first = self.rng.choice(airlines)
        second = "VJ" if first == "VN" else "VN"
        text = question.text.format(hang=self.rng.choice(bank.AIRLINE_NAMES[first]),
                                    hang2=self.rng.choice(bank.AIRLINE_NAMES[second]))
        return text, [question.intent]

    # ── kiểu gõ ────────────────────────────────────────────────────────────────────────────────────────────
    def _style(self, text: str) -> str:
        """Biến đổi câu theo persona: viết tắt, gõ sai 1 từ, bỏ dấu, thêm từ lịch sự."""
        if self.rng.random() < self.persona.abbreviate:
            for full, short in ABBREVIATIONS.items():
                if full in text and self.rng.random() < 0.6:
                    text = text.replace(full, short)
        if self.rng.random() < self.persona.typo:
            text = self._typo(text)
        is_question = text.rstrip().endswith("?")
        text = text.rstrip().rstrip("?")
        # từ đệm đặt TRƯỚC dấu hỏi ("…thế nào ạ?"), câu hỏi chỉ nhận từ đệm hợp với câu hỏi
        ending = self.rng.choice(QUESTION_ENDINGS if is_question else bank.POLITE_ENDINGS)
        text = text + ending + ("?" if is_question else "")
        if self.rng.random() < self.persona.no_accent:
            text = vietnamese_accents.strip_marks(text).lower()
        return text

    def _typo(self, text: str) -> str:
        """Gõ sai 1 từ dài: lặp hoặc bỏ 1 ký tự."""
        words = text.split(" ")
        long_words = [i for i, word in enumerate(words) if len(word) >= 4 and word.isalpha()]
        if not long_words:
            return text
        index = self.rng.choice(long_words)
        word = words[index]
        position = self.rng.randint(1, len(word) - 2)
        words[index] = word[:position] + (word[position] if self.rng.random() < 0.5 else "") + word[position + 1:]
        return " ".join(words)

    def _future_date(self) -> date:
        """Ngày bay ở tương lai so với hôm nay THẬT."""
        return date.today() + timedelta(days=self.rng.randint(*DATE_AHEAD_DAYS))

    def _date_text(self, day: date) -> str:
        """Ngày viết theo nhiều kiểu khách hay gõ."""
        # mẫu câu đã có chữ "ngày" trước {date} → không thêm "ngày" ở đây (chạy thử: "ngày ngày 29 tháng 12")
        return self.rng.choice([f"{day.day}/{day.month}", f"{day.day:02d}/{day.month:02d}",
                                f"{day.day} tháng {day.month}", f"{day.day}-{day.month}-{day.year}"])


# ── Ghi lùi thời gian ──────────────────────────────────────────────────────────────────────────────────────────

def backdate_conversation(conn, conversation_id: str, planned: PlannedConversation, records: list[TurnRecord]) -> None:
    """Dời thời điểm mọi dòng của 1 hội thoại về giờ trong kế hoạch: lượt i bắt đầu sau lượt trước
    (độ trễ thật + thời gian khách đọc / gõ). latency_ms không đổi."""
    rng = random.Random(f"{SEED}:time:{planned.plan_id}")
    start = datetime.fromisoformat(planned.start_vn)
    with conn.cursor() as cursor:
        cursor.execute("SELECT id, message_id, latency_ms FROM chat_turn_logs WHERE conversation_id = %s "
                       "ORDER BY created_at", (conversation_id,))
        turns = cursor.fetchall()
        cursor.execute("SELECT id, role FROM messages WHERE conversation_id = %s ORDER BY created_at",
                       (conversation_id,))
        messages = cursor.fetchall()
        position = {message_id: index for index, (message_id, _) in enumerate(messages)}
        moment, last_bot = start, start
        for turn_id, bot_id, latency_ms in turns:
            bot_time = moment + timedelta(milliseconds=latency_ms or 0)
            cursor.execute("UPDATE chat_turn_logs SET created_at = %s WHERE id = %s", (bot_time, turn_id))
            if bot_id and bot_id in position:
                cursor.execute("UPDATE messages SET created_at = %s WHERE id = %s", (bot_time, bot_id))
                user_index = position[bot_id] - 1
                if user_index >= 0 and messages[user_index][1] == "USER":
                    cursor.execute("UPDATE messages SET created_at = %s WHERE id = %s",
                                   (moment, messages[user_index][0]))
                cursor.execute("UPDATE message_feedback SET created_at = %s WHERE message_id = %s",
                               (bot_time + timedelta(seconds=rng.randint(5, 90)), bot_id))
            last_bot = bot_time
            moment = bot_time + timedelta(seconds=rng.randint(*THINK_SECONDS))
        cursor.execute("UPDATE conversations SET created_at = %s, updated_at = %s WHERE id = %s",
                       (start - timedelta(seconds=2), last_bot, conversation_id))
    conn.commit()


def backdate_accounts(conn, emails: list[str], start_day: date) -> None:
    """Ngày tạo tài khoản mô phỏng → vài ngày trước ngày đầu kế hoạch (chỉ khi còn mới hơn ngày đầu kế hoạch)."""
    rng = random.Random(f"{SEED}:accounts:{start_day}")
    first_moment = datetime(start_day.year, start_day.month, start_day.day, tzinfo=VN_TZ)
    with conn.cursor() as cursor:
        for email in emails:
            created = (first_moment - timedelta(days=rng.randint(*ACCOUNT_CREATED_BEFORE_DAYS))).replace(
                hour=rng.randint(8, 22), minute=rng.randint(0, 59))
            cursor.execute("UPDATE users SET created_at = %s WHERE lower(email) = lower(%s) AND created_at > %s",
                           (created, email, first_moment))
    conn.commit()


def spent_usd(conn) -> float:
    """Tổng chi phí các lượt thuộc hội thoại mô phỏng đã chạy."""
    ids = [row["conversation_id"] for row in read_jsonl(MANIFEST)]
    if not ids:
        return 0.0
    with conn.cursor() as cursor:
        cursor.execute("SELECT coalesce(sum(cost_usd), 0) FROM chat_turn_logs WHERE conversation_id::text = ANY(%s)",
                       (ids,))
        total = float(cursor.fetchone()[0])
    conn.rollback()
    return total


# ── Báo cáo ────────────────────────────────────────────────────────────────────────────────────────────────────

def print_report() -> None:
    """Tổng hợp turns.jsonl: số lượt theo ngày, intent, kết quả, độ trễ, chi phí, đánh giá, tách ý câu nhiều ý."""
    turns = read_jsonl(TURNS_LOG)
    if not turns:
        print("chưa có lượt nào")
        return
    starts = {row["plan_id"]: row["start_vn"][:10] for row in read_jsonl(MANIFEST)}
    print(f"{len(turns)} lượt, {len({t['conversation_id'] for t in turns})} hội thoại")
    print("theo ngày:", dict(sorted(Counter(starts.get(t["plan_id"], "?") for t in turns).items())))
    print("loại lượt:", dict(Counter(t["kind"] for t in turns)))
    print("kết quả:", dict(Counter(t["outcome"] or f"HTTP {t['http_status']}" for t in turns)))
    print("intent:", dict(Counter(i for t in turns for i in t["actual_intents"])))
    latencies = sorted(t["latency_ms"] for t in turns if t["latency_ms"])
    if latencies:
        p95 = latencies[int(0.95 * (len(latencies) - 1))]
        print(f"độ trễ: trung vị {statistics.median(latencies) / 1000:.1f} s, p95 {p95 / 1000:.1f} s")
    print(f"chi phí: ${sum(t['cost_usd'] for t in turns):.3f}")
    print("đánh giá:", dict(Counter({1: "👍", -1: "👎", 0: "không"}[t["rating"]] for t in turns)))
    multi = [t for t in turns if t["kind"] == "message" and len(t["expected_intents"]) >= 2]
    if multi:
        exact = sum(set(t["expected_intents"]) == set(t["actual_intents"]) for t in multi)
        print(f"câu nhiều ý: {len(multi)}, tách đúng đủ intent {exact} ({exact / len(multi):.0%})")


def append_jsonl(path, row: dict) -> None:
    """Nối 1 dòng JSON."""
    with open(path, "a", encoding="utf-8") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path) -> list[dict]:
    """Đọc file JSONL, chưa có thì rỗng."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def finished_plan_ids() -> set[str]:
    """plan_id của các hội thoại đã chạy xong (để chạy tiếp khi bị ngắt)."""
    return {row["plan_id"] for row in read_jsonl(MANIFEST)}


if __name__ == "__main__":
    raise SystemExit(main())
