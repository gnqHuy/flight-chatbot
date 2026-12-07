"""
6 bước pipeline kho tri thức, theo thứ tự chạy (điều phối: data_pipeline/pipeline.py):

    importer.py   1. import   data/kb/crawl/final_urls_{HÃNG}.jsonl → bảng crawler_urls (kèm category)
    fetcher.py    2. fetch    tải HTML (HTTP tĩnh / Playwright — adapter.needs_browser)
    extractor.py  3. extract  HTML → văn bản sạch (+ adapter hãng ở airlines/)
    formatter.py  4. format   LLM chuẩn hoá → JSON theo section; prompt ở prompts.py, schema ở app/schemas/kb_format.py
    chunker.py    5. chunk    cắt đoạn → bảng kb_chunks (+ flight_promotions)
    indexer.py    6. index    embed + nạp Qdrant
"""
