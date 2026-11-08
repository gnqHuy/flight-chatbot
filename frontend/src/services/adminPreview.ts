/**
 * CHẾ ĐỘ XEM TRƯỚC trang admin — chỉ để xem giao diện khi backend chưa có API /admin/*.
 *
 * Bật:  NEXT_PUBLIC_ADMIN_PREVIEW=1 trong .env.local  →  restart `npm run dev`
 * Tắt:  xóa dòng đó (hoặc đặt = 0). KHÔNG bật trên môi trường thật: trang admin sẽ mở cho mọi người.
 *
 * Mọi request admin được trả từ /public/admin-preview.json (dữ liệu seed giả), không gọi backend.
 * Thêm / sửa / xóa chỉ thay đổi trong bộ nhớ trình duyệt, F5 là về như cũ.
 */
import axios, { AxiosAdapter, AxiosError, AxiosResponse, InternalAxiosRequestConfig } from 'axios';

export const ADMIN_PREVIEW = process.env.NEXT_PUBLIC_ADMIN_PREVIEW === '1';

/* eslint-disable @typescript-eslint/no-explicit-any */
type Fixtures = Record<string, any>;
let fixtures: Promise<Fixtures> | null = null;
const load = () => (fixtures ??= fetch('/admin-preview.json').then((r) => r.json()));

const KEY_PARAMS = ['metric', 'granularity', 'dimension'];
const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v));

function respond(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: 'OK', headers: {}, config, request: {} };
}

function notFound(config: InternalAxiosRequestConfig): never {
  const res = respond(config, { detail: 'Không có trong dữ liệu xem trước' }, 404);
  throw new AxiosError('Not found (preview)', 'ERR_BAD_REQUEST', config, {}, res);
}

function filterConversations(page: any, p: Record<string, any>) {
  let items: any[] = page.items;
  if (p.outcome === 'error') items = items.filter((c) => c.has_error);
  if (p.outcome === 'not_found') items = items.filter((c) => c.has_not_found);
  if (p.feedback === 'down') items = items.filter((c) => c.downs > 0);
  if (p.min_latency_ms) items = items.filter((c) => (c.max_latency_ms || 0) > Number(p.min_latency_ms));
  if (p.intent) items = items.filter((c) => c.main_intent === p.intent);
  if (p.airline) items = items.filter((c) => (c.airlines || []).includes(p.airline));
  if (p.q) {
    const q = String(p.q).toLowerCase();
    items = items.filter((c) => `${c.title} ${c.user_email}`.toLowerCase().includes(q));
  }
  return { ...page, items, total: items.length, page: 1 };
}

const firstWithPrefix = (fx: Fixtures, prefix: string) =>
  Object.entries(fx).find(([k]) => k.startsWith(prefix))?.[1];

const adapter: AxiosAdapter = async (config) => {
  const fx = await load();
  await new Promise((r) => setTimeout(r, 120)); // giả độ trễ mạng cho giống thật
  const url = '/' + (config.url || '').replace(/^\/+/, '');
  const method = (config.method || 'get').toLowerCase();
  const params: Record<string, any> = config.params || {};
  const body = typeof config.data === 'string' && config.data ? JSON.parse(config.data) : config.data || {};

  if (method === 'get') {
    const q = KEY_PARAMS.filter((k) => params[k] != null).map((k) => `${k}=${params[k]}`).join('&');
    let data = fx[q ? `${url}?${q}` : url];
    if (url === '/admin/conversations') data = filterConversations(data, params);
    if (data === undefined && url.startsWith('/admin/conversations/')) data = firstWithPrefix(fx, '/admin/conversations/');
    if (data === undefined && url.startsWith('/admin/turns/')) data = firstWithPrefix(fx, '/admin/turns/');
    if (data === undefined) notFound(config);
    return respond(config, clone(data));
  }

  // ── replay: giả lập "chạy lại" từ chính trace gốc ──────────────────────────
  const replay = url.match(/^\/admin\/turns\/([^/]+)\/replay$/);
  if (method === 'post' && replay) {
    const t = fx[`/admin/turns/${replay[1]}`] || firstWithPrefix(fx, '/admin/turns/');
    fx.__replaysLeft = (fx.__replaysLeft ?? 50) - 1;
    return respond(config, {
      original: { response_text: t.response_text, outcome: t.outcome, latency_ms: t.latency_ms, cost_usd: t.cost_usd, intents: t.intents },
      replay: {
        response_text: `${t.response_text}\n\n(Bản chạy lại – dữ liệu xem trước)`,
        outcome: t.outcome === 'error' ? 'answered' : t.outcome,
        latency_ms: Math.round((t.latency_ms || 1000) * 0.8),
        tokens_in: t.tokens_in, tokens_out: t.tokens_out, cost_usd: t.cost_usd, intents: t.intents,
        node_spans: t.node_spans, retrieved: t.retrieved, error: null,
      },
      replays_left_today: fx.__replaysLeft,
    });
  }

  // ── hãng bay ───────────────────────────────────────────────────────────────
  const airlines: any[] = fx['/admin/airlines'];
  const airlineId = Number(url.match(/^\/admin\/airlines\/(\d+)$/)?.[1]);
  if (method === 'post' && url === '/admin/airlines') {
    const a = { ...body, id: Math.max(0, ...airlines.map((x) => x.id)) + 1, code: String(body.code || '').toUpperCase() };
    airlines.push(a);
    return respond(config, clone(a), 201);
  }
  if (method === 'put' && airlineId) {
    const i = airlines.findIndex((x) => x.id === airlineId);
    if (i < 0) notFound(config);
    airlines[i] = { ...airlines[i], ...body, id: airlineId };
    return respond(config, clone(airlines[i]));
  }
  if (method === 'delete' && airlineId) {
    fx['/admin/airlines'] = airlines.filter((x) => x.id !== airlineId);
    return respond(config, null, 204);
  }

  // ── người dùng ─────────────────────────────────────────────────────────────
  const userId = url.match(/^\/admin\/users\/([^/]+)$/)?.[1];
  if (method === 'patch' && userId) {
    const u = (fx['/admin/users']?.items || []).find((x: any) => x.id === userId);
    if (!u) notFound(config);
    Object.assign(u, body);
    return respond(config, clone(u));
  }

  notFound(config);
};

/** Client giả, dùng thay `api` thật khi bật chế độ xem trước. */
export const previewApi = axios.create({ adapter });

/** User giả cho layout admin khi chưa đăng nhập / chưa có role. */
export const PREVIEW_USER = { id: 'preview', email: 'preview@admin.local', full_name: 'Xem trước', role: 'admin' as const };