/** Định dạng + bảng màu dùng chung cho trang admin. */

// Giữ QH (Bamboo) dù chatbot đã gỡ hãng này: thống kê / lượt chat CŨ trong DB vẫn có QH, cần hiển thị đúng tên.

export const AIRLINE_COLORS: Record<string, string> = {
  VN: 'var(--chart-2)',
  VJ: 'var(--chart-1)',
  QH: 'var(--chart-4)',
};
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
  ok: { label: 'Trả lời được', cls: 'bg-secondary text-secondary-foreground border-border' },
  not_found: { label: 'Không tìm thấy', cls: 'bg-muted text-muted-foreground border-border' },
  error: { label: 'Lỗi', cls: 'bg-destructive/10 text-destructive border-destructive/30' },
};

/** Một màu chủ đạo cho số liệu từ hệ semantic tokens; trạng thái lỗi dùng --destructive. */
export const ACCENT = 'var(--chart-1)';
export const ACCENT_SOFT = 'var(--chart-4)';
export const GOOD = 'var(--chart-1)';
export const WARN = 'var(--chart-4)';
export const BAD = 'var(--destructive)';
export const MUTED = 'var(--muted-foreground)';

const nf = new Intl.NumberFormat('vi-VN');
/** Số nguyên có dấu ngăn cách, không có thì "—". */
export const fmtInt = (v: number | null | undefined) => (v == null ? '—' : nf.format(Math.round(v)));
/** Tỉ lệ dạng phần trăm (dấu phẩy thập phân). */
export const fmtPct = (v: number | null | undefined, digits = 0) =>
  v == null ? '—' : `${(v * 100).toFixed(digits).replace('.', ',')}%`;
/** Số tiền USD, 4 chữ số lẻ khi nhỏ hơn 1 đô. */
export const fmtUsd = (v: number | null | undefined) =>
  v == null ? '—' : v < 1 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`;
/** Thời gian: mili giây, từ 1000 ms trở lên đổi sang giây. */
export const fmtMs = (v: number | null | undefined) =>
  v == null ? '—' : v >= 1000 ? `${(v / 1000).toFixed(1).replace('.', ',')} giây` : `${Math.round(v)} ms`;
/** Ngày dạng dd/mm. */
export const fmtDate = (iso: string) => {
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
  return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}`;
};
/** Ngày giờ theo định dạng Việt Nam, không có thì "—". */
export const fmtDateTime = (iso: string | null | undefined) =>
  iso
    ? new Date(iso).toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit', year: 'numeric' })
    : '—';

// ── Pipeline / kho tri thức / khuyến mãi ──────────────────────────────────────────────────────────────────────

/** Thứ tự chạy của pipeline (bước import chỉ chạy từ CLI — admin chọn từ fetch). */
export const PIPELINE_STAGES = ['fetch', 'extract', 'format', 'chunk', 'index'] as const;
export const STAGE_LABELS: Record<string, string> = {
  import: 'Nạp danh sách URL',
  promo: 'Tìm khuyến mãi',
  fetch: 'Tải trang',
  extract: 'Trích nội dung',
  format: 'Chuẩn hoá (LLM)',
  chunk: 'Chia đoạn',
  index: 'Nạp Qdrant',
};

/** Hãng chạy pipeline = hãng có adapter website ở backend (data_pipeline/airlines/registry.py). */
export const PIPELINE_AIRLINES = ['VN', 'VJ'] as const;

/** Chỉ số luồng khuyến mãi theo hãng (= backend promo/run.py AirlinePromoReport), theo thứ tự hiển thị. */
export const PROMO_METRIC_LABELS: Record<string, string> = {
  found: 'Tìm thấy',
  duplicates: 'Trùng URL',
  live: 'Đang chạy',
  new: 'Mới',
  reactivated: 'Bật lại',
  changed: 'Nội dung đổi',
  unchanged: 'Không đổi',
  skipped: 'Extract bỏ',
  deactivated_gone: 'Tắt (đã gỡ)',
  deactivated_expired: 'Tắt (hết hạn)',
  expired_off: 'Hết hạn, giữ tắt',
  protected: 'Giữ (sửa tay)',
  tokens: 'Token format',
};

/** Nhóm URL trong báo cáo khuyến mãi (backend promo/run.py AirlinePromoReport.urls), theo thứ tự hiển thị. */
export const PROMO_URL_GROUP_LABELS: Record<string, string> = {
  new: 'Mới',
  reactivated: 'Bật lại',
  changed: 'Nội dung đổi',
  deactivated_gone: 'Tắt (đã gỡ)',
  deactivated_expired: 'Tắt (hết hạn)',
  protected: 'Giữ (sửa tay)',
};

