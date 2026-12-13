/**
 * Cắt phần đầu của câu trả lời đang stream sao cho Markdown hiển thị gọn: không lộ ký hiệu thô của cú pháp mới viết dở.
 * Dùng ở hooks/useSmoothText (hiện chữ dần) → MessageItem render bằng react-markdown.
 *
 * Vì sao cần: chữ hiện dần theo ký tự nên có lúc dừng giữa "[Vietjet](https://…" hay "**7 kg" — react-markdown sẽ in
 * nguyên "[Vietjet](https://…" / "**7 kg" rồi một nhịp sau mới thành link / chữ đậm → nhấp nháy.
 */

/** Phần hiển thị được của `text` khi mới hiện tới ký tự thứ `length`. */
export function visibleMarkdown(text: string, length: number): string {
  let prefix = text.slice(0, length);
  prefix = dropUnfinishedTableRow(prefix, length < text.length);
  prefix = dropUnfinishedLink(prefix);
  return closeOpenBold(prefix);
}

/** Dòng bảng ("| … |") chưa hiện hết → bỏ cả dòng: bảng hiện từng hàng trọn, không có hàng nửa chừng vỡ khung.
 *  Bảng mới có hàng tiêu đề (chưa có dòng "| --- |") → giữ lại cả bảng: 1 hàng lẻ được render thành chữ thường rồi
 *  mới hoá bảng → nháy. */
function dropUnfinishedTableRow(prefix: string, isCut: boolean): string {
  if (!isCut) return prefix;
  const lastBreak = prefix.lastIndexOf('\n');
  const currentLine = prefix.slice(lastBreak + 1);
  let kept = isTableLine(currentLine) ? prefix.slice(0, lastBreak + 1) : prefix;
  if (!kept.endsWith('\n')) return kept;
  const lines = kept.split('\n');
  let tableRows = 0;
  for (let index = lines.length - 2; index >= 0 && isTableLine(lines[index]); index -= 1) tableRows += 1;
  if (tableRows === 1) kept = lines.slice(0, lines.length - 2).join('\n') + '\n';
  return kept;
}

function isTableLine(line: string): boolean {
  return line.trimStart().startsWith('|');
}

/** "[chữ" hoặc "[chữ](url" chưa đóng ngoặc ở cuối → cắt trước dấu "[": link hiện một lần, đã đủ chữ và địa chỉ. */
function dropUnfinishedLink(prefix: string): string {
  const unfinished = /\[[^\]\n]*$|\[[^\]\n]*\]\([^)\s]*$/.exec(prefix);
  if (!unfinished) return prefix;
  return prefix.slice(0, unfinished.index);
}

/** Số "**" lẻ (chữ đậm đang viết dở) → đóng tạm ở cuối để phần đã hiện in đậm ngay, không lộ dấu "**". */
function closeOpenBold(prefix: string): string {
  const markers = prefix.match(/\*\*/g)?.length ?? 0;
  if (markers % 2 === 0) return prefix;
  // "**" nằm ngay cuối (chưa có chữ nào sau nó) → bỏ hẳn thay vì in chữ đậm rỗng
  if (prefix.endsWith('**')) return prefix.slice(0, -2);
  return `${prefix.trimEnd()}**`;
}
