'use client';
/** Cửa sổ chat: gửi tin nhắn (stream), hiển thị câu trả lời, action giao diện và form. */

import {
  chatAPI,
  ChatStreamBrokenError,
  ChatStreamNotStartedError,
  ChatStreamServerError,
} from '@/services/chatAPI';
import { ActiveFilters, ChatAction, ChatMessage, actionsOf } from '@/types/ChatMessage';
import { Role } from '@/types/enums/Role';
import { useState, useRef, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import MessageItem from './MessageItem';
import ActionRenderer from './ActionRenderer';
import { AlertCircle, ArrowRight, FileText, Luggage, Plane, RotateCcw, Sparkles, Tag } from 'lucide-react';
import { useAuth, AUTH_RESET_EVENT, NEW_CHAT_EVENT, CONVERSATION_CREATED_EVENT } from '@/context/AuthContext';
import { notify } from '@/lib/notify';
import { useSmoothText } from '@/hooks/useSmoothText';

// đang cách đáy khung chat ≤ mức này → coi là "đang theo dõi", chữ mới tới thì tự cuộn xuống; khách cuộn lên đọc lại
// thì không kéo họ xuống
const STICK_TO_BOTTOM_PX = 120;

type Props = {
  isWorkspaceOpen?: boolean;
  conversationId?: string;
  onConversationCreated?: (newConversationId: string) => void;
  onInvalidConversation?: () => void;
  onActionDetected?: (action: any) => void;
  externalInputTrigger?: string;
  /** bộ lọc panel vé đang áp (null = panel không mở) — gửi kèm mỗi tin nhắn để backend đồng bộ state */
  activeFilters?: ActiveFilters | null;
};

/** Action cần dựng lại panel vé khi tải lịch sử (danh sách vé, bộ lọc, dải ưu đãi) — phát lại theo đúng thứ tự. */
const PANEL_ACTION_TYPES = ['flight_list', 'apply_filters', 'show_promo_card'];

/** Phản hồi của POST …/messages, …/ui-submit, …/resume (backend ChatResponse). */
type ChatReply = Partial<Pick<ChatMessage, 'message_id' | 'role' | 'intent' | 'action' | 'ui_actions' | 'created_at'>> & {
  content: string;
};

/** Phản hồi chat → tin nhắn bot hiển thị. */
function toBotMessage(conversationId: string, data: ChatReply): ChatMessage {
  return {
    conversation_id: conversationId,
    message_id: data.message_id || (Date.now() + 1).toString(),
    content: data.content,
    role: data.role || Role.ASSISTANT,
    intent: data.intent || '',
    action: data.action || null,
    ui_actions: data.ui_actions || null,
    created_at: data.created_at || new Date().toISOString(),
  };
}

/** Câu trả lời đang stream (…/messages/stream): chữ nháp + dòng trạng thái. Sự kiện done thay bằng tin nhắn chuẩn. */
type StreamDraft = { text: string; status: string };

/** Mất kết nối giữa chừng: server vẫn chạy xong và lưu → chờ rồi tải lại lịch sử (lượt dài → thử lại vài lần). */
const RELOAD_AFTER_DISCONNECT_MS = 3000;
const RELOAD_MAX_ATTEMPTS = 10;
const DISCONNECT_NOTICE = 'Mất kết nối, đang tải lại…';

/** Khoá so action áp sớm (sự kiện ui_actions, chưa có id) với bản trong done (có id) → không áp panel vé 2 lần. */
function actionKey(action: ChatAction): string {
  return `${String(action.type)}|${JSON.stringify(action.payload)}`;
}

/** Lịch sử trả `id`, không có `message_id` → chuẩn hoá để key và nút 👍/👎 dùng đúng id thật. */
function normalizeHistory(raw: ChatMessage[]): ChatMessage[] {
  return raw.map((m) => ({ ...m, message_id: m.message_id || m.id || '' }));
}

/** Đánh dấu form đã gửi trong danh sách tin nhắn (khoá form, hiện lựa chọn) mà không cần tải lại lịch sử. */
function markSubmitted(messages: ChatMessage[], actionId: string, values: Record<string, unknown>): ChatMessage[] {
  const mark = (action: ChatAction | null) => (action && action.id === actionId ? { ...action, submitted: true, values } : action);
  return messages.map((message) => ({
    ...message,
    action: mark(message.action),
    ui_actions: message.ui_actions ? message.ui_actions.map((action) => mark(action)!) : message.ui_actions,
  }));
}

const SUGGESTION_CARDS = [
  {
    title: 'Tìm vé chuyến bay',
    prompt: 'Tìm vé máy bay Hà Nội đi Đà Nẵng vào ngày mai',
    icon: Plane,
    tone: 'teal' as const,
  },
  {
    title: 'So sánh giá vé khứ hồi',
    prompt: 'So sánh giá vé khứ hồi TP.HCM – Hà Nội cuối tuần này',
    icon: Luggage,
    tone: 'primary' as const,
  },
  {
    title: 'Tra cứu chính sách & hành lý',
    prompt: 'Chính sách hoàn, đổi vé và hành lý của Vietnam Airlines',
    icon: FileText,
    tone: 'teal' as const,
  },
  {
    title: 'Săn ưu đãi & khuyến mãi',
    prompt: 'Có khuyến mãi vé máy bay nào đang áp dụng không?',
    icon: Tag,
    tone: 'primary' as const,
  },
];

/** Tên gọi ngắn để chào: từ cuối của họ tên, không có thì phần trước @ của email. */
function extractShortName(fullName?: string | null, email?: string | null): string | null {
  if (fullName && fullName.trim()) {
    const parts = fullName.trim().split(/\s+/);
    return parts[parts.length - 1];
  }
  if (email && email.includes('@')) {
    return email.split('@')[0];
  }
  return null;
}

/** Tải lịch sử, gửi tin nhắn / form, nhận stream và báo action cho bố cục. */
const ChatWindow = ({
  isWorkspaceOpen,
  conversationId,
  onConversationCreated,
  onInvalidConversation,
  onActionDetected,
  externalInputTrigger,
  activeFilters,
}: Props) => {
  const router = useRouter();
  const { user, isLoading: authLoading, sessionEpoch } = useAuth();

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [sendError, setSendError] = useState<{ text: string; lastInput?: string } | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [draft, setDraft] = useState<StreamDraft | null>(null);
  const [connectionNotice, setConnectionNotice] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottomRef = useRef(true);
  // chữ nháp hiện dần (backend gửi theo từng đoạn → hiện cả cục trông "cứng")
  const smoothDraft = useSmoothText(draft ? draft.text : null);
  // Ghi nhận ID cuộc trò chuyện vừa được tạo trực tiếp trong phiên chat hiện tại để không cần fetch lại lịch sử trống
  const newlyCreatedIdRef = useRef<string | null>(null);
  // tăng mỗi lần reset phiên / cuộc trò chuyện mới → lần tải lại sau mất kết nối của phiên cũ tự bỏ, không ghi đè
  const reloadTokenRef = useRef(0);

  /** Phát lại action của panel vé theo thứ tự: flight_list mới reset panel, apply_filters / dải ưu đãi áp sau
   *  → panel về đúng trạng thái cuối (danh sách vé mới nhất + bộ lọc + ưu đãi của lượt tìm đó). */
  const replayPanelActions = useCallback(
    (history: ChatMessage[]) => {
      if (!onActionDetected) return;
      history
        .flatMap((msg) => actionsOf(msg))
        .filter((action) => PANEL_ACTION_TYPES.includes(String(action.type)))
        .forEach((action) => onActionDetected(action));
    },
    [onActionDetected]
  );

  useEffect(() => {
    stickToBottomRef.current = true;
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isSending, connectionNotice]);

  // chữ nháp lớn dần mỗi khung hình: cuộn tức thì (cuộn "smooth" liên tục chồng nhau → giật), chỉ khi khách đang ở đáy
  useEffect(() => {
    const container = scrollRef.current;
    if (!smoothDraft.text || !container || !stickToBottomRef.current) return;
    container.scrollTop = container.scrollHeight;
  }, [smoothDraft.text]);

  const handleScroll = () => {
    const container = scrollRef.current;
    if (!container) return;
    const distanceToBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
    stickToBottomRef.current = distanceToBottom <= STICK_TO_BOTTOM_PX;
  };

  // Xóa sạch tin nhắn khi có sự kiện đăng xuất / reset phiên / bấm "Cuộc trò chuyện mới"
  useEffect(() => {
    const handleReset = () => {
      newlyCreatedIdRef.current = null;
      reloadTokenRef.current += 1;
      setMessages([]);
      setInput('');
      setHistoryError('');
      setSendError(null);
      setIsSending(false);
      setIsLoadingHistory(false);
      setDraft(null);
      setConnectionNotice(null);
    };
    window.addEventListener(AUTH_RESET_EVENT, handleReset);
    window.addEventListener(NEW_CHAT_EVENT, handleReset);
    return () => {
      window.removeEventListener(AUTH_RESET_EVENT, handleReset);
      window.removeEventListener(NEW_CHAT_EVENT, handleReset);
    };
  }, []);

  const fetchHistory = useCallback(async () => {
    if (authLoading) return;
    if (!conversationId) {
      setMessages([]);
      setHistoryError('');
      setIsLoadingHistory(false);
      return;
    }

    // Nếu conversationId vừa được tạo ngay khi gửi tin nhắn đầu tiên thì giữ nguyên state tin nhắn đang chạy
    if (newlyCreatedIdRef.current === conversationId) {
      return;
    }

    try {
      setIsLoadingHistory(true);
      setHistoryError('');
      const history = normalizeHistory(await chatAPI.getHistory(conversationId));
      setMessages(history);
      replayPanelActions(history);
    } catch (error: any) {
      const status = error?.response?.status;
      // Bảo vệ khi truy cập URL /chat/[old_id] của tài khoản cũ hoặc hội thoại không tồn tại / không thuộc quyền sở hữu
      if (status === 401 || status === 403 || status === 404) {
        setMessages([]);
        setHistoryError('');
        if (onInvalidConversation) {
          onInvalidConversation();
        } else {
          router.replace('/chat');
        }
        return;
      }
      console.error(error);
      setHistoryError('Không tải được lịch sử cuộc trò chuyện. Vui lòng kiểm tra kết nối mạng.');
      notify.error('Không tải được lịch sử cuộc trò chuyện', {
        id: 'chat-history-error',
        description: 'Vui lòng kiểm tra kết nối mạng và thử lại.',
      });
    } finally {
      setIsLoadingHistory(false);
    }
  }, [authLoading, conversationId, user?.id, sessionEpoch, replayPanelActions, onInvalidConversation, router]);

  useEffect(() => {
    fetchHistory();
  }, [fetchHistory]);

  useEffect(() => {
    if (externalInputTrigger) {
      handleSend(externalInputTrigger);
    }
  }, [externalInputTrigger]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleSend = async (messageText?: string) => {
    const textToSend = typeof messageText === 'string' ? messageText : input;
    if (!textToSend.trim() || isSending) return;

    setInput('');
    setSendError(null);
    setIsSending(true);

    let targetConvoId = conversationId;
    // mất kết nối giữa chừng → reloadAfterDisconnect tự tắt isSending khi tải lại xong (chặn gửi lượt mới trong lúc
    // server còn đang chạy lượt cũ của cùng hội thoại)
    let reloading = false;

    try {
      // Nếu đang ở /chat (chưa có conversationId), tự động khởi tạo hội thoại mới cho cả Guest hoặc User đã đăng nhập
      if (!targetConvoId) {
        const titlePreview = textToSend.trim().slice(0, 60) || 'Cuộc trò chuyện mới';
        let resolvedTitle = titlePreview;
        try {
          const created = await chatAPI.createConversation(titlePreview);
          targetConvoId = created.id;
          if (created.title && created.title !== 'New Chat') {
            resolvedTitle = created.title;
          }
        } catch {
          // Fallback sinh UUID hợp lệ nếu endpoint createConversation trả lỗi
          targetConvoId =
            typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
              ? crypto.randomUUID()
              : '00000000-0000-4000-8000-' + Date.now().toString().padStart(12, '0').slice(-12);
        }

        newlyCreatedIdRef.current = targetConvoId!;
        onConversationCreated?.(targetConvoId!);

        // Đưa ngay cuộc trò chuyện mới lên vị trí đầu tiên của Sidebar & highlight tức thì
        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent(CONVERSATION_CREATED_EVENT, {
              detail: {
                id: targetConvoId,
                title: resolvedTitle,
                created_at: new Date().toISOString(),
                updated_at: new Date().toISOString(),
              },
            })
          );
        }

        // Chuyển URL sang /chat/[new_id] ngay lập tức (nhờ src/app/chat/layout.tsx giữ instance nên ChatWindow không bị unmount)
        router.replace(`/chat/${targetConvoId}`);
      }

      const activeId = targetConvoId!;
      const userMsg: ChatMessage = {
        conversation_id: activeId,
        message_id: Date.now().toString(),
        content: textToSend,
        role: Role.USER,
        intent: '',
        action: null,
        created_at: new Date().toISOString(),
      };

      setMessages((prev) => [...prev, userMsg]);

      reloading = (await sendWithStream(activeId, textToSend)) === 'reloading';
      // Sau khi nhận phản hồi đầu tiên, giải phóng cờ newlyCreatedIdRef để các lần chuyển tab sau fetch bình thường
      if (!reloading && newlyCreatedIdRef.current === activeId) {
        newlyCreatedIdRef.current = null;
      }
    } catch (err: any) {
      // Request / stream bị hủy (Đăng xuất, đổi phiên): chỉ dừng đọc phía client — server vẫn chạy xong và lưu lượt
      // này; dừng êm, không báo lỗi giả, không gửi lại
      if (err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED' || err?.name === 'AbortError') {
        return;
      }
      notify.error('Không gửi được tin nhắn', {
        id: 'chat-send-error',
        description: 'Máy chủ đang bận hoặc mất kết nối mạng. Bạn có thể bấm Gửi lại.',
      });
      setSendError({
        text:
          err instanceof ChatStreamServerError
            ? err.message
            : 'Lỗi kết nối máy chủ khi gửi tin nhắn. Bạn có thể bấm Thử lại.',
        lastInput: textToSend,
      });
      if (targetConvoId) {
        setMessages((prev) => [
          ...prev,
          {
            conversation_id: targetConvoId!,
            message_id: (Date.now() + 2).toString(),
            content: 'Lỗi kết nối server. Vui lòng thử lại.',
            role: Role.ASSISTANT,
            intent: 'error',
            action: null,
            created_at: new Date().toISOString(),
          },
        ]);
      }
    } finally {
      setDraft(null);
      if (!reloading) setIsSending(false);
    }
  };

  /** Gửi qua …/messages/stream. Chưa nhận được phản hồi (lỗi mạng / HTTP khác 2xx, trừ 404) → server chưa chạy lượt
   *  này → gọi endpoint cũ. Đứt giữa chừng → KHÔNG gửi lại (server vẫn chạy xong, gửi lại = lượt trùng), tải lại
   *  lịch sử. Lỗi khác ném ra cho handleSend. */
  const sendWithStream = async (activeId: string, text: string): Promise<'done' | 'reloading'> => {
    const appliedEarly = new Set<string>();
    smoothDraft.reset();
    setDraft({ text: '', status: '' });
    try {
      const data = await chatAPI.sendMessageStream(activeId, text, activeFilters, {
        onStatus: (status) => setDraft((current) => (current ? { ...current, status } : current)),
        // chữ đầu tiên tới → ẩn dòng trạng thái (hiện lại nếu có trạng thái mới, vd "Đang viết phần Vietjet…")
        onDelta: (delta) => setDraft((current) => (current ? { text: current.text + delta, status: '' } : current)),
        // panel vé hiện ngay, trước câu trả lời
        onUiActions: (actions) =>
          actions.forEach((action) => {
            appliedEarly.add(actionKey(action));
            onActionDetected?.(action);
          }),
      });
      const botMsg = toBotMessage(activeId, data);
      // chạy nốt phần chữ còn lại (đoạn cuối backend chỉ gửi lúc xong) rồi mới thay nháp bằng tin nhắn chuẩn → không nhảy
      await smoothDraft.finish(botMsg.content);
      setDraft(null);
      showBotReply(botMsg, appliedEarly);
      return 'done';
    } catch (err) {
      setDraft(null);
      if (err instanceof ChatStreamNotStartedError && err.status !== 404) {
        const data = await chatAPI.sendMessage(activeId, text, activeFilters);
        showBotReply(toBotMessage(activeId, data));
        return 'done';
      }
      if (err instanceof ChatStreamBrokenError) {
        reloadAfterDisconnect(activeId);
        return 'reloading';
      }
      throw err;
    }
  };

  /** Sau RELOAD_AFTER_DISCONNECT_MS tải lại lịch sử; câu trả lời chưa được lưu (lượt còn chạy) → thử lại mỗi
   *  RELOAD_AFTER_DISCONNECT_MS, tối đa RELOAD_MAX_ATTEMPTS lần. */
  const reloadAfterDisconnect = (activeId: string) => {
    const token = reloadTokenRef.current;
    setConnectionNotice(DISCONNECT_NOTICE);
    let attempts = 0;
    const finish = (errorText?: string) => {
      setConnectionNotice(null);
      setIsSending(false);
      if (errorText) setSendError({ text: errorText });
      if (newlyCreatedIdRef.current === activeId) newlyCreatedIdRef.current = null;
    };
    const tryReload = async () => {
      if (token !== reloadTokenRef.current) return;      // đã reset phiên / sang cuộc trò chuyện mới
      attempts += 1;
      let history: ChatMessage[];
      try {
        history = normalizeHistory(await chatAPI.getHistory(activeId));
      } catch {
        if (attempts < RELOAD_MAX_ATTEMPTS) setTimeout(tryReload, RELOAD_AFTER_DISCONNECT_MS);
        else finish('Không tải lại được cuộc trò chuyện. Vui lòng kiểm tra kết nối mạng.');
        return;
      }
      if (token !== reloadTokenRef.current) return;
      const last = history[history.length - 1];
      const answered = !!last && String(last.role).toLowerCase() !== 'user';
      if (!answered && attempts < RELOAD_MAX_ATTEMPTS) {
        setTimeout(tryReload, RELOAD_AFTER_DISCONNECT_MS);
        return;
      }
      setMessages(history);
      replayPanelActions(history);
      finish(answered ? undefined : 'Chưa nhận được câu trả lời. Bạn tải lại trang sau ít phút nhé.');
    };
    setTimeout(tryReload, RELOAD_AFTER_DISCONNECT_MS);
  };

  /** alreadyApplied: action đã áp sớm qua sự kiện ui_actions của stream → không áp lại (panel vé không bị dựng 2 lần);
   *  tin nhắn vẫn giữ ui_actions của done (có id) làm bản cuối. */
  const showBotReply = (botMsg: ChatMessage, alreadyApplied?: Set<string>) => {
    setMessages((prev) => [...prev, botMsg]);
    // theo thứ tự: flight_list mở danh sách vé mới, apply_filters sau đó áp bộ lọc lên chính danh sách đó
    if (onActionDetected) {
      actionsOf(botMsg)
        .filter((action: ChatAction) => !alreadyApplied?.has(actionKey(action)))
        .forEach((action: ChatAction) => onActionDetected(action));
    }
  };

  /** Form giao diện (chọn sân bay, ngày, tuổi) → ui-submit: không qua ô chat, backend tìm vé lại. Lỗi → form tự hiện. */
  const handleFormSubmit = async (action: ChatAction, values: Record<string, unknown>) => {
    if (!conversationId || !action.id) throw new Error('Form không hợp lệ');
    setIsSending(true);
    try {
      const data = await chatAPI.uiSubmit(conversationId, action.id, String(action.type), values);
      setMessages((prev) => markSubmitted(prev, action.id!, values));
      showBotReply(toBotMessage(conversationId, data));
    } finally {
      setIsSending(false);
    }
  };

  const isEmptyState = (!conversationId && messages.length === 0) || messages.length === 0;
  const userShortName = extractShortName(user?.full_name, user?.email);

  return (
    <div
      className={`relative mx-auto flex h-full flex-col overflow-hidden bg-transparent ${
        isWorkspaceOpen ? 'w-full' : 'w-full max-w-5xl'
      }`}
    >
      <div className="relative flex-1 overflow-hidden">
        {isLoadingHistory ? (
          <div className="flex h-full flex-col justify-end space-y-5 px-4 py-6 sm:px-6">
            <div className="bg-muted ml-auto h-11 w-56 animate-pulse rounded-2xl sm:w-72" />
            <div className="bg-card border-border h-28 w-4/5 max-w-2xl animate-pulse rounded-2xl border" />
            <div className="bg-muted ml-auto h-10 w-48 animate-pulse rounded-2xl" />
            <div className="bg-card border-border h-20 w-3/4 max-w-xl animate-pulse rounded-2xl border" />
          </div>
        ) : historyError ? (
          <div className="flex h-full flex-col items-center justify-center px-4 text-center sm:px-6">
            <div className="border-destructive/30 bg-destructive/10 text-destructive max-w-md space-y-3 rounded-2xl border p-5">
              <AlertCircle size={24} className="mx-auto" />
              <p className="text-[14px] font-medium">{historyError}</p>
              <button
                type="button"
                onClick={fetchHistory}
                className="bg-destructive text-destructive-foreground hover:opacity-90 inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-[13px] font-semibold transition-opacity"
              >
                <RotateCcw size={14} /> Tải lại lịch sử
              </button>
            </div>
          </div>
        ) : isEmptyState ? (
          <div className="flex h-full flex-col items-center justify-center overflow-y-auto px-4 py-8 sm:px-6">
            <div className="mx-auto flex w-full max-w-2xl flex-col items-center text-center">
              <div className="bg-teal-soft text-teal mb-4 flex h-12 w-12 items-center justify-center rounded-2xl">
                <Sparkles size={22} />
              </div>

              <h1 className="text-foreground text-xl font-semibold tracking-tight sm:text-2xl">
                {userShortName
                  ? `Xin chào, ${userShortName} — Bạn muốn tìm chuyến bay đi đâu hôm nay?`
                  : 'Xin chào — Bạn muốn tìm chuyến bay đi đâu hôm nay?'}
              </h1>

              <p className="text-muted-foreground mt-2 max-w-lg text-[13.5px] leading-relaxed sm:text-[14px]">
                Tra cứu vé máy bay theo thời gian thực, phân tích so sánh hành trình và hỏi đáp chính sách hành lý hoặc ưu đãi của Vietnam Airlines & Vietjet Air.
              </p>

              {/* 4 Thẻ gợi ý câu hỏi mẫu (2x2 trên desktop, 1 cột trên mobile) */}
              <div className="mt-7 grid w-full grid-cols-1 gap-2.5 text-left sm:grid-cols-2 sm:gap-3">
                {SUGGESTION_CARDS.map((card) => {
                  const Icon = card.icon;
                  const isTeal = card.tone === 'teal';
                  return (
                    <button
                      key={card.prompt}
                      type="button"
                      disabled={isSending}
                      onClick={() => handleSend(card.prompt)}
                      className={`border-border/70 bg-card group focus-visible:ring-primary/20 flex items-start gap-3 rounded-2xl border p-3.5 text-left shadow-2xs transition-all duration-150 hover:shadow-md focus-visible:ring-2 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-55 sm:p-4 ${
                        isTeal ? 'hover:border-teal/45' : 'hover:border-primary/40'
                      }`}
                    >
                      <span
                        className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl transition-colors ${
                          isTeal
                            ? 'bg-teal-soft text-teal group-hover:bg-teal group-hover:text-teal-foreground'
                            : 'bg-primary/10 text-primary group-hover:bg-primary group-hover:text-primary-foreground'
                        }`}
                      >
                        <Icon size={16} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="text-muted-foreground block text-[11.5px] font-medium">
                          {card.title}
                        </span>
                        <span className="text-foreground group-hover:text-primary mt-0.5 block text-[13px] leading-snug font-medium transition-colors sm:text-[13.5px]">
                          {card.prompt}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        ) : (
          <div
            ref={scrollRef}
            onScroll={handleScroll}
            className="h-full space-y-5 overflow-y-auto px-3 py-5 sm:px-6 sm:py-6"
          >
            {messages.map((msg) => (
              <div key={msg.message_id} className="flex w-full flex-col">
                <MessageItem
                  role={msg.role}
                  text={msg.content}
                  messageId={msg.message_id}
                  conversationId={conversationId}
                  feedback={msg.my_feedback ?? null}
                  timestamp={new Date(msg.created_at).toLocaleTimeString('vi-VN', {
                    hour: '2-digit',
                    minute: '2-digit',
                  })}
                />

                {actionsOf(msg).map((action, index) => (
                  <ActionRenderer
                    key={action.id || `${msg.message_id}-action-${index}`}
                    action={action}
                    onViewFlightList={() => onActionDetected?.(action)}
                    onSubmit={handleFormSubmit}
                  />
                ))}
              </div>
            ))}

            {draft ? (
              <div className="flex w-full flex-col">
                <MessageItem
                  role={Role.ASSISTANT}
                  text={smoothDraft.text}
                  isTyping={!smoothDraft.text}
                  isStreaming
                />
                {draft.status && (
                  <p
                    role="status"
                    aria-live="polite"
                    className="text-muted-foreground/80 -mt-3 mb-1 text-[12px] italic sm:ml-11"
                  >
                    {draft.status}
                  </p>
                )}
              </div>
            ) : (
              isSending &&
              !connectionNotice && (
                <div role="status" aria-live="polite" className="w-full">
                  <MessageItem role={Role.ASSISTANT} text="" isTyping />
                </div>
              )
            )}

            {connectionNotice && (
              <p role="status" aria-live="polite" className="text-muted-foreground text-[12.5px] italic sm:ml-11">
                {connectionNotice}
              </p>
            )}

            {sendError && (
              <div className="border-destructive/30 bg-destructive/10 text-destructive ml-0 flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-[13px] sm:ml-11">
                <span className="flex items-center gap-2">
                  <AlertCircle size={15} className="shrink-0" />
                  {sendError.text}
                </span>
                {sendError.lastInput && (
                  <button
                    type="button"
                    disabled={isSending}
                    onClick={() => handleSend(sendError.lastInput)}
                    className="bg-destructive text-destructive-foreground inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[12px] font-semibold transition-opacity hover:opacity-90 disabled:opacity-50"
                  >
                    <RotateCcw size={12} /> Gửi lại
                  </button>
                )}
              </div>
            )}

            <div ref={bottomRef} />
          </div>
        )}
      </div>

      <div className="relative z-10 px-3 pb-4 sm:px-6 sm:pb-6">
        <div className="border-input bg-card focus-within:border-primary focus-within:ring-ring/20 mx-auto flex w-full max-w-4xl items-center rounded-xl border shadow-xs transition-all focus-within:ring-2">
          <input
            className="text-foreground placeholder:text-muted-foreground min-w-0 flex-1 bg-transparent px-4 py-3.5 text-[16px] outline-none disabled:cursor-not-allowed disabled:opacity-60 sm:text-[14px]"
            placeholder="Nhập câu hỏi về hành trình, giá vé hoặc chính sách hãng bay..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            disabled={isLoadingHistory || isSending}
          />

          <button
            type="button"
            onClick={() => handleSend()}
            aria-label="Gửi tin nhắn"
            disabled={isLoadingHistory || isSending || !input.trim()}
            className="bg-primary text-primary-foreground hover:bg-accent focus-visible:ring-ring mr-2 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-35"
          >
            <ArrowRight size={18} />
          </button>
        </div>
      </div>
    </div>
  );
};

export default ChatWindow;