/** = backend config.CATEGORY_LABEL (+ exclude) */
export const CATEGORY_LABELS: Record<string, string> = {
  policy: 'Chính sách',
  service: 'Dịch vụ & hướng dẫn',
  travel_tip: 'Cẩm nang thủ tục bay',
  notice: 'Thông báo',
  loyalty: 'Hội viên',
  promotion: 'Khuyến mãi',
  airport_guide: 'Sân bay',
  destination: 'Cẩm nang điểm đến',
  route: 'Chặng bay',
  exclude: 'Loại bỏ',
};

export const RUN_STATUS_STYLE: Record<string, { label: string; cls: string }> = {
  queued: { label: 'Đang chờ', cls: 'bg-muted text-muted-foreground border-border' },
  running: { label: 'Đang chạy', cls: 'bg-primary/15 text-primary border-primary/30' },
  completed: { label: 'Hoàn tất', cls: 'bg-secondary text-secondary-foreground border-border' },
  failed: { label: 'Lỗi', cls: 'bg-destructive/10 text-destructive border-destructive/30' },
  cancelled: { label: 'Đã huỷ', cls: 'bg-muted text-muted-foreground border-border' },
  interrupted: { label: 'Bị ngắt', cls: 'bg-accent/10 text-accent border-accent/30' },
};
/** Câu ngắn sau "Đã xếp hàng …": backend đã tự bật worker, hay vì sao không bật. */
export const workerLaunchText = (worker?: { started: boolean; reason: string }) =>
  !worker ? 'Worker sẽ lấy ra chạy.' : worker.started ? 'Đã tự bật worker — chạy xong worker tự tắt.' : `${worker.reason}.`;

export const ACTIVE_RUN_STATUSES = ['queued', 'running'];

/** crawler_staging.status */
export const STAGING_STATUS_STYLE: Record<string, { label: string; cls: string }> = {
  FETCHED: { label: 'Đã tải', cls: 'bg-muted text-muted-foreground border-border' },
  EXTRACTED: { label: 'Đã trích', cls: 'bg-secondary text-secondary-foreground border-border' },
  FORMATTED: { label: 'Đã chuẩn hoá', cls: 'bg-primary/10 text-primary border-primary/25' },
  NEEDS_REVIEW: { label: 'Cần xem lại', cls: 'bg-accent/15 text-accent border-accent/30' },
  CHUNKED: { label: 'Đã chia đoạn', cls: 'bg-primary/15 text-primary border-primary/30' },
  INDEXED: { label: 'Đã nạp', cls: 'bg-primary text-primary-foreground border-primary' },
  SKIPPED: { label: 'Bỏ qua', cls: 'bg-muted/70 text-muted-foreground border-border' },
  ERROR: { label: 'Lỗi', cls: 'bg-destructive/10 text-destructive border-destructive/30' },
};

/** Lý do trong hàng chờ xem lại (skip_reason / NEEDS_REVIEW / ERROR_<bước>) */
export const REVIEW_REASON_LABELS: Record<string, string> = {
  NEEDS_REVIEW: 'LLM có dấu hiệu sai / thiếu',
  IMAGE_ONLY: 'Nội dung nằm trong ảnh',
  EMPTY: 'Gần như không có chữ',
  HUB: 'Chỉ có link điều hướng',
  LLM_EMPTY: 'LLM đánh giá không có thông tin',
  NOT_VIETNAMESE: 'Không phải tiếng Việt',
  DUPLICATE: 'Trùng trang khác',
  EXPIRED: 'Đã hết hạn',
};
/** Nhãn tiếng Việt của lý do cần xem lại / lỗi ở bước nào. */
export const reviewReasonLabel = (reason: string) =>
  REVIEW_REASON_LABELS[reason] || (reason.startsWith('ERROR_') ? `Lỗi ở bước ${reason.slice(6).toLowerCase()}` : reason);

export const PROMO_STATE_LABELS: Record<string, string> = {
  active: 'Đang chạy',
  upcoming: 'Sắp tới',
  expired: 'Hết hạn',
  no_date: 'Không rõ ngày',
};

/** "yyyy-mm-dd" → "dd/mm/yyyy" (ngày không giờ — không qua Date để khỏi lệch múi giờ) */
export const fmtDay = (iso: string | null | undefined) => {
  if (!iso) return '—';
  const [year, month, day] = iso.slice(0, 10).split('-');
  return `${day}/${month}/${year}`;
};

/** Thời lượng giữa 2 mốc (chưa xong → tới bây giờ) */
export const fmtDuration = (start: string | null | undefined, end?: string | null) => {
  if (!start) return '—';
  const seconds = Math.max(0, Math.round(((end ? new Date(end) : new Date()).getTime() - new Date(start).getTime()) / 1000));
  if (seconds < 60) return `${seconds} giây`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} phút ${seconds % 60} giây`;
  return `${Math.floor(minutes / 60)} giờ ${minutes % 60} phút`;
};
