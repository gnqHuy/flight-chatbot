/** Các hàm gọi API chat: hội thoại, tin nhắn (thường và stream SSE), form, vé, đánh giá. */
import { ActiveFilters, ChatAction, ChatMessage } from '@/types/ChatMessage';
import { FlightOffer } from '@/types/FlightOffer';
import api from '@/utils/api';
import { createSseParser, SseEvent } from '@/utils/sse';

/** Sự kiện done của …/messages/stream = ChatResponse của endpoint thường (content chuẩn, message_id, ui_actions có id). */
export type ChatStreamDone = Partial<Pick<ChatMessage, 'message_id' | 'role' | 'intent' | 'action' | 'ui_actions'>> & {
  content: string;
};

export type ChatStreamHandlers = {
  /** dòng "Đang tìm vé…", "Đang tra cứu chính sách VN, VJ…", "Đang viết phần Vietjet…" */
  onStatus?: (text: string) => void;
  /** đoạn chữ mới nối vào cuối câu trả lời đang soạn */
  onDelta?: (text: string) => void;
  /** action giao diện node vừa tạo (chưa có id — bản có id nằm trong done) */
  onUiActions?: (actions: ChatAction[]) => void;
};

/** Chưa nhận được phản hồi (lỗi mạng / status khác 2xx) → server CHƯA chạy lượt này, gọi endpoint cũ được. */
export class ChatStreamNotStartedError extends Error {
  /** Lỗi khi không mở được stream. */
  constructor(readonly status?: number) {
    super(status ? `Stream trả HTTP ${status}` : 'Không kết nối được stream');
    this.name = 'ChatStreamNotStartedError';
  }
}

/** Mất kết nối khi đang đọc stream → server VẪN chạy xong và lưu lượt này: tải lại lịch sử, KHÔNG gửi lại. */
export class ChatStreamBrokenError extends Error {
  /** Lỗi khi stream bị ngắt giữa chừng. */
  constructor() {
    super('Mất kết nối giữa chừng');
    this.name = 'ChatStreamBrokenError';
  }
}

/** Server báo lỗi bằng sự kiện error (câu thân thiện, đã đọc được). */
export class ChatStreamServerError extends Error {
  /** Lỗi do server gửi trong stream. */
  constructor(message: string) {
    super(message);
    this.name = 'ChatStreamServerError';
  }
}

let activeChatAbortController: AbortController | null = null;

/** Hủy ngay request/stream chat đang chạy (dùng khi người dùng bấm Đăng xuất hoặc đổi phiên). */
export function abortActiveChatRequests() {
  if (activeChatAbortController) {
    activeChatAbortController.abort();
    activeChatAbortController = null;
  }
}

/** Huỷ yêu cầu chat đang chạy và tạo tín hiệu huỷ mới. */
function nextChatAbortSignal(): AbortSignal {
  if (activeChatAbortController) {
    activeChatAbortController.abort();
  }
  activeChatAbortController = new AbortController();
  return activeChatAbortController.signal;
}

