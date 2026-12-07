"""
scripts/evaluation/smoke_test_chat_api.py — thử nhanh chatbot qua API sau khi chuyển sang kho v2 (28/11/2026, người dùng duyệt).
Gọi server đang chạy (localhost:8000) bằng tài khoản thử rag-test@example.com; ĐỌC chat_turn_logs để lấy intent / nguồn.

    python -m scripts.evaluation.smoke_test_chat_api

Tài khoản: đăng ký 1 lần qua POST /api/v1/auth/register, mật khẩu ngẫu nhiên lưu ở CREDENTIALS (ngoài repo, không in).
Mỗi câu 1 hội thoại mới. Ghi data/kb_stats/2026-11-28/e8_api_smoke.md: câu, intent, provider extract, thời gian, câu trả lời, link nguồn
trong câu trả lời (URL có nằm trong kho v2 không), chunk được dùng (retrieved used=True).
EXTRACT_PROVIDER=llamacpp (.env): kiểm llama-server /health trước khi chạy; lượt nào extract_provider_used khác llamacpp
(fallback OpenAI — số liệu không phải của model local) → ghi báo cáo phần đã chạy và DỪNG (exit 2).
"""
import json
import re
import secrets
import sys
import time

import httpx

from app.ai_orchestrator.llm import extract_health

from scripts.paths import BACKEND, DATA

API = "http://localhost:8000/api/v1"
EMAIL = "rag-test@example.com"      # "rag-test@local" bị EmailStr từ chối (tên miền phải có dấu chấm)
# ngoài repo, cạnh project_3.1/: <thư mục khoá luận>/env_backup/ (không lên git)
CREDENTIALS = BACKEND.parent.parent / "env_backup" / "rag-test.credentials.json"
CHUNKS = DATA / "kb" / "chunks" / "e3_chunks.jsonl"
REPORT = DATA / "kb_stats" / "2026-11-28" / "e8_api_smoke.md"
TIMEOUT_S = 180
LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
QUESTIONS = [
    ("VN", "Hành lý xách tay hạng Phổ thông của Vietnam Airlines được mang bao nhiêu kg?"),
    ("VN", "Vietnam Airlines có cho mang thú cưng lên khoang hành khách không?"),
    ("VN", "Vietnam Airlines dong quay lam thu tuc truoc gio bay bao lau?"),                  # không dấu
    ("VN", "Hoàn vé Phổ thông tiết kiệm nội địa của Vietnam Airlines mất phí bao nhiêu?"),
    ("VN", "Chuyến bay bị chậm trên 4 tiếng thì hành khách được bồi thường thế nào theo Nghị định 208?"),  # NĐ 208
    ("VJ", "Vietjet cho mang hành lý xách tay tối đa bao nhiêu kg?"),
    ("VJ", "Giá mua thêm hành lý ký gửi 20kg của Vietjet chặng nội địa là bao nhiêu?"),      # giá từ ảnh
    ("VJ", "Vietjet co ho tro tre em di mot minh khong?"),                                      # không dấu
    ("VJ", "Phụ nữ mang thai 32 tuần có được bay Vietjet không?"),
    ("VJ", "Đổi tên hành khách trên vé Vietjet được không?"),
    ("VN", "Vietnam Airlines đang có chương trình khuyến mãi nào?"),                            # khuyến mãi VN
    ("VJ", "Vietjet đang có khuyến mãi vé rẻ nào không?"),                                      # khuyến mãi VJ
]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    problem = extract_health.require_llama_health()
    if problem:
        print(f"DỪNG: {problem}")
        return 1
    v2_urls = {row["url"] for row in map(json.loads, open(CHUNKS, encoding="utf-8"))}
    with httpx.Client(timeout=TIMEOUT_S) as client:
        token = login(client)
        headers = {"Authorization": f"Bearer {token}"}
        results = []
        for number, (airline, question) in enumerate(QUESTIONS, 1):
            conversation = client.post(f"{API}/conversations/", params={"title": f"rag-test {number}"}, headers=headers)
            conversation.raise_for_status()
            conversation_id = conversation.json()["id"]
            started = time.time()
            reply = client.post(f"{API}/conversations/{conversation_id}/messages", json={"message": question},
                                headers=headers)
            seconds = time.time() - started
            body = reply.json() if reply.status_code == 200 else {"content": f"HTTP {reply.status_code}: {reply.text[:300]}"}
            results.append({"airline": airline, "question": question, "seconds": seconds, "body": body,
                            "conversation_id": conversation_id})
            print(f"  {number:2}. {seconds:5.1f} s · HTTP {reply.status_code} · {question[:60]}", flush=True)
            provider = turn_log(conversation_id).get("extract_provider")
            if extract_health.non_local_turns([provider]):
                print(f"DỪNG: câu {number} extract_provider_used = {provider!r} (không phải llamacpp) — kiểm "
                      f"llama-server rồi chạy lại; báo cáo chỉ gồm {number} câu đã chạy")
                write_report(results, v2_urls)
                return 2
    write_report(results, v2_urls)
    return 0


