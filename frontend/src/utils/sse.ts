/**
 * Parse luồng Server-Sent Events đọc từ fetch (response.body) — dùng cho POST …/messages/stream.
 * Không dùng EventSource: EventSource chỉ gửi GET, không gửi được body / header Authorization.
 *
 * Định dạng chuẩn: mỗi sự kiện là các dòng "event: <tên>" / "data: <json>" kết thúc bằng 1 dòng trống;
 * dòng bắt đầu bằng ":" là chú thích (heartbeat của backend) → bỏ qua. Dữ liệu có thể bị cắt ngang giữa 2 lần đọc
 * → giữ phần dở trong bộ đệm tới khi gặp dòng trống.
 */
export type SseEvent = { event: string; data: string };

/** Bộ phân tích luồng SSE: nhận từng mảnh chữ, gọi onEvent cho mỗi sự kiện trọn vẹn. */
export function createSseParser(onEvent: (event: SseEvent) => void): (chunk: string) => void {
  let buffer = '';
  return (chunk: string) => {
    // chuẩn hoá xuống dòng trên CẢ bộ đệm: "\r" cuối lần đọc trước + "\n" lần này vẫn thành 1 "\n"
    buffer = (buffer + chunk).replace(/\r\n/g, '\n');
    let boundary = buffer.indexOf('\n\n');
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const parsed = parseBlock(block);
      if (parsed) onEvent(parsed);
      boundary = buffer.indexOf('\n\n');
    }
  };
}

/** Đọc một khối SSE thành sự kiện (tên + dữ liệu), khối rỗng thì null. */
function parseBlock(block: string): SseEvent | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue;
    const colon = line.indexOf(':');
    const field = colon >= 0 ? line.slice(0, colon) : line;
    // theo chuẩn: bỏ đúng 1 dấu cách sau dấu ":"
    const value = colon >= 0 ? line.slice(colon + 1).replace(/^ /, '') : '';
    if (field === 'event') event = value;
    else if (field === 'data') dataLines.push(value);
  }
  if (dataLines.length === 0) return null;
  return { event, data: dataLines.join('\n') };
}
