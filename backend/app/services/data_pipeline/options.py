"""
Tham số chung cho mọi bước pipeline. Không đọc / ghi gì.
Worker tạo từ tham số run admin xếp hàng (runs.options_from_params); luồng khuyến mãi tự điền only_ids / refresh /
force cho từng bước (promo/run.options_for).

Tách khỏi pipeline.py để steps/* import được mà không tạo vòng (pipeline.py import steps/*).
"""
from dataclasses import dataclass, field

DEFAULT_AIRLINES = ("VN", "VJ")            # hãng có adapter (airlines/registry.py)


@dataclass
class PipelineOptions:
    """Tham số của một lần chạy các bước pipeline."""
    airlines: list[str] = field(default_factory=lambda: list(DEFAULT_AIRLINES))
    # Lọc category. None mang nghĩa RIÊNG từng bước (giữ như cũ):
    #   fetch → PIPELINE_CATEGORIES;  extract / format / chunk / index → không lọc (gồm cả promotion).
    categories: set[str] | None = None
    force: bool = False                 # làm lại cả URL đã qua bước đó
    include_review: bool = False        # (chunk) nạp cả trang NEEDS_REVIEW
    only_ids: set[int] | None = None    # (fetch) chỉ tải các URL này — luồng khuyến mãi tự điền
    # (mọi bước) chỉ xử lý các URL này — admin chọn. Tách khỏi only_ids: only_ids chỉ lọc fetch (extract … index của
    # luồng khuyến mãi vẫn xử lý mọi trang sẵn sàng), url_ids lọc mọi bước.
    url_ids: set[int] | None = None
    # (fetch) tải lại cả trang đã có, nhưng trang đã đi tiếp (FORMATTED…INDEXED) GIỮ trạng thái → extract (force)
    # so content_hash: không đổi → giữ nguyên, khỏi format lại; đổi → EXTRACTED. Dùng ở run promo (promo/run.py).
    refresh: bool = False

    def __post_init__(self):
        """Chuẩn hoá mã hãng viết hoa, đổi danh sách lọc thành set."""
        self.airlines = [c.upper() for c in self.airlines]
        if self.categories is not None:
            self.categories = set(self.categories)
        if self.url_ids is not None:
            self.url_ids = set(self.url_ids)
