"""
services/data_pipeline/crawling/url_classifier.py

Phân loại URL/trang cho kho tri thức hàng không.

Thay đổi so với bản cũ:
  - Chia batch (bản cũ gửi TẤT CẢ URL trong 1 request → output bị cắt khi > vài trăm URL
    → json.loads lỗi → except trả mọi URL = "general" → toàn bộ bị loại).
  - Dùng id thay vì bắt LLM chép lại URL (LLM hay sửa/cắt URL → key không khớp).
  - Có title/h1/description của trang (crawler đã render) → phân loại chính xác hơn chỉ nhìn URL.
  - Rule-based trước, LLM sau → rẻ và ổn định hơn.
  - Lỗi thì trả "unknown" (GIỮ lại), không bao giờ âm thầm loại bỏ.
"""
import json
import logging
import re
import time

from openai import OpenAI

from app.core.config import OPENAI_API_KEY

logger = logging.getLogger(__name__)
client = OpenAI(api_key=OPENAI_API_KEY)

MODEL = "gpt-4o-mini"
BATCH_SIZE = 60
MAX_RETRIES = 2

CATEGORIES = {
    "baggage", "check_in", "fare_conditions", "special_services", "experience", "airport",
    "legal", "support", "additional", "promotion", "loyalty", "travel_info", "booking", "general",
}

SYSTEM_PROMPT = """Bạn phân loại trang web của hãng hàng không cho kho tri thức RAG về chính sách, dịch vụ và khuyến mãi.
Mỗi dòng input có dạng: id | url | tiêu đề | mô tả

Category:
- baggage: hành lý (xách tay, ký gửi, quá cước, hành lý đặc biệt, thất lạc)
- check_in: làm thủ tục, check-in online/sân bay, lên máy bay
- fare_conditions: hạng vé, điều kiện giá vé, phí, hoàn/hủy/đổi vé
- special_services: trẻ em, em bé, thai phụ, người khuyết tật, xe lăn, thú cưng, y tế
- experience: hạng ghế, suất ăn, giải trí, wifi, trải nghiệm trên chuyến bay
- airport: sân bay, nhà ga, phòng chờ, nối chuyến/transit
- legal: điều lệ vận chuyển, điều khoản, bảo mật, cookie, quyền lợi hành khách
- support: FAQ, hỏi đáp, liên hệ, khiếu nại, hướng dẫn chung
- additional: dịch vụ mua thêm (chọn ghế, suất ăn trả trước, bảo hiểm, nâng hạng, xe đưa đón)
- promotion: khuyến mãi, ưu đãi, chương trình giảm giá, đối tác ưu đãi
- loyalty: chương trình hội viên, tích điểm, dặm thưởng (Lotusmiles, Bamboo Club, SkyJoy)
- travel_info: giấy tờ, visa, quy định nhập cảnh, sức khỏe, cẩm nang du lịch
- booking: mua vé, thanh toán, quản lý đặt chỗ, xuất hóa đơn
- general: CHỈ khi chắc chắn không có giá trị tri thức: tin tức doanh nghiệp, tuyển dụng, nhà đầu tư,
  báo chí, đội tàu bay, trang SEO chặng bay/điểm đến, trang tài khoản cá nhân, trang chủ, trang trống.

Nguyên tắc: không chắc chắn thì KHÔNG chọn general — chọn category gần nhất.
Tin tức có nội dung khuyến mãi hoặc thay đổi chính sách → promotion / category chính sách tương ứng.
Trả về JSON: {"items": [{"id": <int>, "category": "<category>"}]} cho MỌI id."""

# Rule-based: chắc chắn general → không tốn LLM
RULE_GENERAL = re.compile(
    r"/(tuyen-dung|careers?|recruitment|nha-dau-tu|investors?|quan-he-co-dong|co-dong|"
    r"press-release|thong-cao-bao-chi|our-fleets?|doi-tau-bay|sitemap|enewsletter|test-data)(/|$)",
    re.I)
# Rule-based: chắc chắn category (theo path)
RULE_CATEGORY = [(re.compile(p, re.I), c) for p, c in [
    (r"/(hanh-ly|baggage)", "baggage"),
    (r"/(khuyen-mai|promotions?|uu-dai|offers?)(/|$)", "promotion"),
    (r"/(faq|hoi-dap|cau-hoi-thuong-gap)(/|$)", "support"),
    (r"/(dieu-le-van-chuyen|conditions-of-carriage)", "legal"),
    (r"/(lotusmiles|bamboo-club|skyjoy)(/|$)", "loyalty"),
]]


def _rule(url: str) -> str | None:
    if RULE_GENERAL.search(url):
        return "general"
    for rx, cat in RULE_CATEGORY:
        if rx.search(url):
            return cat
    return None


def _llm_batch(batch: list[dict]) -> dict[int, str]:
    lines = []
    for i, it in enumerate(batch):
        title = (it.get("title") or it.get("h1") or "").replace("|", " ")[:120]
        desc = (it.get("description") or "").replace("|", " ").replace("\n", " ")[:160]
        lines.append(f"{i} | {it['url']} | {title} | {desc}")

    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model=MODEL,
                temperature=0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": "\n".join(lines)},
                ],
            )
            data = json.loads(resp.choices[0].message.content)
            out = {}
            for row in data.get("items", []):
                try:
                    idx, cat = int(row["id"]), str(row["category"]).strip().lower()
                except (KeyError, TypeError, ValueError):
                    continue
                if 0 <= idx < len(batch) and cat in CATEGORIES:
                    out[idx] = cat
            missing = len(batch) - len(out)
            if missing:
                logger.warning(f"[classifier] batch thiếu {missing} id → 'unknown'")
            return out
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[classifier] batch lỗi (lần {attempt + 1}): {e}")
            time.sleep(2 * (attempt + 1))
    return {}


def classify_pages(items: list[dict]) -> dict[str, str]:
    """items: [{"url", "title"?, "h1"?, "description"?}] → {url: category}. Không bao giờ raise."""
    result: dict[str, str] = {}
    todo = []
    for it in items:
        cat = _rule(it["url"])
        if cat:
            result[it["url"]] = cat
        else:
            todo.append(it)
    logger.info(f"[classifier] rule: {len(result)} | LLM: {len(todo)}")

    for start in range(0, len(todo), BATCH_SIZE):
        batch = todo[start:start + BATCH_SIZE]
        cats = _llm_batch(batch)
        for i, it in enumerate(batch):
            result[it["url"]] = cats.get(i, "unknown")

    stats: dict[str, int] = {}
    for c in result.values():
        stats[c] = stats.get(c, 0) + 1
    logger.info(f"[classifier] Done: {stats}")
    return result


def classify_urls(urls: list[str]) -> dict[str, str]:
    """Tương thích interface cũ (chỉ có URL)."""
    return classify_pages([{"url": u} for u in urls])