"""
Bước 0 — tìm URL của 3 hãng và phân loại trang.

    discover.py    điểm vào: sitemap + BFS crawl → crawler_logs/{HÃNG}_all.jsonl   (python -m app.services.data_pipeline discover crawl VN)
    sites.py       SiteConfig từng hãng (VN, QH, VJ) + giới hạn crawl   ← sửa phạm vi crawl ở đây
    urls.py        normalize_url() + bộ lọc URL, urls_in_json()
    categorize.py  phân loại trang (category) theo URL + tiêu đề — dùng ở bước import
"""
