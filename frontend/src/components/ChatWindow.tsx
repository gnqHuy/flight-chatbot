'use client';

import { chatAPI } from '@/services/chatAPI';
import { ActiveFilters, ChatAction, ChatMessage, actionsOf } from '@/types/ChatMessage';
import { Role } from '@/types/enums/Role';
import { useState, useRef, useEffect, useCallback } from 'react';
import MessageItem from './MessageItem';
import ActionRenderer from './ActionRenderer';
import { AlertCircle, ArrowRight, RotateCcw, Sparkles } from 'lucide-react';

type Props = {
  isWorkspaceOpen?: boolean;
  conversationId?: string;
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

/** Đánh dấu form đã gửi trong danh sách tin nhắn (khoá form, hiện lựa chọn) mà không cần tải lại lịch sử. */
function markSubmitted(messages: ChatMessage[], actionId: string, values: Record<string, unknown>): ChatMessage[] {
  const mark = (action: ChatAction | null) => (action && action.id === actionId ? { ...action, submitted: true, values } : action);
  return messages.map((message) => ({
    ...message,
    action: mark(message.action),
    ui_actions: message.ui_actions ? message.ui_actions.map((action) => mark(action)!) : message.ui_actions,
  }));
}

const suggestions = [
  'Tìm vé máy bay từ Hà Nội đi Đà Nẵng vào ngày mai',
  'Chính sách hành lý và hoàn hủy vé của Vietnam Airlines',
  'Khuyến mãi vé máy bay Vietjet Air tháng này',
];

const ChatWindow = ({ isWorkspaceOpen, conversationId, onActionDetected, externalInputTrigger, activeFilters }: Props) => {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [sendError, setSendError] = useState<{ text: string; lastInput?: string } | null>(null);
  const [isSending, setIsSending] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isSending]);

  const fetchHistory = useCallback(async () => {
    if (!conversationId) {
      setMessages([]);
      setHistoryError('');
      return;
    }

    try {
      setIsLoadingHistory(true);
      setHistoryError('');
      const raw = await chatAPI.getHistory(conversationId);
      // Lịch sử trả `id`, không có `message_id` → chuẩn hoá để key và nút 👍/👎 dùng đúng id thật
      const history = raw.map((m) => ({ ...m, message_id: m.message_id || m.id || '' }));
      setMessages(history);

      // phát lại action của panel vé theo thứ tự: flight_list mới reset panel, apply_filters / dải ưu đãi áp sau
      // → panel về đúng trạng thái cuối (danh sách vé mới nhất + bộ lọc + ưu đãi của lượt tìm đó)
      if (onActionDetected) {
        history
          .flatMap((msg) => actionsOf(msg))
          .filter((action) => PANEL_ACTION_TYPES.includes(String(action.type)))
          .forEach((action) => onActionDetected(action));
      }
    } catch (error) {
      console.error(error);
      setHistoryError('Không tải được lịch sử cuộc trò chuyện. Vui lòng kiểm tra kết nối mạng.');
    } finally {
      setIsLoadingHistory(false);
    }
  }, [conversationId, onActionDetected]);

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
    if (!textToSend.trim() || !conversationId || isSending) return;

    const userMsg: ChatMessage = {
      conversation_id: conversationId,
      message_id: Date.now().toString(),
      content: textToSend,
      role: Role.USER,
      intent: '',
      action: null,
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, userMsg]);
    setInput('');
    setSendError(null);
    setIsSending(true);

    try {
      const data = await chatAPI.sendMessage(conversationId, textToSend, activeFilters);
      showBotReply(toBotMessage(conversationId, data));
    } catch {
      setSendError({
        text: 'Lỗi kết nối máy chủ khi gửi tin nhắn. Bạn có thể bấm Thử lại.',
        lastInput: textToSend,
      });
      setMessages((prev) => [
        ...prev,
        {
          conversation_id: conversationId,
          message_id: (Date.now() + 2).toString(),
          content: 'Lỗi kết nối server. Vui lòng thử lại.',
          role: Role.ASSISTANT,
          intent: 'error',
          action: null,
          created_at: new Date().toISOString(),
        },
      ]);
    } finally {
      setIsSending(false);
    }
  };

  const showBotReply = (botMsg: ChatMessage) => {
    setMessages((prev) => [...prev, botMsg]);
    // theo thứ tự: flight_list mở danh sách vé mới, apply_filters sau đó áp bộ lọc lên chính danh sách đó
    if (onActionDetected) {
      actionsOf(botMsg).forEach((action: ChatAction) => onActionDetected(action));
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

  const isEmptyState = !conversationId || messages.length === 0;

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
          <div className="flex h-full flex-col items-center justify-center px-4 text-center sm:px-6">
            <div className="bg-secondary text-primary mb-5 flex h-12 w-12 items-center justify-center rounded-2xl">
              <Sparkles size={24} />
            </div>
            <h2 className="text-foreground text-xl font-semibold tracking-tight sm:text-2xl">
              Xin chào, bạn cần hỗ trợ chuyến bay nào?
            </h2>
            <p className="text-muted-foreground mt-2 max-w-md text-[14px] leading-relaxed">
              Tra cứu vé máy bay, so sánh hành trình và hỏi đáp chính sách hoặc khuyến mãi của Vietnam Airlines & Vietjet Air.
            </p>
          </div>
        ) : (
          <div className="h-full space-y-5 overflow-y-auto px-3 py-5 sm:px-6 sm:py-6">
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

            {isSending && (
              <div role="status" aria-live="polite" className="w-full">
                <MessageItem role={Role.ASSISTANT} text="" isTyping />
              </div>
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
        {isEmptyState && !historyError && (
          <div className="mx-auto mb-5 w-full max-w-4xl">
            <p className="text-muted-foreground mb-2.5 text-[12.5px] font-medium">Gợi ý câu hỏi bắt đầu</p>

            <div className="flex flex-wrap gap-2">
              {suggestions.map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => setInput(item)}
                  className="border-border bg-card text-foreground hover:border-primary/40 hover:bg-muted/60 focus-visible:ring-ring rounded-xl border px-3.5 py-2.5 text-left text-[13px] shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none"
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="border-input bg-card focus-within:border-primary focus-within:ring-ring/20 mx-auto flex w-full max-w-4xl items-center rounded-xl border shadow-xs transition-all focus-within:ring-2">
          <input
            className="text-foreground placeholder:text-muted-foreground min-w-0 flex-1 bg-transparent px-4 py-3.5 text-[16px] outline-none disabled:cursor-not-allowed disabled:opacity-60 sm:text-[14px]"
            placeholder={
              conversationId
                ? 'Nhập câu hỏi về hành trình, giá vé hoặc chính sách hãng bay...'
                : 'Chọn hoặc tạo một cuộc hội thoại mới...'
            }
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            disabled={!conversationId || isLoadingHistory || isSending}
          />

          <button
            type="button"
            onClick={() => handleSend()}
            aria-label="Gửi tin nhắn"
            disabled={!conversationId || isLoadingHistory || isSending || !input.trim()}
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