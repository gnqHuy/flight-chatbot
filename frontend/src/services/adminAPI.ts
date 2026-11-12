import realApi from '@/utils/api';
import { ADMIN_PREVIEW, previewApi } from '@/services/adminPreview';
import type {
  AdminConversationDetail,
  AdminConversationRow,
  AdminUserRow,
  Airline,
  AuditRow,
  FeedbackRow,
  KbReport,
  KbUrlRow,
  Overview,
  Page,
  PipelineEvent,
  PlaygroundRequest,
  PlaygroundResult,
  PromoState,
  Promotion,
  PromotionPatch,
  PromotionPatchResult,
  RerunStage,
  ReplayResult,
  ReviewGroup,
  RunConflict,
  RunDetail,
  RunRequest,
  RunRow,
  RunSummary,
  ToEvalRequest,
  TurnDetail,
  UrlTrace,
  WorkerStatus,
} from '@/types/Admin';

// Chế độ xem trước (NEXT_PUBLIC_ADMIN_PREVIEW=1) → dữ liệu mẫu, không gọi backend
const api = ADMIN_PREVIEW ? previewApi : realApi;

export type Period = { from?: string; to?: string; airline?: string };

const clean = (o: Record<string, unknown>) =>
  Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && v !== '' && v !== null));

export const adminAPI = {
  overview: (p: Period) => api.get<Overview>('/admin/stats/overview', { params: clean(p) }).then((r) => r.data),
  timeseries: <T = Record<string, number | string>>(metric: string, p: Period, granularity = 'day') =>
    api
      .get<{ points: T[]; previous?: T[] }>('/admin/stats/timeseries', { params: clean({ ...p, metric, granularity }) })
      .then((r) => r.data),
  breakdown: (dimension: string, p: Period) =>
    api
      .get<{ items: { key: string; value: number; calls?: number }[] }>('/admin/stats/breakdown', {
        params: clean({ ...p, dimension }),
      })
      .then((r) => r.data.items),
  intentMix: (p: Period) =>
    api
      .get<{ points: { bucket: string; intent: string; share: number }[] }>('/admin/stats/intent-mix', {
        params: clean(p),
      })
      .then((r) => r.data.points),
  heatmap: (p: Period) =>
    api
      .get<{ cells: { dow: number; hour: number; value: number }[] }>('/admin/stats/heatmap', { params: clean(p) })
      .then((r) => r.data.cells),

  conversations: (params: Record<string, unknown>) =>
    api.get<Page<AdminConversationRow>>('/admin/conversations', { params: clean(params) }).then((r) => r.data),
  conversation: (id: string, reveal = false) =>
    api
      .get<AdminConversationDetail>(`/admin/conversations/${id}`, { params: reveal ? { reveal: true } : {} })
      .then((r) => r.data),
  turn: (id: string, reveal = false) =>
    api.get<TurnDetail>(`/admin/turns/${id}`, { params: reveal ? { reveal: true } : {} }).then((r) => r.data),
  replay: (id: string) => api.post<ReplayResult>(`/admin/turns/${id}/replay`).then((r) => r.data),

  users: (params: Record<string, unknown>) =>
    api.get<Page<AdminUserRow>>('/admin/users', { params: clean(params) }).then((r) => r.data),
  patchUser: (id: string, body: { role?: 'user' | 'admin'; is_active?: boolean }) =>
    api.patch(`/admin/users/${id}`, body).then((r) => r.data),
  auditLogs: (params: Record<string, unknown>) =>
    api.get<Page<AuditRow>>('/admin/audit-logs', { params: clean(params) }).then((r) => r.data),

  airlines: () => api.get<Airline[]>('/admin/airlines').then((r) => r.data),
  createAirline: (body: Omit<Airline, 'id'>) => api.post<Airline>('/admin/airlines', body).then((r) => r.data),
  updateAirline: (id: number, body: Omit<Airline, 'id'>) =>
    api.put<Airline>(`/admin/airlines/${id}`, body).then((r) => r.data),
  deleteAirline: (id: number) => api.delete(`/admin/airlines/${id}`),

  // ── pipeline chạy nền (worker lấy run QUEUED ra chạy) ──
  workerStatus: () => api.get<WorkerStatus>('/admin/pipeline/worker/status').then((r) => r.data),
  runs: (params: { status?: string; limit?: number } = {}) =>
    api.get<{ items: RunRow[] }>('/admin/pipeline/runs', { params: clean(params) }).then((r) => r.data.items),
  run: (id: string) => api.get<RunDetail>(`/admin/pipeline/runs/${id}`).then((r) => r.data),
  runEvents: (id: string, afterId = 0, limit = 500) =>
    api
      .get<{ items: PipelineEvent[]; last_id: number }>(`/admin/pipeline/runs/${id}/events`, {
        params: { after_id: afterId, limit },
      })
      .then((r) => r.data),
  enqueueRun: (body: RunRequest) => api.post<RunSummary>('/admin/pipeline/runs', body).then((r) => r.data),
  enqueuePromo: (airlines: string[] = []) =>
    api.post<RunSummary>('/admin/pipeline/runs/promo', { airlines }).then((r) => r.data),
  cancelRun: (id: string) => api.post<RunSummary>(`/admin/pipeline/runs/${id}/cancel`).then((r) => r.data),
  kbReport: () => api.get<KbReport>('/admin/pipeline/report').then((r) => r.data),

  // ── kho tri thức: URL, trace, text tay ──
  kbUrls: (params: Record<string, unknown>) =>
    api.get<Page<KbUrlRow>>('/admin/kb/urls', { params: clean(params) }).then((r) => r.data),
  kbUrl: (id: number) => api.get<UrlTrace>(`/admin/kb/urls/${id}`).then((r) => r.data),
  reviewQueue: () =>
    api.get<{ groups: ReviewGroup[]; total: number }>('/admin/kb/review-queue').then((r) => r.data),
  addKbUrls: (body: { airline_code: string; urls: string[]; category: string }) =>
    api.post<{ added: number; skipped: number; ids: number[] }>('/admin/kb/urls', body).then((r) => r.data),
  patchKbUrl: (id: number, body: { is_active?: boolean; category?: string }) =>
    api
      .patch<{ id: number; is_active: boolean; category: string; qdrant_synced: boolean | null; note: string | null }>(
        `/admin/kb/urls/${id}`,
        body,
      )
      .then((r) => r.data),
  rerunKbUrl: (id: number, fromStage: RerunStage) =>
    api.post<RunSummary>(`/admin/kb/urls/${id}/rerun`, { from_stage: fromStage }).then((r) => r.data),
  approveReview: (id: number) => api.post<RunSummary>(`/admin/kb/urls/${id}/approve-review`).then((r) => r.data),
  putManualText: (id: number, text: string) =>
    api
      .put<{ id: number; status: string; locked: boolean; text_len: number }>(`/admin/kb/urls/${id}/manual-text`, { text })
      .then((r) => r.data),
  unlockKbUrl: (id: number) => api.post<{ id: number; locked: boolean }>(`/admin/kb/urls/${id}/unlock`).then((r) => r.data),

  // ── khuyến mãi ──
  promotions: (params: { airline?: string; state?: PromoState; q?: string } = {}) =>
    api.get<{ items: Promotion[]; total: number }>('/admin/promotions', { params: clean(params) }).then((r) => r.data),
  promotion: (id: number) => api.get<Promotion>(`/admin/promotions/${id}`).then((r) => r.data),
  patchPromotion: (id: number, body: PromotionPatch) =>
    api.patch<PromotionPatchResult>(`/admin/promotions/${id}`, body).then((r) => r.data),
  setPromotionHidden: (id: number, hidden: boolean) =>
    api
      .post<{ id: number; hidden: boolean; qdrant_synced: boolean }>(`/admin/promotions/${id}/${hidden ? 'hide' : 'unhide'}`)
      .then((r) => r.data),

  // ── thử truy vấn (chạy lõi truy xuất của chatbot) ──
  playgroundSearch: (body: PlaygroundRequest) =>
    api.post<PlaygroundResult>('/admin/playground/search', body).then((r) => r.data),
  createEvalCase: (body: {
    question: string;
    airline?: string | null;
    category?: string | null;
    expected_urls: string[];
    reference_answer?: string | null;
  }) => api.post<{ id: string; source: string }>('/admin/playground/eval-cases', body).then((r) => r.data),

  // ── feedback của người dùng ──
  /** rating: -1 = 👎, 1 = 👍, 0 = cả hai */
  feedback: (params: { rating?: number; airline?: string; date_from?: string; date_to?: string; page?: number; size?: number }) =>
    api.get<Page<FeedbackRow>>('/admin/feedback', { params: clean(params) }).then((r) => r.data),
  feedbackToEval: (id: string, body: ToEvalRequest) =>
    api
      .post<{ type: string; eval_case_id?: string; case_id?: string; file?: string }>(`/admin/feedback/${id}/to-eval`, body)
      .then((r) => r.data),
};

/** Lỗi 409 "đang có run khác" của hàng đợi pipeline → thông tin run đang chiếm (để hiện link); không phải → null. */
export const runConflictOf = (e: unknown): RunConflict | null => {
  const response = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const detail = response?.data?.detail as Partial<RunConflict> | undefined;
  if (response?.status !== 409 || !detail || typeof detail !== 'object' || !detail.run_id) return null;
  return detail as RunConflict;
};

/** Thông báo lỗi dễ đọc từ lỗi axios (FastAPI trả `detail`). */
export const errorText = (e: unknown): string => {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((d) => d?.msg).join('; ');
  if (detail && typeof detail === 'object' && 'message' in detail) return String((detail as { message: unknown }).message);
  return 'Có lỗi xảy ra, vui lòng thử lại.';
};