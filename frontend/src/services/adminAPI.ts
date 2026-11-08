import realApi from '@/utils/api';
import { ADMIN_PREVIEW, previewApi } from '@/services/adminPreview';
import type {
  AdminConversationDetail,
  AdminConversationRow,
  AdminUserRow,
  Airline,
  AuditRow,
  Overview,
  Page,
  ReplayResult,
  TurnDetail,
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
};

/** Thông báo lỗi dễ đọc từ lỗi axios (FastAPI trả `detail`). */
export const errorText = (e: unknown): string => {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((d) => d?.msg).join('; ');
  return 'Có lỗi xảy ra, vui lòng thử lại.';
};