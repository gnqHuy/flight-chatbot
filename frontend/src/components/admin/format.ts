/** Định dạng + bảng màu dùng chung cho trang admin. */

// Giữ QH (Bamboo) dù chatbot đã gỡ hãng này: thống kê / lượt chat CŨ trong DB vẫn có QH, cần hiển thị đúng tên.

export const AIRLINE_COLORS: Record<string, string> = { VN: '#0e7490', VJ: '#dc2626', QH: '#15803d' };
export const AIRLINE_NAMES: Record<string, string> = { VN: 'Vietnam Airlines', VJ: 'Vietjet Air', QH: 'Bamboo Airways' };

export const INTENT_LABELS: Record<string, string> = {
  search_flight: 'Tìm vé',
  filter_sort_flights: 'Lọc / sắp xếp',
  analyze_flights: 'So sánh',
  policy_question: 'Chính sách',
  promo_search: 'Khuyến mãi',
  out_of_scope: 'Ngoài phạm vi',
};

export const NODE_LABELS: Record<string, string> = {
  extract_intent: 'Tách ý định',
  search_flights: 'Tìm vé (Duffel)',
  filter_sort_flights: 'Lọc / sắp xếp',
  analyze_flights: 'So sánh',
  policy_retrieval: 'Tra chính sách',
  promo_retrieval: 'Tra khuyến mãi',
  final_response: 'Soạn câu trả lời',
};

export const OUTCOME_STYLE: Record<string, { label: string; cls: string }> = {
  ok: { label: 'Trả lời được', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  not_found: { label: 'Không tìm thấy', cls: 'bg-amber-50 text-amber-700 border-amber-200' },
  error: { label: 'Lỗi', cls: 'bg-red-50 text-red-700 border-red-200' },
};

/** Một màu chủ đạo cho số liệu; xanh/vàng/đỏ chỉ dành cho trạng thái. */
export const ACCENT = '#1a3bf7';
export const ACCENT_SOFT = '#93a5fb';
export const GOOD = '#059669';
export const WARN = '#d97706';
export const BAD = '#dc2626';
export const MUTED = '#94a3b8';

const nf = new Intl.NumberFormat('vi-VN');
export const fmtInt = (v: number | null | undefined) => (v == null ? '—' : nf.format(Math.round(v)));
export const fmtPct = (v: number | null | undefined, digits = 0) =>
  v == null ? '—' : `${(v * 100).toFixed(digits).replace('.', ',')}%`;
export const fmtUsd = (v: number | null | undefined) =>
  v == null ? '—' : v < 1 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`;
export const fmtMs = (v: number | null | undefined) =>
  v == null ? '—' : v >= 1000 ? `${(v / 1000).toFixed(1).replace('.', ',')} giây` : `${Math.round(v)} ms`;
export const fmtDate = (iso: string) => {
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
  return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}`;
};
export const fmtDateTime = (iso: string | null | undefined) =>
  iso
    ? new Date(iso).toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit', year: 'numeric' })
    : '—';
