#!/usr/bin/env bash
# scripts/maintenance/start_llama_server.sh — chạy llama-server cho model extract_intent finetune (Git Bash, trong thư mục backend/).
#   bash scripts/maintenance/start_llama_server.sh
# Chạy ở cửa sổ terminal RIÊNG ngoài VS Code (xem README "Chạy model extract local").
# Đọc LLAMA_SERVER_BIN (đường dẫn llama-server.exe) và EXTRACT_GGUF (file .gguf) từ biến môi trường; chưa đặt thì lấy
# từ backend/.env (chỉ 2 biến này — không source cả .env vì DATABASE_URL… có ký tự bash hiểu sai).
# Server nghe 127.0.0.1:8080 = LLAMACPP_URL mặc định của backend (core/config.py). Không ghi log ra file.
set -euo pipefail

ENV_FILE="$(dirname "$0")/../../.env"     # script ở scripts/maintenance/ → backend/.env
HOST=127.0.0.1
PORT=8080

read_env() {   # read_env TÊN → giá trị trong .env (bỏ \r của file Windows và dấu nháy bao ngoài)
  [ -f "$ENV_FILE" ] || return 0
  grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}

port_owner_pid() {   # PID đang LISTEN ở cổng $PORT (rỗng nếu cổng trống) — netstat của Windows
  netstat -ano 2>/dev/null | tr -d '\r' | awk -v port=":$PORT" '$1 == "TCP" && $4 == "LISTENING" && $2 ~ port"$" {print $5; exit}'
}

process_name() {     # process_name PID → tên file thực thi (vd llama-server.exe)
  tasklist //FI "PID eq $1" //FO CSV //NH 2>/dev/null | tr -d '\r' | head -n 1 | cut -d, -f1 | tr -d '"'
}

# Đã có llama-server ở cổng này → không chạy bản thứ 2 (mỗi bản chiếm ~2 GB VRAM; bản 2 còn lỗi bind cổng nhưng có
# thể đã kịp nạp model lên GPU). Cổng bị chương trình khác chiếm → báo lỗi.
OWNER_PID="$(port_owner_pid)"
if [ -n "$OWNER_PID" ]; then
  OWNER_NAME="$(process_name "$OWNER_PID")"
  if [[ "$OWNER_NAME" == llama-server* ]]; then
    echo "llama-server đã chạy ở $HOST:$PORT (PID $OWNER_PID) — không chạy thêm bản thứ 2."
    echo "Kiểm tra: curl http://$HOST:$PORT/health   |   tắt: taskkill //F //PID $OWNER_PID"
    exit 0
  fi
  echo "Cổng $PORT đang bị chiếm bởi '${OWNER_NAME:-?}' (PID $OWNER_PID) — tắt chương trình đó trước." >&2
  exit 1
fi

LLAMA_SERVER_BIN="${LLAMA_SERVER_BIN:-$(read_env LLAMA_SERVER_BIN)}"
EXTRACT_GGUF="${EXTRACT_GGUF:-$(read_env EXTRACT_GGUF)}"

if [ -z "$LLAMA_SERVER_BIN" ] || [ ! -f "$LLAMA_SERVER_BIN" ]; then
  echo "Thiếu / sai LLAMA_SERVER_BIN='$LLAMA_SERVER_BIN' (đặt trong .env, vd C:/llama.cpp/llama-server.exe)" >&2
  exit 1
fi
if [ -z "$EXTRACT_GGUF" ] || [ ! -f "$EXTRACT_GGUF" ]; then
  echo "Thiếu / sai EXTRACT_GGUF='$EXTRACT_GGUF' (đặt trong .env, vd D:/models/extract-v1-q4_k_m.gguf)" >&2
  exit 1
fi

# -ngl 99: đưa mọi lớp lên GPU; -c 2048: mẫu train dài nhất ~960 token (ước lượng o200k, cả câu trả lời) + dư cho
# lịch sử dài hơn; tokenizer Qwen tiếng Việt có thể nhiều token hơn ước lượng.
# -np 1: 1 slot — backend gọi tuần tự, và -c chia đều cho các slot (nhiều slot → mỗi slot ít ngữ cảnh hơn).
# -lv 1: log ít (lỗi / cảnh báo + dòng khởi động), không in từng request.
exec "$LLAMA_SERVER_BIN" -m "$EXTRACT_GGUF" -ngl 99 -c 2048 -np 1 -lv 1 --host "$HOST" --port "$PORT"
