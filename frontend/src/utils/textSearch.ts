/** Bỏ dấu + chữ thường để so khớp tìm kiếm: "Hà Nội" → "ha noi", "Đà Lạt" → "da lat" (đ không tách dấu được → thay tay). */
export function fold(text: string): string {
  return text
    .replace(/đ/g, 'd')
    .replace(/Đ/g, 'D')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .trim();
}