def login(client: httpx.Client) -> str:
    """Đăng ký tài khoản thử (lần đầu) rồi đăng nhập; mật khẩu chỉ nằm trong CREDENTIALS."""
    if CREDENTIALS.exists():
        password = json.loads(CREDENTIALS.read_text(encoding="utf-8"))["password"]
    else:
        password = secrets.token_urlsafe(24)
        response = client.post(f"{API}/auth/register", json={"email": EMAIL, "password": password,
                                                              "full_name": "RAG test"})
        if response.status_code >= 400:
            raise SystemExit(f"Đăng ký thất bại: HTTP {response.status_code} {response.text[:300]}")
        CREDENTIALS.write_text(json.dumps({"email": EMAIL, "password": password}), encoding="utf-8")
        print(f"đã đăng ký {EMAIL}; mật khẩu lưu ở {CREDENTIALS}")
    response = client.post(f"{API}/auth/login", data={"username": EMAIL, "password": password})
    if response.status_code >= 400:
        raise SystemExit(f"Đăng nhập thất bại: HTTP {response.status_code}")
    return response.json()["access_token"]


def turn_log(conversation_id: str) -> dict:
    """Dòng chat_turn_logs của lượt (CHỈ ĐỌC): intent, hãng, chunk được dùng."""
    from sqlmodel import Session, select

    from app.database.database import engine
    from app.database.models.admin_models import ChatTurnLog

    with Session(engine) as session:
        row = session.exec(select(ChatTurnLog).where(ChatTurnLog.conversation_id == conversation_id)).first()
        if row is None:
            return {}
        extract_span = next((span for span in row.node_spans or [] if span.get("node") == "extract_intent"), {})
        return {"intents": row.intents, "airlines": row.airlines, "outcome": row.outcome,
                "extract_provider": extract_span.get("extract_provider_used"),
                "used": [item for item in row.retrieved or [] if item.get("used")], "latency_ms": row.latency_ms}


def write_report(results: list[dict], v2_urls: set[str]) -> None:
    lines = ["# Thử nhanh chatbot qua API — kho v2 (airline_kb_vi_v2)\n",
             f"Tài khoản {EMAIL}; mỗi câu 1 hội thoại mới. \"Link trong kho v2\": URL nguồn trong câu trả lời có nằm trong "
             f"các URL chunk của kho v2 (e3_chunks) không — khuyến mãi lấy từ luồng khuyến mãi nên không có trong danh sách "
             f"này.\n", "| # | Câu | Intent | Thời gian | Link nguồn (trong kho v2 / tổng) |", "|---|---|---|---|---|"]
    details = []
    for number, result in enumerate(results, 1):
        log = turn_log(result["conversation_id"])
        content = result["body"].get("content", "")
        links = [url.split("#")[0] for url in LINK.findall(content)]
        in_v2 = [url for url in links if url in v2_urls]
        lines.append(f"| {number} | {result['question']} | {', '.join(log.get('intents') or []) or '—'} | "
                     f"{result['seconds']:.1f} s | {len(in_v2)} / {len(links)} |")
        details.append(f"\n## {number}. [{result['airline']}] {result['question']}\n")
        details.append(f"- Intent: {log.get('intents')} · extract: {log.get('extract_provider')} · hãng: "
                       f"{log.get('airlines')} · kết quả: {log.get('outcome')} · "
                       f"{result['seconds']:.1f} s")
        details.append(f"- UI action: {[action.get('type') for action in result['body'].get('ui_actions') or []]}")
        for url in links:
            details.append(f"- Link: {url} — {'có trong kho v2' if url in v2_urls else 'KHÔNG có trong URL chunk v2'}")
        for item in log.get("used") or []:
            details.append(f"- Chunk dùng: [{item.get('airline')}] {item.get('section') or '—'} · rerank "
                           f"{item.get('rerank')} · {item.get('url')}")
        details.append(f"\n{content}\n")
    REPORT.write_text("\n".join(lines + details) + "\n", encoding="utf-8")
    print(f"ghi {REPORT}")


if __name__ == "__main__":
    sys.exit(main())
