"""
Hàm soát lỗi pipeline — CHỈ ĐỌC (trừ khi ghi rõ, vd extract.save_trials), trả dataclass, không print.
CLI (cli.py) gọi rồi in bằng render.py; API admin / test dùng lại trực tiếp.

    pages.py    vì sao trang bị NEEDS_REVIEW (so extract với format)          → cli inspect page
    promos.py   kết quả luồng khuyến mãi trong DB; đối chiếu trang VN          → cli promo status / check-vn
    extract.py  thử fetch + extract URL bất kỳ                                → cli inspect extract
    search.py   thử tìm kiếm / lần từng bước truy vấn của node chính sách    → cli inspect search / trace
"""
