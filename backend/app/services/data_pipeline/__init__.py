"""
Pipeline xây kho tri thức (KB — knowledge base) cho chatbot.

    discovery/   bước 0: tìm URL + phân loại trang
    steps/       bước 1–6: import → fetch → extract → format → chunk → index
    cli.py       MỘT cửa vào:  python -m app.services.data_pipeline --help
    pipeline.py  điều phối các bước (run_stages, run_promo); options.py: PipelineOptions
    inspect/     hàm soát lỗi (chỉ đọc); render.py: chữ in; report.py: số liệu báo cáo; admin.py: reset bảng
    config.py    cấu hình chung (model, ngưỡng, danh sách category xử lý...)
"""
