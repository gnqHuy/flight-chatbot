# Backend chatbot hãng bay

Hướng dẫn chạy chung, kiến trúc, quy ước và biến môi trường bắt buộc: xem `CLAUDE.md`.

## Chạy model extract local

Bước tách ý (node `extract_intent`) có thể dùng model Qwen3.5-2B đã finetune, chạy local bằng llama-server.
Lỗi (server tắt, quá giờ, JSON hỏng, sai schema) → lượt đó tự quay về OpenAI (`CHAT_MODEL`, gpt-5.6-luna).

1. Trong `.env`:
   ```
   EXTRACT_PROVIDER=llamacpp
   LLAMACPP_URL=http://127.0.0.1:8080      # 127.0.0.1, không localhost
   LLAMACPP_TIMEOUT=10
   LLAMA_SERVER_BIN=C:/…/llama-server.exe  # dấu /
   EXTRACT_GGUF=C:/…/extract-model.gguf
   EMBED_DEVICE=cpu                        # nhường VRAM cho llama-server (xem bước 4)
   ```

Thứ tự khởi động:

2. **llama-server trước, ở cửa sổ terminal RIÊNG ngoài VS Code** (Git Bash mở từ Start menu, `cd` vào `backend/`):
   ```
   bash scripts/maintenance/start_llama_server.sh
   ```
   Vì sao ngoài VS Code: reload / đóng VS Code (hoặc terminal tích hợp bị khởi động lại) có thể giết hoặc bỏ sót
   tiến trình llama-server — bản sót vẫn giữ VRAM, lần chạy sau thành 2 bản. Script tự kiểm tra: cổng 8080 đã có
   llama-server → in PID và thoát, không chạy bản thứ 2; cổng bị chương trình khác chiếm → báo lỗi.
   Lệnh chạy: `-ngl 99 -c 2048 -np 1 -lv 1 --host 127.0.0.1 --port 8080` (1 slot, log ít). Để cửa sổ này mở.
3. **Kiểm tra server sẵn sàng** (terminal khác): `curl http://127.0.0.1:8080/health` → `{"status":"ok"}`
   (`{"error":…"Loading model"}` / HTTP 503 = đang nạp model, chờ vài giây).
4. **Chạy backend** với `EMBED_DEVICE=cpu`: model embedding mặc định lên GPU, cùng llama-server + reranker dễ hết
   VRAM (4 GB). Embed 1 câu hỏi trên CPU chỉ chậm thêm chút; reranker vẫn ở GPU (chấm 50 ứng viên — CPU chậm hơn
   nhiều). Hết VRAM thì reranker tự lùi về CPU kèm cảnh báo; muốn ép CPU luôn: `RERANK_DEVICE=cpu`.
   Đặt trong `.env` như bước 1 hoặc chỉ cho lần chạy này: `EMBED_DEVICE=cpu python run_dev.py`. Log khởi động:
   - `Model extract local sẵn sàng (…, warm-up N ms)` — đang dùng model local;
   - `llama-server không kết nối được (… chưa chạy …) → dùng OpenAI, 60 s sau thử lại` — app vẫn chạy bằng OpenAI.
   Server tắt giữa chừng: lỗi KẾT NỐI → bỏ qua llama-server 60 s (đi thẳng OpenAI, không chờ connect); chỉ log
   1 warning lúc chuyển sang down và 1 warning `llama-server đã kết nối lại` khi dùng lại được — không log mỗi lượt.
   Timeout / JSON hỏng / sai schema: chỉ lượt đó fallback (log warning kèm output thô), không đánh dấu down.
5. Mỗi lượt ghi vào span `extract_intent` (`chat_turn_logs.node_spans`): `extract_provider_used`
   (`llamacpp` | `openai-fallback` | `openai`), `latency_ms`, `prompt_version` (`extract-ft` khi model local trả lời),
   `extract_output` (task JSON model trả).

Kiểm tra GPU / tắt tiến trình sót (Git Bash):
```
nvidia-smi                                       # bảng Processes: llama-server.exe (và python.exe nếu model nhúng lên GPU) + MiB đang dùng
netstat -ano | grep ":8080 .*LISTENING"          # PID đang giữ cổng 8080 (cột cuối)
tasklist //FI "IMAGENAME eq llama-server.exe"    # mọi bản llama-server đang chạy (có PID)
taskkill //F //PID <PID>                         # tắt 1 tiến trình sót (dấu // trong Git Bash)
```
Có 2 llama-server trong `nvidia-smi` → tắt bản không giữ cổng 8080.

Quay về OpenAI: `EXTRACT_PROVIDER=openai` (mặc định) rồi khởi động lại backend.

## Giá vé

Duffel trả giá bằng USD; backend đổi sang VND lúc parse (`app/utils/flight_parser.py`) theo tỷ giá cố định:
```
USD_TO_VND_RATE=25450      # tuỳ chọn, mặc định 25450
```
Đổi tỷ giá → khởi động lại backend; vé đã lưu trong Redis giữ giá cũ tới khi hết hạn (REDIS_TTL).

## Gỡ lỗi câu trả lời

`chat_turn_logs` chỉ lưu `final_context` (node_results, đã cắt), không lưu `known_info` / lịch sử đưa vào prompt.
Cần xem đủ input của bước sinh câu trả lời:
```
DEBUG_FINAL_PROMPT=1       # mặc định 0; khởi động lại backend
```
→ mỗi lượt log INFO `[DEBUG_FINAL_PROMPT] input final_response:` gồm context, known_info, history, question (không cắt).
Xuất lượt của 1 hội thoại: `python -m scripts.evaluation.export_chat_turns --conversation <conversation_id>`.

Chấm model trên bộ test: `python -m scripts.evaluation.evaluate_extract_intent --provider llamacpp --label ft-v1-q4 --set test`
(xem `scripts/extract_model/README.md`).
