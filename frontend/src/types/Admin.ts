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
  section?: string | null;
  url?: string | null;
  dense?: number | null;
  rerank?: number | null;
  used?: boolean;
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
