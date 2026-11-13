"""
Pipeline xây kho tri thức (KB — knowledge base) cho chatbot.

    airlines/      adapter website từng hãng (VN, VJ): URL, vùng nội dung, khuyến mãi — get_adapter(code)
    steps/         bước 1–6: import (+ phân loại category) → fetch → extract (+ HTML → dòng) → format → chunk → index
    promo/         luồng khuyến mãi riêng: tìm (discover) → đối chiếu DB + sửa tay / ẩn (sync) → điều phối (run)
    __main__.py    CLI 5 lệnh:   python -m app.services.data_pipeline --help (gọi đúng hàm admin dùng)
    pipeline.py    điều phối các bước (run_stages, run_promo); options.py: PipelineOptions
    runs.py        theo dõi lần chạy, hàng đợi pipeline_runs, worker chạy nền
    storage.py     file HTML gốc + thao tác tay trên URL (thêm URL, text tay, chạy lại)
    inspect.py     trace 1 URL (CLI + API admin), thử extract URL không lưu; report.py: số liệu + bảng in
    tools/         reset_tables (python -m app.services.data_pipeline.tools.reset_tables — XOÁ dữ liệu)
    config.py      cấu hình chung (model, ngưỡng, danh sách category xử lý...)
"""
