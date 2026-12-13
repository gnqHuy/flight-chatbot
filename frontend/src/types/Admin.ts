/** Kiểu dữ liệu của API admin. */
export type Kpi = { value: number | null; previous: number | null; sparkline: number[] | null };

export interface Overview {
  period: { from: string; to: string; days: number };
  kpis: Record<
    'turns' | 'conversations' | 'active_users' | 'answered_rate' | 'p95_latency_ms' | 'cost_usd' | 'satisfaction',
    Kpi
  >;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  size: number;
}

export interface AdminConversationRow {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  user_email: string | null;
  messages: number;
  turns: number;
  has_error: boolean;
  has_not_found: boolean;
  downs: number;
  max_latency_ms: number | null;
  cost_usd: number;
  main_intent: string | null;
  airlines: string[];
}

export interface AdminMessage {
  id: string;
  role: string;
  content: string;
  action: unknown;
  created_at: string;
  turn_id: string | null;
  outcome: 'ok' | 'not_found' | 'error' | null;
  latency_ms: number | null;
  cost_usd: number | null;
  intents: string[] | null;
  feedback_rating: number | null;
  feedback_comment: string | null;
}

export interface AdminConversationDetail {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  is_active: boolean;
  user_email: string | null;
  user_id: string | null;
  messages: AdminMessage[];
  revealed: boolean;
}

export interface NodeSpan {
  node: string;
  start_ms: number;
  end_ms: number;
  error?: string;
}

export interface RetrievedChunk {
  node: string;
  chunk_id?: string;
  airline?: string | null;
  /** tiêu đề trang nguồn — chỉ có ở lượt ghi sau 11/12/2026 */
  title?: string | null;
  section?: string | null;
  url?: string | null;
  category?: string | null;
  dense?: number | null;
  rerank?: number | null;
  used?: boolean;
}

/** Payload 1 chunk đọc từ Qdrant (GET /admin/kb/chunks/{id}) — bản hiện tại trong kho, không phải lúc chat. */
export interface KbChunkDetail {
  chunk_id: string;
  collection: string;
  payload: Record<string, unknown>;
}

export interface TurnDetail {
  id: string;
  message_id: string | null;
  conversation_id: string;
  user_id: string | null;
  created_at: string;
  user_message: string;
  response_text: string;
  intents: string[];
  airlines: string[];
  filters_before: Record<string, unknown>;
  filters_after: Record<string, unknown>;
  node_spans: NodeSpan[];
  retrieved: RetrievedChunk[];
  final_context: string;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  latency_ms: number;
  outcome: 'ok' | 'not_found' | 'error';
  error: string | null;
  feedback: { rating: number; comment: string | null; created_at: string } | null;
  revealed: boolean;
  prev_turn_id: string | null;
  next_turn_id: string | null;
}

export interface ReplayResult {
  original: { response_text: string; outcome: string; latency_ms: number; cost_usd: number; intents: string[] };
  replay: {
    response_text: string;
    outcome: string;
    latency_ms: number;
    tokens_in: number;
    tokens_out: number;
    cost_usd: number;
    intents: string[];
    node_spans: NodeSpan[];
    retrieved: RetrievedChunk[];
    error: string | null;
  };
  replays_left_today: number | null;
}

export interface AdminUserRow {
  id: string;
  email: string;
  full_name: string | null;
  role: 'user' | 'admin';
  is_active: boolean;
  created_at: string;
  conversations: number;
  turns: number;
  last_active_at: string | null;
}

export interface AuditRow {
  id: string;
  action: string;
  target: string | null;
  detail: Record<string, unknown>;
  created_at: string;
  user_email: string | null;
}

export interface Airline {
  id: number;
  code: string;
  name: string;
  website_url: string;
  logo_url?: string | null;
  hotline?: string | null;
  description?: string | null;
  pros: string[];
  cons: string[];
  baggage_basic_info?: string | null;
}

// ── Pipeline (chạy nền) — backend: api/routes/admin/pipeline.py ──────────────────────────────────────────────

