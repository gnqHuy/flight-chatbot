'use client';
/** Context xác thực: người dùng hiện tại, đăng nhập / đăng ký / đăng xuất. */

import { createContext, useContext, useEffect, useState, useCallback, ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import api, { clearApiAuthHeader } from '@/utils/api';
import { abortActiveChatRequests, chatAPI } from '@/services/chatAPI';
import { claimGuestConversations } from '@/utils/guestConversations';
import { User } from '@/types/Auth';
import { notify } from '@/lib/notify';

export const AUTH_RESET_EVENT = 'flight-chatbot:auth-reset';
export const NEW_CHAT_EVENT = 'flight-chatbot:new-chat';
export const CONVERSATION_CREATED_EVENT = 'flight-chatbot:conversation-created';

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  /** Tăng mỗi khi đăng nhập hoặc đăng xuất để các component chat/sidebar/flight panel tự động reset sạch state */
  sessionEpoch: number;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, full_name: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

/** Dọn sạch mọi key lưu trữ của phiên/tài khoản cũ trong localStorage, sessionStorage và cookie xác thực, đồng thời tạo guest_id mới. */
function clearUserSessionStorage() {
  if (typeof window === 'undefined') return;

  const keysToRemove = [
    'accessToken',
    'refreshToken',
    'token',
    'user',
    'currentConversationId',
    'lastSearchId',
    'savedFlights',
    'selectedFlights',
    'guest_id',
    'session_id',
  ];
  for (const key of keysToRemove) {
    localStorage.removeItem(key);
    sessionStorage.removeItem(key);
  }

  // Xóa thêm các key có tiền tố liên quan tới chat/flight nếu có
  for (let i = localStorage.length - 1; i >= 0; i--) {
    const k = localStorage.key(i);
    if (k && /^(chat_|flight_|convo_|conversation_|auth_)/i.test(k)) {
      localStorage.removeItem(k);
    }
  }
  sessionStorage.clear();

  // Tạo mới guest_id sạch cho phiên khách ẩn danh để không bao giờ dính session của nick cũ
  const freshGuestId =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `guest-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  sessionStorage.setItem('guest_id', freshGuestId);

  // Xóa cookie token nếu có
  document.cookie = 'accessToken=; Max-Age=0; path=/';
  document.cookie = 'token=; Max-Age=0; path=/';
}

/** Giữ người dùng đăng nhập, khôi phục từ token khi tải trang. */
export const AuthProvider = ({ children }: { children: ReactNode }) => {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [sessionEpoch, setSessionEpoch] = useState(0);
  const router = useRouter();

  const clearAuthOnly = useCallback(() => {
    abortActiveChatRequests();
    clearUserSessionStorage();
    clearApiAuthHeader();
    setUser(null);
    setSessionEpoch((prev) => prev + 1);
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(AUTH_RESET_EVENT));
    }
  }, []);

  useEffect(() => {
    const initAuth = async () => {
      const token = localStorage.getItem('accessToken');
      if (!token) {
        setIsLoading(false);
        return;
      }
      try {
        const { data } = await api.get<User>('/auth/me');
        setUser(data);
      } catch (error) {
        console.error('Token invalid', error);
        clearAuthOnly();
        notify.warning('Phiên đăng nhập đã hết hạn', {
          id: 'auth-session-expired',
          description: 'Vui lòng đăng nhập lại để tiếp tục đồng bộ lịch sử trò chuyện.',
        });
      } finally {
        setIsLoading(false);
      }
    };
    initAuth();
  }, [clearAuthOnly]);

  const login = async (email: string, password: string) => {
    abortActiveChatRequests();
    const formData = new FormData();
    formData.append('username', email);
    formData.append('password', password);

    const { data } = await api.post('/auth/login', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });

    clearUserSessionStorage();
    localStorage.setItem('accessToken', data.access_token);
    // chuyển hội thoại khách TRƯỚC khi đổi user / sessionEpoch: sidebar tải lại danh sách tài khoản là thấy luôn
    const claimedCount = await claimGuestConversations(chatAPI.claimGuestConversations);
    const userRes = await api.get<User>('/auth/me');
    setUser(userRes.data);
    setSessionEpoch((prev) => prev + 1);
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(AUTH_RESET_EVENT));
    }
    notify.success('Đăng nhập thành công', {
      id: 'auth-login-success',
      description: userRes.data?.full_name ? `Xin chào, ${userRes.data.full_name}` : undefined,
    });
    if (claimedCount > 0) {
      notify.info(`Đã chuyển ${claimedCount} cuộc trò chuyện khi chưa đăng nhập vào tài khoản`, {
        id: 'auth-claim-guest',
      });
    }
    router.replace('/chat');
  };

  const signup = async (email: string, password: string, full_name: string) => {
    await api.post('/auth/register', {
      email,
      password,
      full_name,
    });

    await login(email, password);
  };

  const logout = useCallback(() => {
    clearAuthOnly();
    notify.info('Đã đăng xuất', {
      id: 'auth-logout',
      description: 'Bạn đang ở chế độ Khách.',
    });
    router.replace('/chat');
  }, [clearAuthOnly, router]);

  return (
    <AuthContext.Provider value={{ user, isLoading, sessionEpoch, login, signup, logout }}>
      {children}
    </AuthContext.Provider>
  );
};

/** Lấy context xác thực; dùng ngoài AuthProvider thì báo lỗi. */
export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within an AuthProvider');
  return context;
};
