"""
Schema đầu ra của LLM ở bước format pipeline kho tri thức (structured output, json_schema).

JSON theo schema này được lưu nguyên vào crawler_staging.formatted; chunker.py đọc lại để cắt chunk.
Lưu ý: description của các Field cũng là một phần prompt (LLM đọc qua JSON schema) → sửa prompt
(data_pipeline/steps/prompts.py) thì xem lại cả các description ở đây.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field


# Một mục nội dung của trang.
class Section(BaseModel):
    path: list[str] = Field(description="Tiêu đề mục từ lớn đến nhỏ, KHÔNG gồm tiêu đề trang. Ví dụ "
                                        "['Tiêu chuẩn hành lý xách tay', 'Hạng Phổ thông']")
    text: str = Field(description="TOÀN BỘ nội dung mục (không tóm tắt), mỗi ý một dòng bắt đầu bằng '- ', mỗi ý "
                                  "tự hiểu được khi đứng một mình. Câu hỏi thường gặp: 'Hỏi: ...\\nĐáp: ...'")


# Một chặng bay áp dụng khuyến mãi.
class Route(BaseModel):
    from_code: Optional[str] = Field(description="Mã IATA điểm đi, vd HAN; null nếu không rõ")
    to_code: Optional[str] = Field(description="Mã IATA điểm đến, vd DAD; null nếu không rõ")


# Thông tin chương trình khuyến mãi LLM điền từ trang.
class Promo(BaseModel):
    promo_name: str = Field(description="Tên chương trình, đúng như tiêu đề trang")
    promo_code: Optional[str] = Field(description="Mã nhập khi thanh toán; null nếu không có")
    booking_start: Optional[str] = Field(description="Ngày bắt đầu đặt vé YYYY-MM-DD; null nếu không ghi")
    booking_end: Optional[str] = Field(description="Ngày kết thúc đặt vé YYYY-MM-DD; null nếu không ghi")
    travel_start: Optional[str] = Field(description="Ngày bắt đầu bay YYYY-MM-DD; null nếu không ghi")
    travel_end: Optional[str] = Field(description="Ngày kết thúc bay YYYY-MM-DD; null nếu không ghi")
    routes: list[Route] = Field(description="Các chặng áp dụng nếu trang liệt kê cụ thể; [] nếu không")
    markets: list[str] = Field(description="Thị trường/quốc gia áp dụng nếu nêu chung, vd ['Hàn Quốc']; [] nếu không")
    fare_classes: list[str] = Field(description="Hạng vé áp dụng, vd ['Economy']; [] nếu không nêu")
    discount_text: Optional[str] = Field(description="Mức ưu đãi cụ thể, vd 'giảm 30%', 'đồng giá 499.000 VND', "
                                                     "'hoàn 200.000 VND cho hoá đơn từ 5.000.000 VND'")
    conditions: str = Field(description="Điều kiện áp dụng chính, tóm gọn: đối tượng (chủ thẻ nào, hạng hội viên), "
                                        "kênh mua, đầu BIN, giới hạn số lần, chặng / hạng vé…")


# Trang đã format (bản v5).
class PageDoc(BaseModel):
    title: str
    summary: str = Field(description="1–2 câu (≤ 40 từ): trang nói về gì, của hãng nào")
    is_substantive: bool = Field(description="false nếu trang không có thông tin thực chất (chỉ danh sách link, "
                                             "lời chào, trang lỗi) — khi đó sections = []")
    scope: Literal["domestic", "international", "both", "unknown"]
    effective_date: Optional[str] = Field(description="Ngày bắt đầu hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    valid_until: Optional[str] = Field(description="Ngày hết hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    sections: list[Section]


# Trang khuyến mãi đã format (bản v5).
class PromoPageDoc(BaseModel):
    """Trang khuyến mãi. `promo` BẮT BUỘC (không Optional) và đứng TRƯỚC sections: khi được phép null, model
    trả null cho hầu hết ưu đãi thanh toán / đối tác (VN 11/2026: 28/34 trang) dù trang ghi rõ mức hoàn, đầu BIN…"""
    title: str
    summary: str = Field(description="1–2 câu (≤ 40 từ): trang nói về gì, của hãng nào")
    is_substantive: bool = Field(description="false nếu trang không có thông tin thực chất (chỉ danh sách link, "
                                             "lời chào, trang lỗi) — khi đó sections = []")
    scope: Literal["domestic", "international", "both", "unknown"]
    effective_date: Optional[str] = Field(description="Ngày bắt đầu hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    valid_until: Optional[str] = Field(description="Ngày hết hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    promo: Promo = Field(description="Thông tin chương trình ưu đãi của trang (luôn điền)")
    sections: list[Section]


# Các mục của phần sau khi trang dài bị chia (bản v5).
class PartDoc(BaseModel):
    sections: list[Section]

# ── kb-format-v6.1 (27/11/2026): chủ đề + nguồn cho TỪNG section ─────────────────────────────────────────────────
# danh sách chủ đề cố định ở data_pipeline/config.SECTION_TOPICS (prompt in kèm nhãn tiếng Việt); loại trang (page_type)
# do code gắn từ crawler_urls.category, không nằm trong schema LLM
from app.services.data_pipeline.config import SECTION_TOPICS  # noqa: E402 — tách khối v6 cho dễ so với v5

SectionTopic = Literal[tuple(SECTION_TOPICS)]


# Một mục nội dung kèm chủ đề và nguồn chữ / ảnh (bản v6).
class SectionV6(BaseModel):
    path: list[str] = Field(description="Tên mục từ lớn đến nhỏ, KHÔNG gồm tiêu đề trang, KHÔNG có ký hiệu Markdown "
                                        "(#, *, **). Ví dụ ['Tiêu chuẩn hành lý xách tay', 'Hạng Phổ thông']")
    topic: SectionTopic = Field(description="Chủ đề của RIÊNG mục này, chọn 1 mã trong danh sách chủ đề của prompt; "
                                            "không thuộc chủ đề nào → other")
    source: Literal["text", "image"] = Field(description="image nếu nội dung mục lấy từ khối [ẢNH: …] … [/ẢNH]; "
                                                         "còn lại text")
    text: str = Field(description="TOÀN BỘ nội dung mục (không tóm tắt), mỗi ý một dòng bắt đầu bằng '- ', mỗi ý "
                                  "tự hiểu được khi đứng một mình. Câu hỏi thường gặp: 'Hỏi: ...\nĐáp: ...'")


# Trang đã format (bản v6, đang dùng).
class PageDocV6(BaseModel):
    title: str
    summary: str = Field(description="1–2 câu (≤ 40 từ): trang nói về gì, của hãng nào")
    is_substantive: bool = Field(description="false nếu trang không có thông tin thực chất (chỉ danh sách link, "
                                             "lời chào, trang lỗi) — khi đó sections = []")
    scope: Literal["domestic", "international", "both", "unknown"]
    effective_date: Optional[str] = Field(description="Ngày bắt đầu hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    valid_until: Optional[str] = Field(description="Ngày hết hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    sections: list[SectionV6]


# Trang khuyến mãi đã format (bản v6, đang dùng).
class PromoPageDocV6(BaseModel):
    """Như PromoPageDoc (promo BẮT BUỘC, trước sections), section dạng v6."""
    title: str
    summary: str = Field(description="1–2 câu (≤ 40 từ): trang nói về gì, của hãng nào")
    is_substantive: bool = Field(description="false nếu trang không có thông tin thực chất (chỉ danh sách link, "
                                             "lời chào, trang lỗi) — khi đó sections = []")
    scope: Literal["domestic", "international", "both", "unknown"]
    effective_date: Optional[str] = Field(description="Ngày bắt đầu hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    valid_until: Optional[str] = Field(description="Ngày hết hiệu lực YYYY-MM-DD nếu trang ghi rõ; null")
    promo: Promo = Field(description="Thông tin chương trình ưu đãi của trang (luôn điền)")
    sections: list[SectionV6]


# Các mục của phần sau khi trang dài bị chia (bản v6, đang dùng).
class PartDocV6(BaseModel):
    sections: list[SectionV6]