/** queued → running → completed | failed | cancelled (Ctrl+C ở terminal: interrupted) */
export type RunStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
export type PipelineStage = 'import' | 'fetch' | 'extract' | 'format' | 'chunk' | 'index';

export interface RunParams {
  kind: 'stages' | 'promo';
  stages: PipelineStage[];
  airlines: string[];
  categories: string[] | null;
  url_ids: number[] | null;
  force: boolean;
  include_review: boolean;
  source: 'admin' | 'cli';
}

export interface RunProgress {
  stage: string;
  done: number;
  total: number | null;
}

export interface RunSummary {
  id: string;
  pipeline_type: string;
  status: RunStatus;
  params: RunParams | null;
  progress: RunProgress | null;
  cancel_requested: boolean;
  queued_at: string | null;
  started_at: string;
  finished_at: string | null;
  heartbeat_at: string | null;
  requested_by: string | null;
  /** chỉ có ở response xếp run: backend có tự bật worker không (data_pipeline/worker_launcher) */
  worker?: WorkerLaunch;
}

/** Kết quả tự bật worker sau khi xếp run */
export interface WorkerLaunch {
  started: boolean;
  reason: string;
}

/** Dòng bảng lịch sử (GET /runs) */
export interface RunRow extends RunSummary {
  llm_tokens_used: number;
  requester_email: string | null;
}

export interface RunDetail extends RunSummary {
  stage_stats: Record<string, Record<string, number | Record<string, unknown>>>;
  llm_tokens_used: number;
  llm_cost_usd: number;
  urls_crawled: number;
  urls_ingested: number;
  error_message: string | null;
  requester: { id: string; email: string } | null;
}

export type EventLevel = 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL';

export interface PipelineEvent {
  id: number;
  ts: string;
  level: EventLevel;
  stage: string | null;
  message: string;
  data: { traceback?: string } | null;
}

/** GET /admin/pipeline/settings — khoá chạy lại pipeline kho tri thức (.env PIPELINE_KB_RERUN_ENABLED). */
export interface PipelineSettings {
  kb_rerun_enabled: boolean;
  /** category URL khuyến mãi — vẫn chạy lại / sửa được khi khoá */
  promotion_category: string;
}

export interface WorkerStatus {
  alive: boolean;
  last_heartbeat: string | null;
  worker_id: string | null;
  current_run: RunSummary | null;
}

export interface RunRequest {
  stages: PipelineStage[];
  airlines: string[];
  categories: string[];
  url_ids?: number[];
  force: boolean;
  include_review: boolean;
}

/** detail của lỗi 409 khi đang có run khác */
export interface RunConflict {
  message: string;
  run_id: string;
  status: RunStatus;
}

export interface KbReport {
  rows: { category: string; status: string | null; skip_reason: string | null; count: number }[];
  n_chunks: number;
  n_indexed: number;
  tokens: number;
  needs_review: { url: string; validation: Record<string, unknown> | null }[];
  errors: { url: string; stage: string | null; message: string | null }[];
}

// ── Kho tri thức — backend: api/routes/admin/kb.py ───────────────────────────────────────────────────────────

export interface KbUrlRow {
  id: number;
  url: string;
  title: string | null;
  airline: string;
  category: string;
  kind: string;
  is_active: boolean;
  status: string | null;
  skip_reason: string | null;
  error_stage: string | null;
  text_len: number | null;
  n_chunks: number;
  locked: boolean;
  updated_at: string;
}

export interface ReviewGroup {
  reason: string;
  count: number;
  items: KbUrlRow[];
}

export interface KbChunkRow {
  id: string;
  chunk_index: number;
  section_path: string | null;
  text: string;
  embed_text: string;
  valid_until: string | null;
  hidden: boolean;
  indexed_at: string | null;
}

