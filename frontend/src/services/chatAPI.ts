import { ActiveFilters, ChatMessage } from '@/types/ChatMessage';
import { FlightOffer } from '@/types/FlightOffer';
import api from '@/utils/api';

let activeChatAbortController: AbortController | null = null;

/** Hủy ngay request/stream chat đang chạy (dùng khi người dùng bấm Đăng xuất hoặc đổi phiên). */
export function abortActiveChatRequests() {
  if (activeChatAbortController) {
    activeChatAbortController.abort();
    activeChatAbortController = null;
  }
}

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