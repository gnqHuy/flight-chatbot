"""
Pipeline xây kho tri thức (KB — knowledge base) cho chatbot. Mọi thao tác làm trên trang admin; chỉ worker chạy
ở terminal.

    airlines/      adapter website từng hãng (VN, VJ): URL, vùng nội dung, khuyến mãi — get_adapter(code)
    steps/         bước 1–6: import (+ phân loại category) → fetch → extract (+ HTML → dòng) → format → chunk → index
    promo/         luồng khuyến mãi riêng: tìm (discover) → đối chiếu DB + sửa tay / ẩn (sync) → điều phối (run)
    __main__.py    worker:   python -m app.services.data_pipeline worker (chạy run admin xếp hàng)
    pipeline.py    điều phối các bước (run_stage_list, run_promo); options.py: PipelineOptions
    runs.py        theo dõi lần chạy, hàng đợi pipeline_runs, worker chạy nền
    storage.py     file HTML gốc + thao tác tay trên URL (thêm URL, text tay, chạy lại)
    inspect.py     trace 1 URL (trang /admin/kb); report.py: số liệu trạng thái (trang /admin/pipeline)
    tools/         reset_tables (python -m app.services.data_pipeline.tools.reset_tables — XOÁ dữ liệu)
    config.py      cấu hình chung (model, ngưỡng, danh sách category xử lý...)
"""