export const chatAPI = {
  getHistory: async (conversationId: string) => {
    const res = await api.get<ChatMessage[]>(`/conversations/${conversationId}/messages`);
    return res.data;
  },

  /** activeFilters: bộ lọc panel vé đang áp (chỉ gửi khi panel đang mở) → backend ghi đè bộ lọc hiển thị trong state */
  sendMessage: async (conversationId: string, content: string, activeFilters?: ActiveFilters | null) => {
    const signal = nextChatAbortSignal();
    const res = await api.post(
      `/conversations/${conversationId}/messages`,
      {
        message: content,
        ...(activeFilters ? { ui_context: { active_filters: activeFilters } } : {}),
      },
      { signal }
    );
    return res.data;
  },

  /** Như sendMessage nhưng đọc câu trả lời dần qua SSE (POST …/messages/stream). Trả nội dung của sự kiện done.
   *  Lỗi: ChatStreamNotStartedError (gọi sendMessage thay được — trừ 404), ChatStreamBrokenError (KHÔNG gửi lại),
   *  ChatStreamServerError, AbortError (bị huỷ: đăng xuất / gửi request khác — chỉ dừng đọc, server vẫn chạy xong). */
  sendMessageStream: async (
    conversationId: string,
    content: string,
    activeFilters: ActiveFilters | null | undefined,
    handlers: ChatStreamHandlers
  ): Promise<ChatStreamDone> => {
    const signal = nextChatAbortSignal();
    const response = await openStream(conversationId, content, activeFilters, signal);
    return readStream(response, handlers);
  },

  /** Gửi form giao diện (chọn sân bay, tuổi trẻ em) → backend tìm vé lại, trả như 1 tin nhắn bot mới. */
  uiSubmit: async (conversationId: string, actionId: string, type: string, values: Record<string, unknown>) => {
    const signal = nextChatAbortSignal();
    const res = await api.post(
      `/conversations/${conversationId}/ui-submit`,
      { action_id: actionId, type, values },
      { signal }
    );
    return res.data;
  },

  createConversation: async (title: string = 'New Chat') => {
    const res = await api.post('/conversations/', null, { params: { title } });
    return res.data;
  },

  /** Hội thoại của khách chưa đăng nhập theo id trình duyệt đã lưu (utils/guestConversations). */
  lookupGuestConversations: async (ids: string[]) => {
    const res = await api.post('/conversations/guest-lookup', { ids });
    return res.data;
  },

  /** Chuyển hội thoại khách (id trên trình duyệt) vào tài khoản vừa đăng nhập. */
  claimGuestConversations: async (ids: string[]) => {
    const res = await api.post<{ claimed: string[] }>('/conversations/claim-guest', { ids });
    return res.data;
  },

  getConversations: async () => {
    const res = await api.get('/conversations/');
    return res.data;
  },

  getCachedFlights: async (searchId: string) => {
    const res = await api.get<{ flights: FlightOffer[] }>(`/flights/cache/${searchId}`);
    return res.data;
  },

  deleteConversation: async (conversationId: string) => {
    const res = await api.delete(`/conversations/${conversationId}`);
    return res.data;
  },

  renameConversation: async (conversationId: string, newTitle: string) => {
    const res = await api.patch(`/conversations/${conversationId}/title`, {
      title: newTitle,
    });
    return res.data;
  },

  saveFlight: async (threadId: string, searchId: string, flightNumber: string) => {
    const res = await api.post(`/flights/save?thread_id=${threadId}&search_id=${searchId}&flight_number=${flightNumber}`);
    return res.data;
  },

  setFeedback: async (conversationId: string, messageId: string, rating: 1 | -1, comment?: string) => {
    await api.put(`/conversations/${conversationId}/messages/${messageId}/feedback`, { rating, comment });
  },

  clearFeedback: async (conversationId: string, messageId: string) => {
    await api.delete(`/conversations/${conversationId}/messages/${messageId}/feedback`);
  },

  getSavedFlights: async (threadId: string) => {
    const res = await api.get<{ flights: FlightOffer[] }>(`/flights/saved/${threadId}`);
    return res.data;
  },

  clearSavedFlights: async (threadId: string) => {
    const res = await api.delete(`/flights/saved/${threadId}`);
    return res.data;
  },
};
/** Header Authorization từ token đã lưu. */
function authHeaders(): Record<string, string> {
  const token = typeof window !== 'undefined' ? localStorage.getItem('accessToken') : null;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Mở stream SSE gửi tin nhắn. */
async function openStream(
  conversationId: string,
  content: string,
  activeFilters: ActiveFilters | null | undefined,
  signal: AbortSignal
): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${api.defaults.baseURL}/conversations/${conversationId}/messages/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...authHeaders() },
      body: JSON.stringify({
        message: content,
        ...(activeFilters ? { ui_context: { active_filters: activeFilters } } : {}),
      }),
      signal,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new ChatStreamNotStartedError();
  }
  if (!response.ok || !response.body) throw new ChatStreamNotStartedError(response.status);
  return response;
}

/** Đọc stream SSE, gọi handler theo sự kiện, trả kết quả cuối. */
async function readStream(response: Response, handlers: ChatStreamHandlers): Promise<ChatStreamDone> {
  let done: ChatStreamDone | null = null;
  let serverError: string | null = null;
  const parse = createSseParser((event: SseEvent) => {
    const data = JSON.parse(event.data);
    if (event.event === 'status') handlers.onStatus?.(data.text);
    else if (event.event === 'delta') handlers.onDelta?.(data.text);
    else if (event.event === 'ui_actions') handlers.onUiActions?.(data.ui_actions || []);
    else if (event.event === 'done') done = data;
    else if (event.event === 'error') serverError = data.message;
  });
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  try {
    while (true) {
      const { value, done: finished } = await reader.read();
      if (finished) break;
      parse(value);
    }
  } catch (error) {
    if ((error as Error)?.name === 'AbortError') throw error;
    throw new ChatStreamBrokenError();
  }
  if (serverError) throw new ChatStreamServerError(serverError);
  if (!done) throw new ChatStreamBrokenError();
  return done;
}
