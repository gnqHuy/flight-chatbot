'use client';
/** Sidebar danh sách hội thoại: tạo mới, đổi tên, xoá, thu gọn. Khách chưa đăng nhập: danh sách theo id lưu trên
 * trình duyệt (utils/guestConversations). */

import { useState, useEffect, useCallback, useRef } from 'react';
import { Menu, PanelLeft, SquarePen, MessageSquare, Trash2, Edit, Check, Lock } from 'lucide-react';
import { useParams, usePathname, useRouter } from 'next/navigation';
import Link from 'next/link';
import UserMenu from './UserMenu';
import { Conversation } from '@/types/Conversation';
import { chatAPI } from '@/services/chatAPI';
import { useAuth, AUTH_RESET_EVENT, NEW_CHAT_EVENT, CONVERSATION_CREATED_EVENT } from '@/context/AuthContext';
import { notify } from '@/lib/notify';
import {
  addGuestConversationId,
  getGuestConversationIds,
  removeGuestConversationId,
  setGuestConversationIds,
} from '@/utils/guestConversations';

type Props = {
  onToggle?: (isOpen: boolean) => void;
};

/** Danh sách hội thoại: của tài khoản (đã đăng nhập) hoặc của trình duyệt này (khách). */
const ChatSidebar = ({ onToggle }: Props) => {
  const pathname = usePathname();
  const { user, isLoading: authLoading, sessionEpoch } = useAuth();

  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  const [isLoading, setIsLoading] = useState(false);
  const [conversationList, setConversationList] = useState<Conversation[]>([]);
  // ID hội thoại vừa được tạo từ /chat để highlight tức thì ở dòng đầu tiên ngay trước khi Next.js cập nhật params.id
  const [optimisticActiveId, setOptimisticActiveId] = useState<string | null>(null);
  const historyScrollRef = useRef<HTMLDivElement>(null);

  // State quản lý edit title
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState('');

  const router = useRouter();
  const params = useParams();
  const routeId = typeof params?.id === 'string' && params.id !== 'undefined' ? params.id : undefined;
  const currentId = routeId || (pathname === '/chat' ? optimisticActiveId || undefined : undefined);

  useEffect(() => {
    if (routeId) {
      setOptimisticActiveId(null);
    }
  }, [routeId]);

  const toggleSidebar = () => {
    const newState = !isSidebarOpen;
    setIsSidebarOpen(newState);
    onToggle?.(newState);
  };

  useEffect(() => {
    const handleResize = () => {
      const shouldOpen = window.innerWidth >= 768;
      setIsSidebarOpen(shouldOpen);
      onToggle?.(shouldOpen);
    };
    handleResize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [onToggle]);

  const fetchConversations = useCallback(async () => {
    const guestIds = user?.id ? [] : getGuestConversationIds();
    if (!user?.id && guestIds.length === 0) {
      setConversationList([]);
      setEditingId(null);
      setIsLoading(false);
      return;
    }

    try {
      setIsLoading(true);
      const data = user?.id
        ? await chatAPI.getConversations()
        : await chatAPI.lookupGuestConversations(guestIds);
      const list: Conversation[] = Array.isArray(data) ? data : [];
      if (!user?.id) {
        // bỏ id backend không còn trả (đã xoá / không tồn tại) để localStorage khỏi phình
        setGuestConversationIds(list.map((conversation) => conversation.id));
      }
      const sortedList = [...list].sort((a, b) => {
        const timeA = new Date(a.updated_at || a.created_at).getTime();
        const timeB = new Date(b.updated_at || b.created_at).getTime();
        return timeB - timeA;
      });
      setConversationList(sortedList);
    } catch (error) {
      console.error('Lỗi khi lấy danh sách cuộc trò chuyện:', error);
      setConversationList([]);
    } finally {
      setIsLoading(false);
    }
  }, [user?.id]);

  // Đồng bộ danh sách hội thoại ngay khi user đăng nhập / đăng xuất
  useEffect(() => {
    if (authLoading) return;
    fetchConversations();
  }, [authLoading, user?.id, sessionEpoch, fetchConversations]);

  // Lắng nghe sự kiện reset auth, bấm "Cuộc trò chuyện mới" hoặc khi ChatWindow tạo cuộc trò chuyện mới từ /chat
  useEffect(() => {
    const handleAuthReset = () => {
      setConversationList([]);
      setOptimisticActiveId(null);
      setEditingId(null);
      setEditTitle('');
      setIsLoading(false);
    };

    const handleNewChatReset = () => {
      setOptimisticActiveId(null);
      setEditingId(null);
      setEditTitle('');
    };

    const handleConversationCreated = (event: Event) => {
      const custom = event as CustomEvent<Conversation | undefined>;
      const created = custom.detail;
      if (created && created.id) {
        setOptimisticActiveId(created.id);
        if (!user?.id) {
          addGuestConversationId(created.id);
        }
        setConversationList((prev) => {
          const filtered = prev.filter((c) => c.id !== created.id);
          return [created, ...filtered];
        });
        // Cuộn danh sách lịch sử lên đầu ngay lập tức để thấy mục mới ở vị trí số 1
        if (historyScrollRef.current) {
          historyScrollRef.current.scrollTo({ top: 0, behavior: 'smooth' });
        }
      } else {
        fetchConversations();
      }
    };

    window.addEventListener(AUTH_RESET_EVENT, handleAuthReset);
    window.addEventListener(NEW_CHAT_EVENT, handleNewChatReset);
    window.addEventListener(CONVERSATION_CREATED_EVENT, handleConversationCreated);
    return () => {
      window.removeEventListener(AUTH_RESET_EVENT, handleAuthReset);
      window.removeEventListener(NEW_CHAT_EVENT, handleNewChatReset);
      window.removeEventListener(CONVERSATION_CREATED_EVENT, handleConversationCreated);
    };
  }, [user?.id, fetchConversations]);

  if (pathname === '/login') return null;

  const handleNewChat = () => {
    setEditingId(null);
    setOptimisticActiveId(null);
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(NEW_CHAT_EVENT));
    }
    router.push('/chat');
  };

  const handleSelectChat = (id: string) => {
    if (currentId === id || editingId === id) return;
    router.push(`/chat/${id}`);
  };

  // --- ACTIONS: DELETE & RENAME ---
  const handleDeleteChat = async (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    if (!window.confirm('Bạn có chắc muốn xoá cuộc trò chuyện này?')) return;
    try {
      await chatAPI.deleteConversation(id);
      if (!user?.id) {
        removeGuestConversationId(id);
      }
      setConversationList((prev) => prev.filter((c) => c.id !== id));
      notify.success('Đã xoá cuộc trò chuyện', { id: `delete-chat-${id}` });
      if (currentId === id) {
        router.replace('/chat');
      }
    } catch (error) {
      console.error('Lỗi khi xoá chat:', error);
      notify.error('Không thể xoá cuộc trò chuyện', { id: 'delete-chat-error' });
    }
  };

  const handleStartEdit = (e: React.MouseEvent, id: string, currentTitle: string) => {
    e.stopPropagation();
    setEditingId(id);
    setEditTitle(currentTitle || 'New Conversation');
  };

  const handleSaveEdit = async (e?: React.MouseEvent | React.KeyboardEvent, id?: string) => {
    e?.stopPropagation();
    const targetId = id || editingId;
    
    if (!targetId || !editTitle.trim()) {
      setEditingId(null);
      return;
    }

    try {
      await chatAPI.renameConversation(targetId, editTitle);
      setConversationList((prev) =>
        prev.map((c) => (c.id === targetId ? { ...c, title: editTitle } : c))
      );
      setEditingId(null);
      notify.success('Đã đổi tên cuộc trò chuyện', { id: `rename-chat-${targetId}` });
    } catch (error) {
      console.error('Lỗi khi đổi tên chat:', error);
      notify.error('Không thể đổi tên cuộc trò chuyện', { id: 'rename-chat-error' });
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent, id: string) => {
    if (e.key === 'Enter') {
      handleSaveEdit(e, id);
    } else if (e.key === 'Escape') {
      setEditingId(null);
    }
  };

  return (
    <aside
      className={`border-border bg-card m-2 flex flex-col overflow-hidden rounded-2xl border shadow-xs transition-[width,box-shadow] duration-300 ease-out sm:m-4 ${
        isSidebarOpen ? 'w-64 sm:w-72' : 'w-14 items-center shadow-none sm:w-20'
      }`}
    >
      <div
        className={`flex items-center p-3.5 transition-all duration-300 ease-out sm:p-4 ${
          isSidebarOpen ? 'justify-between' : 'justify-center'
        }`}
      >
        <span
          className={`text-foreground overflow-hidden text-base font-bold tracking-wider whitespace-nowrap uppercase transition-all duration-300 ease-out sm:text-lg ${
            isSidebarOpen ? 'max-w-48 translate-x-0 opacity-100' : 'max-w-0 -translate-x-3 opacity-0'
          }`}
        >
          FlyChat
        </span>

        <button
          type="button"
          onClick={toggleSidebar}
          className="text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring rounded-lg p-2 transition-colors duration-200 focus-visible:ring-2 focus-visible:outline-none"
          title={isSidebarOpen ? 'Đóng menu' : 'Mở menu'}
          aria-label={isSidebarOpen ? 'Đóng menu' : 'Mở menu'}
        >
          {isSidebarOpen ? <PanelLeft size={19} /> : <Menu size={19} />}
        </button>
      </div>

      <button
        type="button"
        onClick={handleNewChat}
        disabled={isLoading}
        title="Cuộc trò chuyện mới"
        aria-label="Cuộc trò chuyện mới"
        className={`border-border bg-card text-foreground hover:bg-muted hover:text-primary focus-visible:ring-ring mb-3 rounded-xl border font-medium shadow-2xs transition-all duration-200 ease-out focus-visible:ring-2 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-70 ${
          isSidebarOpen
            ? 'mx-3 flex items-center gap-2.5 px-3 py-2.5 text-[13px] sm:mx-4'
            : 'mx-auto flex size-10 items-center justify-center p-0'
        }`}
      >
        {isLoading ? (
          <div className="border-primary h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-t-transparent" />
        ) : (
          <SquarePen size={18} className="shrink-0" />
        )}

        {isSidebarOpen && <span className="whitespace-nowrap">Cuộc trò chuyện mới</span>}
      </button>

      <div ref={historyScrollRef} className="flex-1 overflow-x-hidden overflow-y-auto">
        {isSidebarOpen ? (
          <div className="animate-[fadeIn_.25s_ease-out]">
            <div className="border-border/60 mx-4 mb-2.5 flex items-center justify-between border-b pb-2.5">
              <span className="text-muted-foreground text-[11.5px] font-medium">Lịch sử trò chuyện</span>
            </div>

            <div className="flex flex-col gap-1 px-2.5 sm:px-3">
              {!user && (
                <div className="border-border/60 bg-muted/35 mx-1.5 mt-1 mb-1.5 rounded-xl border border-dashed px-3 py-2.5 text-center">
                  <p className="text-foreground flex items-center justify-center gap-1.5 text-[12px] font-medium">
                    <Lock size={13} className="text-muted-foreground" />
                    Chế độ Khách
                  </p>
                  <p className="text-muted-foreground mt-1 text-[11.5px] leading-relaxed">
                    Lịch sử chỉ lưu trên trình duyệt này.{' '}
                    <Link href="/login" className="text-primary font-semibold hover:underline">
                      Đăng nhập
                    </Link>{' '}
                    để lưu vào tài khoản, xem được trên mọi thiết bị.
                  </p>
                </div>
              )}
              {conversationList.length === 0 && !isLoading ? (
                <p className="text-muted-foreground px-3 py-6 text-center text-[12px]">
                  Chưa có cuộc trò chuyện nào.
                </p>
              ) : (
                conversationList.map((conversation) => {
                  const isActive = currentId === conversation.id;
                  const isEditing = editingId === conversation.id;

                  return (
                    <div
                      key={conversation.id}
                      className={`group relative flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-[13.5px] transition-colors duration-200 ${
                        isActive
                          ? 'bg-secondary text-secondary-foreground font-medium'
                          : 'text-foreground/85 hover:bg-muted/60 hover:text-foreground bg-transparent'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => handleSelectChat(conversation.id)}
                        className="flex min-w-0 flex-1 items-center gap-2.5 overflow-hidden text-left"
                        title={conversation.title}
                      >
                        <MessageSquare
                          size={15}
                          className={`shrink-0 transition-colors ${
                            isActive ? 'text-primary' : 'text-muted-foreground'
                          }`}
                        />

                        {isEditing ? (
                          <input
                            autoFocus
                            type="text"
                            value={editTitle}
                            onChange={(e) => setEditTitle(e.target.value)}
                            onKeyDown={(e) => handleKeyDown(e, conversation.id)}
                            onClick={(e) => e.stopPropagation()}
                            onBlur={() => handleSaveEdit(undefined, conversation.id)}
                            className="border-primary/60 text-foreground w-full border-b bg-transparent pr-2 outline-none"
                          />
                        ) : (
                          <span className="truncate">{conversation.title || 'New Conversation'}</span>
                        )}
                      </button>

                      <div
                        className={`ml-2 flex shrink-0 items-center gap-1.5 transition-opacity duration-150 ${
                          isActive ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'
                        }`}
                      >
                        {isEditing ? (
                          <button
                            type="button"
                            onClick={(e) => handleSaveEdit(e, conversation.id)}
                            className="text-primary hover:bg-card rounded p-1 transition-colors"
                            title="Lưu tên"
                          >
                            <Check size={14} />
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={(e) => handleStartEdit(e, conversation.id, conversation.title)}
                            className="text-muted-foreground hover:text-foreground hover:bg-card rounded p-1 transition-colors"
                            title="Đổi tên"
                          >
                            <Edit size={14} />
                          </button>
                        )}

                        <button
                          type="button"
                          onClick={(e) => handleDeleteChat(e, conversation.id)}
                          className="text-muted-foreground hover:text-destructive hover:bg-card rounded p-1 transition-colors"
                          title="Xoá"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        ) : (
          <div className="border-border/60 my-2 w-full border-t" />
        )}
      </div>

      <div className="border-border/60 mx-3 mt-auto border-t py-3.5 sm:mx-4">
        <UserMenu collapsed={!isSidebarOpen} />
      </div>
    </aside>
  );
};

export default ChatSidebar;