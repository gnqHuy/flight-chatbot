"""
Tham số chung cho mọi bước pipeline (thay cho argparse.Namespace trước đây). Không đọc / ghi gì.
CLI / worker tạo từ tham số run (runs.options_from_params); pipeline.py tự điền only_ids (sample / promo).

Tách khỏi pipeline.py để steps/* import được mà không tạo vòng (pipeline.py import steps/*).
"""
from dataclasses import dataclass, field

DEFAULT_AIRLINES = ("VN", "VJ")            # hãng có adapter (airlines/registry.py)


@dataclass
class PipelineOptions:
    airlines: list[str] = field(default_factory=lambda: list(DEFAULT_AIRLINES))
    # Lọc category. None mang nghĩa RIÊNG từng bước (giữ như cũ):
    #   fetch → PIPELINE_CATEGORIES;  extract / format / chunk / index → không lọc (gồm cả promotion).
    categories: set[str] | None = None
    force: bool = False                 # làm lại cả URL đã qua bước đó
    retry_errors: bool = False          # (fetch) thử lại URL lỗi
    include_review: bool = False        # (chunk) nạp cả trang NEEDS_REVIEW
    limit: int | None = None            # (fetch, format) chỉ xử lý N trang đầu
    sample: int | None = None           # (all) chỉ tải N URL rải đều các loại
    seed: int = 42                      # (sample) đổi seed để lấy mẫu khác
    until: str | None = None            # (all, promo) dừng sau bước này
    from_csv: str | None = None         # (import) nạp {DIR}/{HÃNG}_categories.csv
    verified_only: bool = False         # (import) chỉ nạp trang discover đã mở được
    pages: list[str] | None = None      # (promo) chỉ đọc các trang danh sách này; không tắt khuyến mãi ở trang khác
    only_ids: set[int] | None = None    # (fetch) chỉ tải các URL này — pipeline tự điền (sample / promo)
    # (mọi bước) chỉ xử lý các URL này — người dùng chọn (admin / --url-id). Tách khỏi only_ids: only_ids chỉ lọc
    # fetch (extract … index của sample / promo vẫn xử lý mọi trang sẵn sàng), url_ids lọc mọi bước.
    url_ids: set[int] | None = None
    # (fetch) tải lại cả trang đã có, nhưng trang đã đi tiếp (FORMATTED…INDEXED) GIỮ trạng thái → extract (--force)
    # so content_hash: không đổi → giữ nguyên, khỏi format lại; đổi → EXTRACTED. Dùng ở run promo (promo/run.py).
    refresh: bool = False

    def __post_init__(self):
        self.airlines = [c.upper() for c in self.airlines]
        if self.categories is not None:
            self.categories = set(self.categories)
        if self.url_ids is not None:
            self.url_ids = set(self.url_ids)
