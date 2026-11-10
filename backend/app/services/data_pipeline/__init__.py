"""
Pipeline xây kho tri thức (KB — knowledge base) cho chatbot.

    discovery/   bước 0: tìm URL + phân loại trang
    steps/       bước 1–6: import → fetch → extract → format → chunk → index
    run.py       điểm vào chạy pipeline:  python -m app.services.data_pipeline.run --help
    config.py    cấu hình chung (model, ngưỡng, danh sách category xử lý...)
"""