export interface UrlTrace {
  url: { id: number; url: string; title: string | null; category: string; kind: string; is_active: boolean; airline: string | null };
  staging: (Record<string, unknown> & { status: string; locked: boolean; skip_reason: string | null }) | null;
  raw_html: { source_url: string; path: string | null; html: string | null; size: number; truncated: boolean; error: string | null };
  extracted_text: string | null;
  formatted: Record<string, unknown> | null;
  review: {
    issues: string[];
    saved_issues: string[] | null;
    prompt: string | null;
    src_len: number;
    out_len: number;
    length_ratio: number | null;
    is_substantive: boolean | null;
    lost_lines: string[];
  } | null;
  chunks: KbChunkRow[];
  promotion: Record<string, unknown> | null;
  events: { id: number; run_id: string; ts: string; level: EventLevel; stage: string | null; message: string }[];
}

export type RerunStage = 'fetch' | 'extract' | 'format' | 'chunk';

// ── Khuyến mãi — backend: api/routes/admin/promotions.py ─────────────────────────────────────────────────────

export type PromoState = 'active' | 'upcoming' | 'expired' | 'no_date';
export interface PromoRoute {
  from: string | null;
  to: string | null;
}

export interface Promotion {
  id: number;
  airline: string;
  url_id: number;
  url: string;
  promo_name: string;
  promo_code: string | null;
  discount_text: string | null;
  booking_start_date: string | null;
  booking_end_date: string | null;
  travel_start_date: string | null;
  travel_end_date: string | null;
  scope: 'domestic' | 'international' | 'both' | 'unknown';
  routes: PromoRoute[];
  markets: string[];
  fare_classes: string[];
  description: string;
  conditions: string;
  state: PromoState;
  hidden: boolean;
  manual_overrides: Record<string, unknown>;
  edited_at: string | null;
  edited_by: string | null;
  updated_at: string;
}

/** Trường admin sửa được (PATCH chỉ gửi trường đã đổi) */
export type PromotionPatch = Partial<
  Pick<
    Promotion,
    | 'promo_name'
    | 'promo_code'
    | 'discount_text'
    | 'booking_start_date'
    | 'booking_end_date'
    | 'travel_start_date'
    | 'travel_end_date'
    | 'routes'
    | 'scope'
    | 'conditions'
  >
>;

export interface PromotionPatchResult extends Promotion {
  qdrant_synced: boolean | null;
  rerun: { queued: boolean; run_id?: string; reason?: string; active_run_id?: string; worker?: WorkerLaunch };
}

// ── Thử truy vấn (playground) — backend: api/routes/admin/playground.py ──────────────────────────────────────

export type PlaygroundScope = 'auto' | 'none' | 'domestic' | 'international';

export interface PlaygroundCandidate {
  chunk_id: string;
  airline: string | null;
  category: string | null;
  url: string | null;
  title: string | null;
  section: string | null;
  text: string;
  parent_text: string | null;
  url_id: number | null;
  hybrid: number;
  /** luồng khuyến mãi không rerank → null */
  rerank: number | null;
  used: boolean;
}

export interface PlaygroundAnswer {
  text: string;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  model: string;
  latency_ms: number;
}

export interface PlaygroundResult {
  query: string;
  categories: string[];
  airlines: string[];
  scope: string | null;
  status: 'ok' | 'not_found' | 'error';
  context: string;
  retrieval_ms: number;
  candidates: PlaygroundCandidate[];
  answer: PlaygroundAnswer | null;
}

export interface PlaygroundRequest {
  query: string;
  airlines: string[];
  categories: string[];
  scope: PlaygroundScope;
  top_k?: number;
  with_answer: boolean;
}

// ── Feedback — backend: api/routes/admin/feedback.py ─────────────────────────────────────────────────────────

export interface IntentTask {
  intent: string;
  query_context?: string;
  entities?: Record<string, unknown>;
}

export interface FeedbackRow {
  id: string;
  rating: number;
  comment: string | null;
  created_at: string;
  user_email: string | null;
  message_id: string;
  turn_id: string | null;
  conversation_id: string | null;
  question: string | null;
  answer: string | null;
  intents: string[];
  airlines: string[];
  outcome: 'ok' | 'not_found' | 'error' | null;
  retrieved_urls: string[];
  intent_template: { tasks: IntentTask[] } | null;
  converted: { intent: boolean };
}

export type ToEvalRequest = { type: 'intent'; expected_extraction: { tasks: IntentTask[] } };
