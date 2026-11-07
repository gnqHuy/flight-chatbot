# Mã nguồn: frontend

- Xuất lúc: 2026-11-07 13:33
- Số file: 31 — tổng 2,511 dòng
- API key/password: đã che (***MASKED***); file .env bị bỏ qua

## Cấu trúc thư mục

```
Dockerfile
next-env.d.ts
next.config.ts
package.json
📁 src/
    📁 app/
        📁 chat/
            📁 [id]/
                page.tsx
        globals.css
        layout.tsx
        📁 login/
            page.tsx
    📁 components/
        ActionRenderer.tsx
        ChatLayout.tsx
        ChatSidebar.tsx
        ChatWindow.tsx
        FlightListContainer.tsx
        FlightOfferCard.tsx
        MessageItem.tsx
        SavedFlightsPanel.tsx
        📁 ui/
            Button.tsx
            Input.tsx
            MarkdownRenderer.tsx
        UserMenu.tsx
    📁 context/
        AuthContext.tsx
    📁 services/
        chatAPI.ts
    📁 types/
        Auth.ts
        ChatMessage.ts
        Conversation.ts
        📁 enums/
            ChatIntent.ts
            ComponentType.ts
            Role.ts
        FlightOffer.ts
    📁 utils/
        api.ts
tsconfig.json
```

## `Dockerfile`

```
# Sử dụng Node.js image
FROM node:20-alpine

WORKDIR /app

COPY package*.json ./

RUN npm install

COPY . .

EXPOSE 3000

CMD ["npm", "run", "dev"]
```

## `next-env.d.ts`

```typescript
/// <reference types="next" />
/// <reference types="next/image-types/global" />
import "./.next/dev/types/routes.d.ts";

// NOTE: This file should not be edited
// see https://nextjs.org/docs/app/api-reference/config/typescript for more information.
```

## `next.config.ts`

```typescript
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  reactCompiler: true,
};

export default nextConfig;
```

## `package.json`

```json
{
  "name": "frontend",
  "version": "0.1.0",
  "private": true,
  "scripts": {
    "dev": "next dev --webpack",
    "build": "next build",
    "start": "next start",
    "lint": "eslint"
  },
  "dependencies": {
    "axios": "^1.13.2",
    "lucide-react": "^0.562.0",
    "next": "16.1.1",
    "react": "19.2.3",
    "react-dom": "19.2.3",
    "react-icons": "^5.6.0",
    "react-markdown": "^10.1.0",
    "remark-gfm": "^4.0.1"
  },
  "devDependencies": {
    "@tailwindcss/postcss": "^4",
    "@types/node": "^20",
    "@types/react": "^19",
    "@types/react-dom": "^19",
    "babel-plugin-react-compiler": "1.0.0",
    "eslint": "^9",
    "eslint-config-next": "16.1.1",
    "prettier": "^3.8.1",
    "prettier-plugin-tailwindcss": "^0.7.2",
    "tailwindcss": "^4",
    "typescript": "^5"
  }
}
```

## `src/app/chat/[id]/page.tsx`

```tsx
'use client';

import { use } from 'react';
import ChatLayout from '@/components/ChatLayout';

interface PageProps {
  params: Promise<{ id: string }>;
}

export default function ChatPage({ params }: PageProps) {
  const { id } = use(params);

  return <ChatLayout conversationId={id} />;
}
```

## `src/app/globals.css`

```css
@import 'tailwindcss';

:root {
  --background: #ffffff;
  --foreground: #171717;

  --pd-sm: 0.25rem;
  --pd-md: 0.5rem;
  --pd-lg: 1rem;
  --pd-xl: 1.5rem;

  --gap-sm: 4px;
  --gap-md: 8px;
  --gap-lg: 16px;

  --radius-sm: 4px;
  --radius-md: 8px;
  --radius-lg: 16px;

  --color-primary: #1d4ed8;
  --color-secondary: #64748b;
  --color-light: #f8fafc;
  --color-dark: #1e293b;
}

@theme inline {
  --color-background: var(--background);
  --color-foreground: var(--foreground);
  --font-sans: var(--font-geist-sans);
  --font-mono: var(--font-geist-mono);
}

@media (prefers-color-scheme: dark) {
  :root {
    --background: #0a0a0a;
    --foreground: #ededed;
  }
}

body {
  background: var(--background);
  color: var(--foreground);
  font-family: Arial, Helvetica, sans-serif;
}

::-webkit-scrollbar {
  display: none;
  width: 0;
  height: 0;
}

* {
  -ms-overflow-style: none; /* IE and Edge */
  scrollbar-width: none; /* Firefox */
}

/* ========================================== */

@theme {
  --color-primary: #1a3bf7;
  --color-primary-hover: #142fe0;

  --color-brand-purple: #4c1d95; /* Tím thẫm */
  --color-brand-pink: #9d174d; /* Hồng mận */

  --color-surface-muted: #f8fafc;
  --color-surface-border: #f1f5f9;
}

.scrollbar-hide::-webkit-scrollbar {
  display: none;
}

.scrollbar-hide {
  -ms-overflow-style: none;
  scrollbar-width: none;
}

@keyframes fadeIn {
  from {
    opacity: 0;
    transform: translateY(6px);
  }

  to {
    opacity: 1;
    transform: translateY(0);
  }
}
```

## `src/app/layout.tsx`

```tsx
import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import './globals.css';
import { AuthProvider } from '@/context/AuthContext';
import ChatSidebar from '@/components/ChatSidebar';

const geistSans = Geist({
  variable: '--font-geist-sans',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

export const metadata: Metadata = {
  title: 'Flight Chatbot',
  description: 'Hệ thống Chatbot Tìm kiếm vé máy bay',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className={`${geistSans.variable} ${geistMono.variable} antialiased`}>
        <AuthProvider>
          <div className="flex h-screen w-full bg-gray-100 overflow-hidden">
            <div className="flex shrink-0">
              <ChatSidebar />
            </div>

            <main className="h-full w-full flex-1 overflow-hidden">{children}</main>
          </div>
        </AuthProvider>
      </body>
    </html>
  );
}
```

## `src/app/login/page.tsx`

```tsx
'use client';

import { useState } from 'react';
import { useAuth } from '@/context/AuthContext';
import {
  Edit2,
  ThumbsUp,
  ThumbsDown,
  Copy,
  MessageSquare,
  Info,
  ArrowRight,
  Eye,
  EyeOff,
} from 'lucide-react';
import { FcGoogle } from 'react-icons/fc';
import { FaApple } from 'react-icons/fa';
import { Input } from '@/components/ui/Input';
import { Button } from '@/components/ui/Button';

const BotIcon = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
    <path
      d="M4.66667 6.66667V5.33333C4.66667 4.59695 4.95639 3.89075 5.47214 3.375C5.98788 2.85924 6.69409 2.56952 7.43048 2.56952C8.16686 2.56952 8.87307 2.85924 9.38881 3.375C9.90456 3.89075 10.1943 4.59695 10.1943 5.33333V6.66667"
      stroke="white"
      strokeWidth="1.33333"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <rect
      x="2"
      y="6.66667"
      width="12"
      height="6"
      rx="3"
      stroke="white"
      strokeWidth="1.33333"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <path
      d="M6 10H10"
      stroke="white"
      strokeWidth="1.33333"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <circle cx="6" cy="8" r="0.666667" fill="white" />
    <circle cx="10" cy="8" r="0.666667" fill="white" />
    <path
      d="M2.66667 9.33333L0.666667 10.6667V13.3333L2.66667 12V9.33333Z"
      stroke="white"
      strokeWidth="1.33333"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <path
      d="M13.3333 9.33333L15.3333 10.6667V13.3333L13.3333 12V9.33333Z"
      stroke="white"
      strokeWidth="1.33333"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

export default function LoginPage() {
  const [isLoginView, setIsLoginView] = useState(true);

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [showPassword, setShowPassword] = useState(false);

  const [error, setError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const { login, signup } = useAuth();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setIsSubmitting(true);

    try {
      if (isLoginView) {
        await login(email, password);
      } else {
        await signup(email, password, fullName);
      }
    } catch (err: any) {
      setError(
        isLoginView
          ? 'Email hoặc mật khẩu không chính xác.'
          : err.response?.data?.detail || 'Đăng ký thất bại. Vui lòng thử lại.'
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const toggleView = () => {
    setIsLoginView(!isLoginView);
    setError('');
    setEmail('');
    setPassword('');
    setFullName('');
  };

  return (
    <div className="flex min-h-screen bg-white">
      <div className="relative  from-primary via-brand-purple to-brand-pink hidden justify-between flex-col bg-gradient-to-br p-12 lg:flex lg:w-[50%]">
        <div className="mb-10">
          <div className="mb-3 text-[14px] font-medium tracking-widest text-white uppercase">
            Flight Chatbot
          </div>
          <h1 className="mb-2 max-w-2xl text-4xl leading-tight font-bold text-white">
            Tìm kiếm, So sánh & Lựa chọn
          </h1>
          <h1 className="max-w-2xl text-end text-4xl leading-tight font-bold text-white">
            chuyến bay dễ dàng cùng AI
          </h1>
        </div>

        <div className="space-y-5 rounded-3xl p-6 text-[12px] text-white">
          <div className="flex items-center gap-3">
            <div className="max-w-[90%] rounded-3xl rounded-tl-none p-5 text-[13px] text-white/90">
              <p className="mb-1">
                Xin chào! Tôi là trợ lý AI hỗ trợ tìm kiếm và tư vấn vé máy bay thông minh. Bạn có
                thể trò chuyện với tôi bằng ngôn ngữ tự nhiên để tìm chuyến bay phù hợp, so sánh các
                lựa chọn và tra cứu thông tin hàng không một cách nhanh chóng.
              </p><br/>
              <ol className="list-outside list-decimal space-y-2 pl-5">
                <li>
                  <b>Tìm kiếm vé máy bay:</b> Hỗ trợ tra cứu chuyến bay theo điểm đi, điểm đến, ngày
                  bay, số lượng hành khách và hạng ghế với dữ liệu được cập nhật theo thời gian
                  thực.
                </li>

                <li>
                  <b>Lọc và sắp xếp kết quả:</b> Cho phép lọc chuyến bay theo hãng hàng không, mức
                  giá, giờ khởi hành, thời lượng bay, số điểm dừng hoặc lựa chọn bay thẳng.
                </li>

                <li>
                  <b>Phân tích và so sánh chuyến bay:</b> Hỗ trợ đánh giá ưu và nhược điểm giữa các
                  hãng hoặc các lựa chọn vé dựa trên giá vé, hành lý, thời gian bay và tiện ích đi
                  kèm.
                </li>

                <li>
                  <b>Tra cứu chính sách hàng không:</b> Cung cấp thông tin về hành lý xách tay, hành
                  lý ký gửi, đổi vé, hoàn vé, check-in và các quy định đặc biệt của từng hãng bay.
                </li>

                <li>
                  <b>Tra cứu khuyến mãi:</b> Tìm kiếm các chương trình ưu đãi, mã giảm giá và khuyến
                  mãi vé máy bay đang còn hiệu lực theo nhu cầu của bạn.
                </li>
              </ol><br/>
              <p className="mt-1 text-white/80">
                Bạn chỉ cần nhập yêu cầu bằng ngôn ngữ tự nhiên, hệ thống sẽ tự động phân tích, tìm
                kiếm dữ liệu phù hợp và đưa ra phản hồi trực quan ngay trong cuộc trò chuyện.
              </p>
            </div>

            <div className="flex flex-col items-center gap-1 self-center">
              <Button variant="icon">
                <ThumbsUp size={18} />
              </Button>
              <Button variant="icon">
                <ThumbsDown size={18} />
              </Button>
              <Button variant="icon">
                <Copy size={18} />
              </Button>
              <Button variant="icon">
                <MessageSquare size={18} />
              </Button>
              <Button variant="icon">
                <Info size={18} />
              </Button>
            </div>
          </div>
          <div className="flex items-center gap-3 rounded-2xl bg-white/10 p-3 text-white/50 backdrop-blur-sm">
            <Button variant="ghost">
              <BotIcon />
            </Button>
            <span className="flex-1 cursor-text">Reply...</span>
            <button className="bg-primary hover:bg-primary-hover flex h-8 w-8 items-center justify-center rounded-full transition-colors">
              <ArrowRight size={18} className="text-white" />
            </button>
          </div>
        </div>

        
      </div>

      <div className="flex w-full items-center justify-center px-10 py-16 lg:w-[50%]">
        <div className="w-full max-w-[60%] space-y-12 lg:max-w-[70%] xl:max-w-[50%]">
          <div className="text-center">
            <h2 className="text-3xl font-bold text-gray-950">
              {isLoginView ? 'Đăng nhập' : 'Đăng ký tài khoản'}
            </h2>
            <p className="mt-3 text-sm text-gray-600">
              {isLoginView
                ? 'Truy cập Flight Chatbot ngay'
                : 'Tham gia cùng chúng tôi để trải nghiệm ngay'}
            </p>
          </div>

          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-600">
              {error}
            </div>
          )}

          <form
            className="animate-in fade-in slide-in-from-bottom-2 space-y-6 duration-300"
            onSubmit={handleSubmit}
          >
            {!isLoginView && (
              <Input
                id="fullName"
                type="text"
                label="Full Name*"
                placeholder="John Doe"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                required
              />
            )}

            <Input
              id="email"
              type="email"
              label="Email Address*"
              placeholder="ex.email@domain.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />

            <Input
              id="password"
              type={showPassword ? 'text' : 'password'}
              label="Password*"
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              icon={showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
              onIconClick={() => setShowPassword(!showPassword)}
            />

            <Button type="submit" variant="primary" disabled={isSubmitting}>
              {isSubmitting ? 'Đang xử lý...' : isLoginView ? 'Đăng nhập' : 'Tạo tài khoản'}
            </Button>
          </form>

          <div className="text-center text-sm text-gray-600">
            {isLoginView ? "Don't have an account? " : 'Already have an account? '}
            <button
              onClick={toggleView}
              className="text-primary cursor-pointer border-none bg-transparent p-0 font-semibold hover:underline"
            >
              {isLoginView ? 'Sign Up' : 'Log In'}
            </button>
          </div>

          <div className="relative flex justify-center text-sm">
            <div className="absolute inset-0 flex items-center">
              <div className="border-surface-border w-full border-t" />
            </div>
            <span className="relative bg-white px-3 text-gray-500">Or continue with</span>
          </div>

          <div className="flex space-x-4">
            <Button type="button" variant="outline">
              <FcGoogle size={22} /> Google
            </Button>
            <Button type="button" variant="outline">
              <FaApple size={22} /> Apple
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
```

## `src/components/ActionRenderer.tsx`

```tsx
'use client';

import React from 'react';
import { ChatAction } from '@/types/ChatMessage';
import { Ticket, ListFilter } from 'lucide-react'; // Bổ sung icon ListFilter

type Props = {
  action: ChatAction | null | undefined;
  onViewFlightList?: (searchId: string) => void;
};

const ActionRenderer: React.FC<Props> = ({ action, onViewFlightList }) => {
  if (!action || !action.type) return null;

  const normalizedType = String(action.type).toLowerCase();
  switch (normalizedType) {
    case 'flight_list':
      const flightPayload = action.payload as any;

      if (flightPayload && flightPayload.search_id) {
        return (
          <div className="ml-12">
            <button
              onClick={() => onViewFlightList?.(flightPayload.search_id)}
              className="group relative flex w-fit items-center gap-2.5 overflow-hidden rounded-xl border border-blue-100 bg-white px-4 py-2.5 text-sm font-semibold text-blue-600 shadow-sm transition-all duration-300 ease-out hover:-translate-y-0.5 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 hover:shadow-md"
            >
              <Ticket 
                size={18} 
                strokeWidth={2.5} 
                className="text-blue-500 transition-transform duration-300 group-hover:-rotate-6 group-hover:scale-110" 
              />
              <span>Hiển thị danh sách vé</span>
              
              <div className="absolute inset-0 -translate-x-full bg-gradient-to-r from-transparent via-blue-100/30 to-transparent transition-transform duration-700 ease-in-out group-hover:translate-x-full" />
            </button>
          </div>
        );
      }
      return null;

    case 'apply_filters':
      const filterPayload = action.payload as any;
      
      if (filterPayload && filterPayload.filtered_id && filterPayload.filtered_id !== 'NONE') {
        return (
          <div className="ml-12">
            <button
              onClick={() => onViewFlightList?.(filterPayload.filtered_id)}
              className="group relative flex w-fit items-center gap-2.5 overflow-hidden rounded-xl border border-indigo-100 bg-white px-4 py-2.5 text-sm font-semibold text-indigo-600 shadow-sm transition-all duration-300 ease-out hover:-translate-y-0.5 hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700 hover:shadow-md"
            >
              <ListFilter 
                size={18} 
                strokeWidth={2.5} 
                className="text-indigo-500 transition-transform duration-300 group-hover:scale-110" 
              />
              <span>Xem kết quả đã lọc</span>
              
              <div className="absolute inset-0 -translate-x-full bg-gradient-to-r from-transparent via-indigo-100/30 to-transparent transition-transform duration-700 ease-in-out group-hover:translate-x-full" />
            </button>
          </div>
        );
      }
      return null;

    case 'error':
      const errorPayload = action.payload as any;
      if (errorPayload && errorPayload.msg) {
        return (
          <div className="mt-1 ml-12 text-sm font-medium text-red-500">{errorPayload.msg}</div>
        );
      }
      return null;

    default:
      return null;
  }
};

export default ActionRenderer;
```

## `src/components/ChatLayout.tsx`

```tsx
'use client';

import { useState } from 'react';
import ChatWindow from './ChatWindow';
import FlightListContainer from './FlightListContainer';
import { X, Ticket, Heart } from 'lucide-react'; // Bổ sung import icon
import SavedFlightsPanel from './SavedFlightsPanel';


type Props = {
  conversationId: string;
};

export default function ChatLayout({ conversationId }: Props) {
  const [isWorkspaceOpen, setIsWorkspaceOpen] = useState(false);
  const [currentSearchId, setCurrentSearchId] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<'VN' | 'VJ' | 'QH'>('VN');
  const [externalTrigger, setExternalTrigger] = useState<string>('');

  const [isCartOpen, setIsCartOpen] = useState(false);

  const handleActionDetected = (action: any) => {
    if (!action) return;

    if (action.type === 'flight_list' || action.type === 'FLIGHT_LIST') {
      if (action.payload?.search_id) {
        setCurrentSearchId(action.payload.search_id);
        setIsWorkspaceOpen(true);
      }
    }

    if (action.type === 'apply_filters' || action.type === 'APPLY_FILTERS') {
      const { search_id, filtered_id } = action.payload || {};
      if (filtered_id && filtered_id !== 'NONE') {
        setCurrentSearchId(filtered_id);
      } else if (search_id) {
        setCurrentSearchId(search_id);
      }
      
      setIsWorkspaceOpen(true);
    }
  };

  const handlePromptClick = (promptText: string) => {
    setExternalTrigger(`${promptText} `);
  };

  const handleCompareComplete = (botResponse: any) => {
    console.log('Đã so sánh xong, response từ Backend:', botResponse);
  };

  return (
    <div className="flex bg-gray-100 h-screen w-full overflow-hidden text-gray-800 relative">
      
      {/* NÚT MỞ (Chỉ hiện khi Workspace đang đóng và đã có vé) */}
      {/* {!isWorkspaceOpen && currentSearchId && (
        <button
          onClick={() => setIsWorkspaceOpen(true)}
          className="absolute top-[50%] right- -translate-y-1/2 -rotate-90 z-20 flex items-center gap-2 rounded-full bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg transition-all hover:-translate-x-0.5 hover:bg-blue-500 hover:shadow-blue-500/30 animate-in fade-in zoom-in duration-300"
        >
          <Ticket size={18} />
          <span>Xem danh sách vé</span>
        </button>
      )} */}

      <div className={`absolute top-5 z-20 flex items-center gap-3${
          isWorkspaceOpen ? ' right-20' : ' right-6'
        }`}>
        {/* NÚT MỞ GIỎ HÀNG (LUÔN HIỆN) */}
        <button
          onClick={() => setIsCartOpen(true)}
          title="Xem vé đã lưu"
          className="flex h-10 w-10 items-center justify-center rounded-full bg-white text-rose-500 shadow-md transition-all hover:-translate-y-0.5 hover:bg-rose-50 hover:shadow-lg"
        >
          <Heart size={20} strokeWidth={2.5} />
        </button>
      </div>

      {/* KHUNG CHAT (Bên trái) */}
      <div
        className={`relative h-full transition-all duration-500 ease-in-out ${
          isWorkspaceOpen ? 'z-10 w-[50%] border-r border-surface-border shadow-lg' : 'mx-auto w-full'
        }`}
      >
        <ChatWindow
          isWorkspaceOpen={isWorkspaceOpen}
          conversationId={conversationId}
          onActionDetected={handleActionDetected}
          externalInputTrigger={externalTrigger}
        />
      </div>

      {/* KHUNG WORKSPACE - DANH SÁCH VÉ (Bên phải) */}
      <div
        className={`flex h-full flex-col bg-surface-muted transition-all duration-500 ease-in-out ${
          isWorkspaceOpen
            ? 'w-[50%] translate-x-0 opacity-100'
            : 'w-0 translate-x-full overflow-hidden opacity-0'
        }`}
      >
        {isWorkspaceOpen && currentSearchId && (
          <div className="animate-in fade-in flex h-full w-full flex-col p-6 duration-500">
            
            {/* Header & Nút Đóng (X) */}
            <div className="mb-2 shrink-0">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-2xl font-bold tracking-tight text-slate-800">
                  Danh sách chuyến bay
                </h2>
                
                {/* NÚT ĐÓNG (X) */}
                <button
                  onClick={() => setIsWorkspaceOpen(false)}
                  className="rounded-full bg-slate-200 p-2 text-slate-500 transition-colors hover:bg-slate-300 hover:text-slate-800"
                  title="Đóng danh sách vé"
                >
                  <X size={20} strokeWidth={2.5} />
                </button>
              </div>

              {/* Tabs Hãng Bay */}
              <div className="flex space-x-1 border-b border-surface-border">
                {[
                  { id: 'VN', label: 'Vietnam Airlines' },
                  { id: 'VJ', label: 'Vietjet Air' },
                  { id: 'QH', label: 'Bamboo Airways' },
                ].map((tab) => (
                  <button
                    key={tab.id}
                    onClick={() => setActiveTab(tab.id as any)}
                    className={`rounded-t-xl px-5 py-2.5 text-sm font-semibold transition-all ${
                      activeTab === tab.id
                        ? 'border-b-2 border-primary bg-white text-primary shadow-[0_-4px_6px_-1px_rgba(0,0,0,0.05)]'
                        : 'text-slate-500 hover:bg-slate-100 hover:text-slate-700'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="scrollbar-thin scrollbar-thumb-gray-300 flex-1 overflow-y-auto pr-2">
              <FlightListContainer
                conversationId={conversationId}
                searchId={currentSearchId}
                activeTab={activeTab}
                onAskAI={handlePromptClick}
                onCompareComplete={handleCompareComplete}
              />
            </div>
          </div>
        )}
      </div>

      <SavedFlightsPanel
        isOpen={isCartOpen}
        onClose={() => setIsCartOpen(false)}
        conversationId={conversationId}
        onAskAI={handlePromptClick}
      />
    </div>
  );
}
```

## `src/components/ChatSidebar.tsx`

```tsx
'use client';

import { useState, useEffect } from 'react';
import { Menu, PanelLeft, SquarePen, MessageSquare, Trash2, Edit, Check } from 'lucide-react';
import { useParams, usePathname, useRouter } from 'next/navigation';
import UserMenu from './UserMenu';
import { Conversation } from '@/types/Conversation';
import { chatAPI } from '@/services/chatAPI';

type Props = {
  onToggle?: (isOpen: boolean) => void;
};

const ChatSidebar = ({ onToggle }: Props) => {
  const pathname = usePathname();
  if (pathname === '/login') return null;

  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  const [isLoading, setIsLoading] = useState(false);
  const [conversationList, setConversationList] = useState<Conversation[]>([]);
  
  // State quản lý edit title
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState('');

  const router = useRouter();
  const params = useParams();
  const currentId = params?.id;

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

    const handleGetConversations = async () => {
      try {
        setIsLoading(true);
        const data = await chatAPI.getConversations();

        const sortedList = data.sort((a: any, b: any) => {
          const timeA = new Date(a.updated_at || a.created_at).getTime();
          const timeB = new Date(b.updated_at || b.created_at).getTime();
          return timeB - timeA;
        });

        setConversationList(sortedList);
      } catch (error) {
        console.error('Lỗi khi lấy danh sách cuộc trò chuyện:', error);
      } finally {
        setIsLoading(false);
      }
    };

    handleResize();

    if (typeof window !== 'undefined' && localStorage.getItem('accessToken')) {
      handleGetConversations();
    }

    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [onToggle]);

  const handleNewChat = async () => {
    try {
      setIsLoading(true);
      const newChat = await chatAPI.createConversation('New Chat');
      setConversationList((prev) => [newChat, ...prev]);
      router.push(`/chat/${newChat.id}`);
    } catch (error) {
      console.error('Lỗi khi tạo chat mới:', error);
    } finally {
      setIsLoading(false);
    }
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
      setConversationList((prev) => prev.filter((c) => c.id !== id));
      if (currentId === id) {
        router.push('/'); // Hoặc '/chat' tùy route gốc của bạn
      }
    } catch (error) {
      console.error('Lỗi khi xoá chat:', error);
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
    } catch (error) {
      console.error('Lỗi khi đổi tên chat:', error);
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
      className={`
        m-5 flex flex-col overflow-hidden rounded-2xl bg-white
        transition-[width,box-shadow] duration-300 ease-out
        ${isSidebarOpen ? 'w-72' : 'w-20 items-center shadow-none'}
      `}
    >
      <div
        className={`
          flex items-center p-4
          transition-all duration-300 ease-out
          ${isSidebarOpen ? 'justify-between' : 'justify-center'}
        `}
      >
        <span
          className={`
            overflow-hidden whitespace-nowrap text-lg font-bold tracking-widest text-slate-900 uppercase
            transition-all duration-300 ease-out
            ${isSidebarOpen ? 'max-w-48 translate-x-0 opacity-100' : 'max-w-0 -translate-x-3 opacity-0'}
          `}
        >
          Flight Chatbot
        </span>

        <button
          onClick={toggleSidebar}
          className="rounded-lg p-2 text-slate-500 transition-colors duration-200 hover:bg-slate-100"
          title={isSidebarOpen ? 'Đóng menu' : 'Mở menu'}
        >
          {isSidebarOpen ? <PanelLeft size={20} /> : <Menu size={20} />}
        </button>
      </div>

      <button
        onClick={handleNewChat}
        disabled={isLoading}
        className={`
          m-4  items-center gap-3 rounded-lg border border-gray-200 bg-white px-3 py-3
          text-sm font-medium text-gray-700 shadow-sm
          transition-all duration-300 ease-out
          hover:bg-gray-100 hover:text-primary
          disabled:cursor-not-allowed disabled:opacity-70
          ${!isSidebarOpen ? 'h-12 w-12 justify-center px-0 block' : 'flex'}
        `}
      >
        {isLoading ? (
          <div className="h-5 w-5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
        ) : (
          <SquarePen size={21} />
        )}

        <span
          className={`
            overflow-hidden whitespace-nowrap transition-all duration-300 ease-out
            ${isSidebarOpen ? 'max-w-28 translate-x-0 opacity-100' : 'max-w-0 -translate-x-2 opacity-0'}
          `}
        >
          New chat
        </span>
      </button>

      <div className="flex-1 overflow-y-auto overflow-x-hidden">
        {isSidebarOpen ? (
          <div className="animate-[fadeIn_.25s_ease-out]">
            <div className="mx-4 mb-4 flex items-center justify-between border-b border-surface-border pb-3">
              <span className="text-xs font-medium text-slate-500">Your conversations</span>
            </div>

            <div className="scrollbar-thin scrollbar-thumb-slate-200 flex flex-col gap-1 px-3">
              {conversationList.map((conversation) => {
                const isActive = currentId === conversation.id;
                const isEditing = editingId === conversation.id;

                return (
                  <div
                    key={conversation.id}
                    className={`
                      group relative flex w-full items-center justify-between rounded-full p-3 text-sm
                      transition-[background-color,color,border-radius,box-shadow] duration-300 ease-out
                      ${
                        isActive
                          ? 'rounded-r-none bg-primary/5 pr-0 text-primary'
                          : 'bg-transparent text-slate-800 hover:bg-slate-100'
                      }
                    `}
                  >
                    <button
                      onClick={() => handleSelectChat(conversation.id)}
                      className="flex min-w-0 flex-1 items-center gap-3 overflow-hidden text-left"
                      title={conversation.title}
                    >
                      <MessageSquare
                        size={15}
                        className={`
                          shrink-0 transition-colors duration-300
                          ${isActive ? 'text-primary' : 'text-slate-600'}
                        `}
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
                          className="w-[55%] bg-transparent outline-none border-b border-primary/50 text-slate-900"
                        />
                      ) : (
                        <span
                          className={`
                            truncate transition-all duration-300
                            ${isActive ? 'font-medium' : 'font-normal'}
                          `}
                        >
                          {conversation.title || 'New Conversation'}
                        </span>
                      )}
                    </button>

                    <div
                      className={`
                        absolute -right-1 z-10 flex h-11 items-center gap-3 rounded-l-full
                        bg-primary/10 p-4 pr-7
                        transition-[opacity,transform] duration-300 ease-out
                        ${
                          isActive
                            ? 'translate-x-0 opacity-100'
                            : 'pointer-events-none translate-x-4 opacity-0'
                        }
                      `}
                    >
                      <button
                        onClick={(e) => handleDeleteChat(e, conversation.id)}
                        className="text-primary transition-colors hover:text-red-500"
                      >
                        <Trash2 size={15} />
                      </button>

                      {isEditing ? (
                        <button
                          onClick={(e) => handleSaveEdit(e, conversation.id)}
                          className="text-primary transition-colors hover:text-green-600"
                        >
                          <Check size={15} />
                        </button>
                      ) : (
                        <button
                          onClick={(e) => handleStartEdit(e, conversation.id, conversation.title)}
                          className="text-primary transition-colors hover:text-slate-600"
                        >
                          <Edit size={15} />
                        </button>
                      )}

                      <svg
                        viewBox="20 0 80 300"
                        className="pointer-events-none absolute -right-2.5 top-1/2 h-28 -translate-y-1/2 overflow-visible"
                      >
                        <g transform="rotate(-90 150 150)">
                          <path
                            d="
                              M0 100
                              C110 100 90 20 150 20
                              C210 20 190 100 300 100
                              L300 100
                              L0 100
                              Z
                            "
                            fill="#f3f4f6"
                          />

                          <circle className='shadow-lg' cx="150" cy="60" r="14" fill="#3333FF" />
                        </g>
                      </svg>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="my-2 w-full border-t border-surface-border" />
        )}
      </div>

      <div className="mx-4 mt-auto border-t border-surface-border py-4">
        <UserMenu collapsed={!isSidebarOpen} />
      </div>
    </aside>
  );
};

export default ChatSidebar;
```

## `src/components/ChatWindow.tsx`

```tsx
'use client';

import { chatAPI } from '@/services/chatAPI';
import { ChatMessage } from '@/types/ChatMessage';
import { Role } from '@/types/enums/Role';
import { useState, useRef, useEffect } from 'react';
import MessageItem from './MessageItem';
import ActionRenderer from './ActionRenderer';
import { ArrowRight, Sparkles } from 'lucide-react';

type Props = {
  isWorkspaceOpen?: boolean;
  conversationId?: string;
  onActionDetected?: (action: any) => void;
  externalInputTrigger?: string;
};

const suggestions = [
  'Tìm vé máy bay từ Hà Nội đi Đà Nẵng vào ngày mai',
  'Chính sách hoàn hủy vé',
  'Khuyến mãi vé máy bay tháng này',
];

const ChatWindow = ({ isWorkspaceOpen, conversationId, onActionDetected, externalInputTrigger }: Props) => {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isSending]);

  useEffect(() => {
    const fetchHistory = async () => {
      if (!conversationId) {
        setMessages([]);
        return;
      }

      try {
        setIsLoadingHistory(true);
        const history = await chatAPI.getHistory(conversationId);
        setMessages(history);

        const latestActionMsg = [...history]
          .reverse()
          .find((msg) => msg.action && ['flight_list', 'apply_filters'].includes(msg.action.type));

        if (latestActionMsg && onActionDetected) {
          onActionDetected(latestActionMsg.action);
        }
      } catch (error) {
        console.error(error);
      } finally {
        setIsLoadingHistory(false);
      }
    };

    fetchHistory();
  }, [conversationId, onActionDetected]);

  useEffect(() => {
    if (externalInputTrigger) {
      handleSend(externalInputTrigger);
    }
  }, [externalInputTrigger]);

  const handleSend = async (messageText?: string) => {
    const textToSend = typeof messageText === 'string' ? messageText : input;
    if (!textToSend.trim() || !conversationId) return;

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
    setIsSending(true);

    try {
      const data = await chatAPI.sendMessage(conversationId, textToSend);

      const botMsg: ChatMessage = {
        conversation_id: conversationId,
        message_id: data.message_id || (Date.now() + 1).toString(),
        content: data.content,
        role: data.role || Role.ASSISTANT,
        intent: data.intent || '',
        action: data.action || null,
        created_at: data.created_at || new Date().toISOString(),
      };

      setMessages((prev) => [...prev, botMsg]);

      if (data.action && onActionDetected) {
        onActionDetected(data.action);
      }
    } catch {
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

  const isEmptyState = !conversationId || messages.length === 0;

  return (
    <div className={`relative mx-auto flex h-full flex-col overflow-hidden bg-transparent${
          isWorkspaceOpen ? ' w-full' : ' w-[85%]'
        }`}>
      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[70%] bg-[radial-gradient(circle_at_45%_85%,rgba(244,114,182,0.18),rgba(243,244,246,0)_55%),radial-gradient(circle_at_60%_80%,rgba(99,102,241,0.14),rgba(243,244,246,0)_60%)]" />
      <div className="relative flex-1 overflow-hidden">
        {isLoadingHistory ? (
          <div className="flex h-full items-center justify-center">
            <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-primary" />
          </div>
        ) : isEmptyState ? (
          <div className="flex h-full flex-col items-center justify-center px-6">
            <Sparkles size={34} className="mb-8 text-slate-900" />
            <h2 className="text-2xl font-medium text-slate-900">Ask our Chatbot something</h2>
          </div>
        ) : (
          <div className="scrollbar-thin scrollbar-thumb-gray-200 h-full space-y-6 overflow-y-auto px-6 py-6">
            {messages.map((msg) => (
              <div key={msg.message_id} className="flex w-full flex-col">
                <MessageItem
                  role={msg.role}
                  text={msg.content}
                  timestamp={new Date(msg.created_at).toLocaleTimeString([], {
                    hour: '2-digit',
                    minute: '2-digit',
                  })}
                />

                <ActionRenderer
                  action={msg.action}
                  onViewFlightList={() => {
                    if (msg.action) {
                      onActionDetected?.(msg.action);
                    }
                  }}
                />
              </div>
            ))}

            {isSending && (
              <div className="flex items-center gap-2 text-[13px] text-slate-400 italic">
                <div className="h-4 w-4 animate-spin rounded-full border-b-2 border-slate-400" />
                AI đang xử lý...
              </div>
            )}

            <div ref={bottomRef} />
          </div>
        )}
      </div>

      <div className="relative z-10 px-6 pb-6">
        {isEmptyState && (
          <div className="mx-auto mb-7 w-full max-w-4xl">
            <p className="mb-3 text-sm font-medium text-slate-700">
              Suggestions on what to ask Chatbot
            </p>

            <div className="flex flex-wrap gap-3">
              {suggestions.map((item) => (
                <button
                  key={item}
                  onClick={() => setInput(item)}
                  className="
                    rounded-xl
                    border border-white/70
                    bg-white/60
                    px-4 py-3
                    text-left text-sm text-slate-900
                    shadow-sm
                    backdrop-blur
                    transition-all
                    hover:bg-white
                    hover:shadow-md
                  "
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="mx-auto flex w-full max-w-4xl items-center rounded-lg border border-slate-300 bg-white">
          <input
            className="flex-1 bg-transparent px-4 py-4 text-sm text-slate-800 outline-none disabled:cursor-not-allowed disabled:opacity-60"
            placeholder={
              conversationId
                ? 'Ask me anything about your journey...'
                : 'Chọn một cuộc hội thoại...'
            }
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleSend()}
            disabled={!conversationId || isLoadingHistory || isSending}
          />

          <button
            onClick={() => handleSend()}
            disabled={!conversationId || isLoadingHistory || isSending || !input.trim()}
            className="mr-3 flex h-10 w-10 shrink-0 items-center justify-center text-slate-400 transition hover:text-primary disabled:cursor-not-allowed disabled:opacity-40"
          >
            <ArrowRight size={28} />
          </button>
        </div>
      </div>
    </div>
  );
};

export default ChatWindow;
```

## `src/components/FlightListContainer.tsx`

```tsx
'use client';

import { useEffect, useState, useMemo } from 'react';
import FlightOfferCard from './FlightOfferCard';
import { FlightOffer } from '@/types/FlightOffer';
import { chatAPI } from '@/services/chatAPI';
import { Heart, Scale, Loader2 } from 'lucide-react';

type Props = {
  conversationId: string;
  searchId: string;
  activeTab: 'VN' | 'VJ' | 'QH';
  onAskAI: (prompt: string) => void;
  onCompareComplete?: (botResponse: any) => void;
};

const FlightListContainer = ({
  conversationId,
  searchId,
  activeTab,
  onAskAI,
  onCompareComplete,
}: Props) => {
  const [allFlights, setAllFlights] = useState<FlightOffer[]>([]);
  const [loading, setLoading] = useState(true);
  const [isComparing, setIsComparing] = useState(false);
  const [isExpired, setIsExpired] = useState(false);
  const [selectedFlights, setSelectedFlights] = useState<string[]>([]);

  useEffect(() => {
    const fetchFlights = async () => {
      if (!searchId) return;
      try {
        setLoading(true);
        setIsExpired(false);
        const data = await chatAPI.getCachedFlights(searchId);
        setAllFlights(data.flights || []);
        setSelectedFlights([]);
      } catch (error: any) {
        if (error.response?.status === 410) {
          setIsExpired(true);
        } else {
          console.error('Lỗi lấy vé:', error);
        }
      } finally {
        setLoading(false);
      }
    };
    fetchFlights();
  }, [searchId]);

  const displayedFlights = useMemo(() => {
    if (!allFlights || allFlights.length === 0) return [];

    return allFlights.filter((flight) => {
      if (flight.airlines && flight.airlines.length > 0) {
        return flight.airlines.includes(activeTab);
      }
      const firstItinerary = flight.itineraries?.[0];
      const carrierCode =
        firstItinerary?.flightNumber?.substring(0, 2)?.toUpperCase() ||
        firstItinerary?.segmentDetails?.[0]?.carrierCode;
      return carrierCode === activeTab;
    });
  }, [allFlights, activeTab]);

  const toggleFlightSelection = (flightId: string) => {
    setSelectedFlights((prev) => {
      if (prev.includes(flightId)) {
        return prev.filter((id) => id !== flightId);
      }
      if (prev.length >= 3) {
        alert('Chỉ được chọn tối đa 3 chuyến bay cùng lúc để so sánh!');
        return prev;
      }
      return [...prev, flightId];
    });
  };

  const handleCompare = () => {
    if (selectedFlights.length === 0) return;

    setIsComparing(true);
    
    const flightDetails = selectedFlights.map((id, index) => {
      const flight = allFlights.find((f) => (f.id || (f as any).offerId) === id);
      
      if (flight) {
        const firstItinerary = flight.itineraries?.[0];
        
        const flightNumber = firstItinerary?.flightNumber;
        const carrierCode = firstItinerary?.segmentDetails?.[0]?.carrierCode;
        const displayCode = flightNumber || carrierCode || 'Chuyến bay';
        
        return `${index + 1}. Vé ${displayCode} <!-- MÃ HỆ THỐNG: ${id} -->`;
      }
      
      return `- <!-- MÃ HỆ THỐNG: ${id} -->`;
    });

    const promptMessage = `Hãy phân tích chi tiết và so sánh ưu nhược điểm của các chuyến bay tôi vừa chọn dưới đây:\n\n${flightDetails.join('\n')}\n\n`;
    
    onAskAI(promptMessage);

    setSelectedFlights([]);
    setIsComparing(false);
  };

  const handleSave = async () => {
      if (selectedFlights.length === 0) return;
      
      try {
        await Promise.all(selectedFlights.map(async (id) => {
          const flight = allFlights.find((f) => (f.id || (f as any).offerId) === id);
          if (flight) {
            const firstItinerary = flight.itineraries?.[0];
            const flightNumber = firstItinerary?.flightNumber;
            
            if (flightNumber) {
              await chatAPI.saveFlight(conversationId, searchId, flightNumber);
            }
          }
        }));

        alert(`Đã lưu thành công ${selectedFlights.length} vé vào danh sách yêu thích!`);
        setSelectedFlights([]);
        
      } catch (error) {
        console.error('Lỗi khi lưu vé:', error);
        alert('Có lỗi xảy ra khi lưu vé, vui lòng thử lại.');
      }
    };

  if (loading) {
    return (
      <div className="flex h-full flex-col items-center justify-center space-y-4">
        <div className="h-10 w-10 animate-spin rounded-full border-4 border-blue-200 border-t-blue-600"></div>
        <p className="animate-pulse text-sm font-medium text-slate-500">
          Đang tải chuyến bay...
        </p>
      </div>
    );
  }

  if (isExpired) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="max-w-md rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <p className="text-lg font-bold text-amber-800">⏳ Phiên tìm kiếm đã hết hạn</p>
          <p className="mt-2 text-sm text-amber-700">
            Giá vé có thể đã thay đổi. Vui lòng yêu cầu AI tìm kiếm lại.
          </p>
        </div>
      </div>
    );
  }

  if (displayedFlights.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-center">
        <div className="rounded-2xl border border-slate-100 bg-white p-8 shadow-sm">
          <span className="text-4xl">📭</span>
          <p className="mt-4 font-semibold text-slate-700">Không có chuyến bay</p>
          <p className="mt-1 text-sm text-slate-500">
            Hãng bay này không có vé phù hợp với yêu cầu của bạn.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="relative flex flex-col gap-2 pb-24">
      {displayedFlights.map((flight, idx) => {
        const flightId = flight.id || `flight-${idx}`;
        const isSelected = selectedFlights.includes(flightId);

        return (
          <div
            key={flightId}
            className={`flex items-center gap-3 rounded-xl border p-2 transition-all duration-200 ${
              isSelected
                ? 'border-blue-400 bg-blue-50 shadow-sm'
                : 'border-transparent bg-transparent hover:bg-slate-50'
            }`}
          >
            <div
              className="flex h-full cursor-pointer items-center justify-center pl-2"
              onClick={() => toggleFlightSelection(flightId)}
            >
              <input
                type="checkbox"
                className="pointer-events-none h-5 w-5 cursor-pointer rounded border-gray-300 text-blue-600 focus:ring-blue-500"
                checked={isSelected}
                readOnly
              />
            </div>

            <div className="w-full flex-1 overflow-hidden">
              <FlightOfferCard flight={flight} onAskAI={onAskAI} />
            </div>
          </div>
        );
      })}

      {selectedFlights.length > 0 && (
        <div className="animate-fade-in-up fixed bottom-4 left-1/2 z-50 flex w-max -translate-x-1/2 items-center gap-4 sm:gap-5 rounded-2xl bg-[#1e293b] px-4 sm:px-5 py-3 shadow-2xl ring-1 ring-white/10">
          
          <div className="flex items-center gap-3">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600 text-sm font-bold text-white shadow-sm">
              {selectedFlights.length}
            </span>
            <span className="whitespace-nowrap text-sm font-medium text-slate-200">
              vé được chọn
            </span>
          </div>

          <div className="h-6 w-px bg-slate-700"></div>

          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              handleSave();
            }}
            className="group flex items-center gap-2 whitespace-nowrap rounded-lg px-2 py-1.5 text-sm font-medium text-slate-300 transition-colors hover:bg-slate-700 hover:text-white"
          >
            <Heart size={18} strokeWidth={2.5} className="transition-transform group-hover:scale-110" />
            <span className="hidden sm:inline">Lưu vé</span>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              handleCompare();
            }}
            disabled={isComparing}
            className={`flex items-center gap-2 whitespace-nowrap rounded-xl px-5 py-2.5 text-sm font-bold text-white shadow-md transition-all duration-200 ${
              isComparing 
                ? 'cursor-not-allowed bg-slate-600' 
                : 'bg-blue-600 hover:-translate-y-0.5 hover:bg-blue-500 hover:shadow-blue-500/30'
            }`}
          >
            {isComparing ? (
              <Loader2 size={18} className="animate-spin" />
            ) : (
              <Scale size={18} strokeWidth={2.5} />
            )}
            <span>{isComparing ? 'Đang gửi...' : 'Phân tích so sánh'}</span>
          </button>
        </div>
      )}
    </div>
  );
};

export default FlightListContainer;
```

## `src/components/FlightOfferCard.tsx`

```tsx
'use client';

import { FlightOffer } from '@/types/FlightOffer';
import React from 'react';
import { Plane, Briefcase, BaggageClaim, AlertCircle, Clock, Sparkles } from 'lucide-react';

type Props = {
  flight: FlightOffer;
  onAskAI: (prompt: string) => void;
};

const FlightOfferCard: React.FC<Props> = ({ flight, onAskAI }) => {
  const formatTime = (time: string) => {
    if (!time) return '--:--';
    return new Date(time).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
  };

  // 🌟 CẬP NHẬT: Tự động quy đổi giá tiền sang VND
  const formatPrice = (price: number, currency: string) => {
    let finalPrice = price;
    
    // Tỷ giá giả định (Bạn có thể điều chỉnh hoặc truyền từ API/Config vào)
    const USD_TO_VND_RATE = 25450; 

    // Nếu tiền tệ không phải VND, tự động quy đổi (Ví dụ mặc định ngoại tệ là USD)
    if (currency && currency.toUpperCase() !== 'VND') {
      finalPrice = price * USD_TO_VND_RATE;
    }

    return new Intl.NumberFormat('vi-VN', { 
      style: 'currency', 
      currency: 'VND',
      maximumFractionDigits: 0 // Bỏ số thập phân cho chuẩn tiền Việt
    }).format(finalPrice);
  };

  const formatDuration = (ptString: string) => {
    if (!ptString) return '--';
    return ptString.replace('PT', '').replace('H', 'h ').replace('M', 'm').toLowerCase();
  };

  // Vẫn giữ lại flightNumbers để AI hiển thị trong câu trả lời cho tự nhiên
  const allFlightNumbers = flight.itineraries?.map((it) => it.flightNumber).join(' và ') || '';

  return (
    <div className="group relative flex w-full flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm transition-all duration-300 hover:-translate-y-0.5 hover:border-blue-300 hover:shadow-lg sm:flex-row">
      {/* CỘT TRÁI: CHI TIẾT CHUYẾN BAY */}
      <div className="flex flex-1 flex-col justify-center p-5 sm:p-6">
        <div className="flex flex-col gap-6">
          {flight.itineraries?.map((itinerary, index) => {
            const segments = itinerary.segmentDetails || [];
            const layovers = segments.filter((seg) => seg.layoverTime);
            const hasCodeshare = segments.some((seg) => seg.isCodeshare);

            return (
              <div key={index} className="flex flex-col relative">
                {/* Hiển thị nhãn Chiều đi / Chiều về nếu là khứ hồi */}
                {flight.itineraries.length > 1 && (
                  <span className="mb-3 flex items-center gap-1.5 text-[11px] font-bold tracking-widest text-blue-600/80 uppercase">
                    {index === 0 ? <Plane className="h-3 w-3 -rotate-45" /> : <Plane className="h-3 w-3 rotate-45" />}
                    {index === 0 ? 'Chiều đi' : 'Chiều về'}
                  </span>
                )}

                <div className="flex flex-row items-center justify-between gap-2">
                  {/* Nơi đi */}
                  <div className="flex w-15 flex-col items-start sm:w-20">
                    <p className="text-2xl font-bold tracking-tight text-slate-900">
                      {formatTime(itinerary.departure.at)}
                    </p>
                    <p className="mt-0.5 text-sm font-semibold text-slate-500">
                      {itinerary.departure.iata}
                    </p>
                  </div>

                  {/* Thông tin đường bay */}
                  <div className="flex flex-1 flex-col items-center px-2">
                    <div className="mb-1.5 flex items-center gap-1 text-[11px] font-medium text-slate-500">
                      <Clock className="h-3 w-3" />
                      {formatDuration(itinerary.duration)}
                    </div>

                    {/* Timeline */}
                    <div className="relative flex w-full items-center py-2">
                      <div className="h-[2px] w-full rounded-full bg-slate-200 group-hover:bg-blue-100 transition-colors"></div>
                      <div className="absolute left-1/2 flex -translate-x-1/2 items-center justify-center bg-white px-2">
                        <Plane className="h-4 w-4 text-blue-400 group-hover:text-blue-500 transition-colors" />
                      </div>
                    </div>

                    <span className="mt-1 text-center text-[11px] font-semibold text-slate-500">
                      {itinerary.stops === 0 ? 'Bay thẳng' : <span className="text-amber-500">{`${itinerary.stops} điểm dừng`}</span>}
                    </span>

                    {/* Badge Flight Number */}
                    <span className="mt-2 rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-bold tracking-wider text-slate-600">
                      {itinerary.flightNumber}
                    </span>

                    {/* THỜI GIAN NỐI CHUYẾN */}
                    {layovers.length > 0 && (
                      <div className="mt-2 flex flex-wrap justify-center gap-1">
                        {layovers.map((layover, idx) => (
                          <span
                            key={idx}
                            className="flex items-center gap-1 rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700"
                          >
                            <Clock className="h-2.5 w-2.5" /> Dừng {layover.layoverTime} tại {layover.arrival.iata}
                          </span>
                        ))}
                      </div>
                    )}

                    {/* CẢNH BÁO CODESHARE */}
                    {hasCodeshare && (
                      <div className="mt-1.5 flex justify-center">
                        <span
                          className="flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium text-slate-600"
                          title="Chuyến bay được khai thác bởi hãng hàng không đối tác"
                        >
                          <AlertCircle className="h-2.5 w-2.5" /> Bay liên danh
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Nơi đến */}
                  <div className="flex w-15 flex-col items-end sm:w-20">
                    <p className="text-2xl font-bold tracking-tight text-slate-900">
                      {formatTime(itinerary.arrival.at)}
                    </p>
                    <p className="mt-0.5 text-sm font-semibold text-slate-500">
                      {itinerary.arrival.iata}
                    </p>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Thông tin Hành lý */}
        <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
          <div className="flex items-center gap-1.5 rounded-lg bg-slate-50 px-2.5 py-1.5 text-[12px] font-medium text-slate-600 border border-slate-100">
            <Briefcase className="h-3.5 w-3.5 text-slate-600" />
            <span>Xách tay: <span className="font-semibold text-slate-700">{flight.cabinBaggage || 'Không rõ'}</span></span>
          </div>
          <div className="flex items-center gap-1.5 rounded-lg bg-slate-50 px-2.5 py-1.5 text-[12px] font-medium text-slate-600 border border-slate-100">
            <BaggageClaim className="h-3.5 w-3.5 text-slate-600" />
            <span>Ký gửi: <span className="font-semibold text-slate-700">{flight.checkedBaggage || 'Không có'}</span></span>
          </div>
        </div>
      </div>

      {/* CỘT PHẢI: GIÁ TIỀN & ACTION */}
      <div className="flex flex-col items-center justify-center bg-slate-50/50 p-5 sm:w-64 border-t sm:border-t-0 sm:border-l border-slate-100">
        <div className="mb-2 flex flex-col items-center text-center">
          <span className="text-[14px] font-bold tracking-widest text-black uppercase">
            {flight.cabin || 'Phổ thông'}
          </span>
          {flight.fareOption && (
            <span className="mt-0.5 inline-block rounded-full bg-blue-100/50 px-2 py-0.5 text-[12px] font-semibold text-blue-600">
              Gói {flight.fareOption}
            </span>
          )}
        </div>

        <p className="text-2xl font-extrabold text-rose-500 tracking-tight">
          {formatPrice(flight.price, flight.currency)}
        </p>

        {/* TÁCH THUẾ PHÍ CHI TIẾT */}
        {/* {(flight.basePrice > 0 || flight.taxAndFees > 0) && (
          <div className="mt-3 w-full space-y-1.5 rounded-lg bg-white p-2.5 text-[12px] font-medium text-slate-500 shadow-sm border border-slate-100">
            <div className="flex justify-between items-center">
              <span>Giá vé cơ bản</span>
              <span className="text-slate-700">{formatPrice(flight.basePrice, flight.currency)}</span>
            </div>
            <div className="flex justify-between items-center">
              <span>Thuế & Phí</span>
              <span className="text-slate-700">{formatPrice(flight.taxAndFees, flight.currency)}</span>
            </div>
          </div>
        )} */}

        <button
          onClick={(e) => {
            e.stopPropagation();
            onAskAI(
              `Phân tích ưu nhược điểm và hành lý của chuyến bay ${allFlightNumbers} (Hãng: ${
                flight.airlines?.join(', ') || 'N/A'
              }).`
            );
          }}
          className="group/btn mt-5 flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-blue-50 to-indigo-50 px-4 py-3 text-sm font-bold text-blue-700 transition-all duration-300 hover:from-blue-600 hover:to-indigo-600 hover:text-white hover:shadow-md hover:shadow-blue-200"
        >
          <Sparkles className="h-4 w-4 text-blue-500 group-hover/btn:text-white transition-colors" />
          Hỏi AI chuyến này
        </button>
      </div>
    </div>
  );
};

export default FlightOfferCard;
```

## `src/components/MessageItem.tsx`

```tsx
'use client';

import React from 'react';
import { Role } from '@/types/enums/Role';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Bot, User } from 'lucide-react';

export interface MessageItemProps {
  role: Role;
  text: string;
  timestamp?: string;
  isTyping?: boolean;
}

const MessageItem: React.FC<MessageItemProps> = ({ role, text, timestamp, isTyping }) => {
  const isUser = String(role).toLowerCase() === 'user';

  const displayText = text.replace(/<!--[\s\S]*?-->/g, '').trim();

  if (!displayText && !isTyping) return null;

  return (
    <div className={`mb-5 flex w-full ${isUser ? 'flex-row-reverse' : 'flex-row'}`}>
      
      {/* Avatar */}
      <div 
        className={`relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full shadow-sm ${
          isUser ? 'ml-3 text-black bg-white' : 'mr-3 text-white bg-primary'
        }`}
      >
        {isUser ? <User size={20} strokeWidth={2.5} /> : <Bot size={20} strokeWidth={2.5} />}
      </div>

      <div className={`flex max-w-[85%] sm:max-w-[75%] flex-col ${isUser ? 'items-end' : 'items-start'}`}>
        <div
          className={`rounded-2xl px-5 py-3 shadow-sm overflow-hidden ${
            isUser
              ? 'rounded-tr-sm bg-primary text-white'
              : 'rounded-tl-sm border border-surface-border bg-surface-muted text-slate-800'
          }`}
        >
          {isTyping ? (
            <div className="flex items-center gap-1.5 py-1">
              <span className="h-2 w-2 animate-bounce rounded-full bg-slate-400 [animation-delay:-0.3s]"></span>
              <span className="h-2 w-2 animate-bounce rounded-full bg-slate-400 [animation-delay:-0.15s]"></span>
              <span className="h-2 w-2 animate-bounce rounded-full bg-slate-400"></span>
            </div>
          ) : (
            <div className={`text-[16px] leading-relaxed ${isUser ? 'text-white' : 'text-slate-800'}`}>
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  p: ({ node, ...props }) => <p className="mb-3 last:mb-0" {...props} />,
                  strong: ({ node, ...props }) => <strong className="font-semibold" {...props} />,
                  a: ({ node, ...props }) => (
                    <a
                      target="_blank"
                      rel="noopener noreferrer"
                      className={`break-all underline underline-offset-2 ${isUser ? 'text-blue-200 hover:text-white' : 'text-primary hover:text-primary-hover'}`}
                      {...props}
                    />
                  ),
                  ul: ({ node, ...props }) => <ul className="mb-3 list-outside list-disc pl-5" {...props} />,
                  ol: ({ node, ...props }) => <ol className="mb-3 list-outside list-decimal pl-5" {...props} />,
                  li: ({ node, ...props }) => <li className="mb-1" {...props} />,
                  blockquote: ({ node, ...props }) => (
                    <blockquote
                      className={`my-2 border-l-4 pl-3 italic ${isUser ? 'border-blue-300' : 'border-slate-300 text-slate-600'}`}
                      {...props}
                    />
                  ),
                  
                  // ==========================================
                  // TÙY BIẾN HIỂN THỊ BẢNG (TABLE) CỰC ĐẸP
                  // ==========================================
                  table: ({ node, ...props }) => (
                    <div className={`my-4 w-full overflow-x-auto rounded-xl border shadow-sm ${
                      isUser ? 'border-white/20 bg-white/10' : 'border-slate-200 bg-white'
                    }`}>
                      <table className="w-full text-left text-[16px]" {...props} />
                    </div>
                  ),
                  thead: ({ node, ...props }) => (
                    <thead className={isUser ? 'bg-white/10' : 'bg-slate-50'} {...props} />
                  ),
                  th: ({ node, ...props }) => (
                    <th 
                      className={`border-b px-4 py-3 font-semibold whitespace-nowrap ${
                        isUser ? 'border-white/20 text-white' : 'border-slate-200 text-slate-700'
                      }`} 
                      {...props} 
                    />
                  ),
                  td: ({ node, ...props }) => (
                    <td 
                      className={`border-b px-4 py-3 align-top last:border-b-0 ${
                        isUser ? 'border-white/10' : 'border-slate-100'
                      }`} 
                      {...props} 
                    />
                  ),
                }}
              >
                {displayText}
              </ReactMarkdown>
            </div>
          )}
        </div>
        {timestamp && (
          <span className="mt-1.5 px-1 text-[14px] font-medium text-slate-400">{timestamp}</span>
        )}
      </div>
    </div>
  );
};

export default MessageItem;
```

## `src/components/SavedFlightsPanel.tsx`

```tsx
'use client';

import { useEffect, useState } from 'react';
import { X, Heart, Loader2 } from 'lucide-react';
import { FlightOffer } from '@/types/FlightOffer';
import { chatAPI } from '@/services/chatAPI';
import FlightOfferCard from './FlightOfferCard';

type Props = {
  isOpen: boolean;
  onClose: () => void;
  conversationId: string;
  onAskAI: (prompt: string) => void;
};

export default function SavedFlightsPanel({ isOpen, onClose, conversationId, onAskAI }: Props) {
  const [flights, setFlights] = useState<FlightOffer[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    if (isOpen && conversationId) {
      const fetchSavedFlights = async () => {
        setIsLoading(true);
        try {
          const data = await chatAPI.getSavedFlights(conversationId);
          setFlights(data.flights || []);
        } catch (error) {
          console.error('Lỗi khi lấy giỏ hàng:', error);
        } finally {
          setIsLoading(false);
        }
      };
      fetchSavedFlights();
    }
  }, [isOpen, conversationId]);

  if (!isOpen) return null;

  return (
    <div className="absolute inset-0 z-50 flex justify-end bg-slate-900/20 backdrop-blur-sm transition-all duration-300">
      {/* Nền bấm để đóng */}
      <div className="absolute inset-0 cursor-pointer" onClick={onClose} />

      {/* Panel nội dung */}
      <div className="relative flex h-full w-full max-w-xl flex-col bg-surface-muted shadow-2xl animate-in slide-in-from-right-full duration-300">
        
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-4">
          <div className="flex items-center gap-2 text-rose-500">
            <Heart size={22} className="fill-rose-500" />
            <h2 className="text-xl font-bold text-slate-800">Vé đã lưu</h2>
            <span className="ml-2 rounded-full bg-rose-100 px-2.5 py-0.5 text-sm font-bold text-rose-600">
              {flights.length}
            </span>
          </div>
          <button
            onClick={onClose}
            className="rounded-full bg-slate-100 p-2 text-slate-500 transition hover:bg-slate-200 hover:text-slate-800"
          >
            <X size={20} />
          </button>
        </div>

        {/* Nội dung danh sách */}
        <div className="scrollbar-hide flex-1 overflow-y-auto p-6">
          {isLoading ? (
            <div className="flex h-full flex-col items-center justify-center text-slate-500">
              <Loader2 size={32} className="mb-4 animate-spin text-rose-400" />
              <p>Đang tải giỏ hàng...</p>
            </div>
          ) : flights.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center">
              <Heart size={48} className="mb-4 text-slate-200" />
              <p className="font-medium text-slate-600">Chưa có chuyến bay nào được lưu.</p>
              <p className="mt-1 text-sm text-slate-400">Bạn có thể chọn và lưu các chuyến bay ưng ý từ danh sách tìm kiếm.</p>
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              {flights.map((flight, idx) => (
                <div key={flight.id || idx} className="relative">
                  <FlightOfferCard 
                    flight={flight} 
                    onAskAI={(prompt) => {
                      onAskAI(prompt);
                      onClose(); // Đóng giỏ hàng khi user bấm hỏi AI
                    }} 
                  />
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
```

## `src/components/ui/Button.tsx`

```tsx
import { ButtonHTMLAttributes, ReactNode } from 'react';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'outline' | 'icon' | 'ghost';
  children: ReactNode;
}

export const Button = ({
  variant = 'primary',
  className = '',
  children,
  disabled,
  ...props
}: ButtonProps) => {
  const baseStyle = 'transition-all focus:outline-none flex items-center justify-center';

  const variants = {
    primary:
      'w-full rounded-3xl bg-primary px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-primary-hover focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-70 disabled:cursor-not-allowed',
    outline:
      'w-full gap-3 rounded-3xl border border-gray-300 bg-gray-50 px-4 py-3 text-sm font-semibold text-gray-900 shadow-sm hover:bg-gray-100',
    icon: 'p-1 text-white/50 hover:text-white',
    ghost: 'text-white/50 hover:text-white',
  };

  return (
    <button
      className={`${baseStyle} ${variants[variant]} ${className}`}
      disabled={disabled}
      {...props}
    >
      {children}
    </button>
  );
};
```

## `src/components/ui/Input.tsx`

```tsx
import { forwardRef, InputHTMLAttributes, ReactNode } from 'react';

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  icon?: ReactNode;
  onIconClick?: () => void;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ label, id, icon, onIconClick, className = '', ...props }, ref) => {
    return (
      <div className={`relative space-y-2 ${className}`}>
        <label htmlFor={id} className="block text-[12px] font-medium tracking-wide text-gray-700">
          {label}
        </label>
        <div className="relative">
          <input
            id={id}
            ref={ref}
            className="border-surface-border bg-surface-muted focus:border-primary focus:ring-primary block w-full rounded-xl border px-4 py-3 text-sm text-gray-900 transition-all outline-none placeholder:text-gray-400 focus:ring-1"
            {...props}
          />
          {icon && (
            <button
              type="button"
              onClick={onIconClick}
              className="absolute top-1/2 right-4 -translate-y-1/2 text-gray-400 transition-colors hover:text-gray-600 focus:outline-none"
            >
              {icon}
            </button>
          )}
        </div>
      </div>
    );
  }
);
Input.displayName = 'Input';
```

## `src/components/ui/MarkdownRenderer.tsx`

```tsx
'use client';

import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

type Props = {
  content: string;
};

const MarkdownRenderer: React.FC<Props> = ({ content }) => {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        // Tùy biến Text bình thường
        p: ({ node, ...props }) => <p className="mb-3 text-slate-700 leading-relaxed" {...props} />,
        
        // Tùy biến Danh sách
        ul: ({ node, ...props }) => <ul className="mb-4 ml-6 list-outside list-disc space-y-2 text-slate-700" {...props} />,
        li: ({ node, ...props }) => <li className="pl-1" {...props} />,
        
        // Tùy biến In đậm
        strong: ({ node, ...props }) => <strong className="font-bold text-slate-900" {...props} />,

        // 🌟 TÙY BIẾN BẢNG (TABLE) CỰC ĐẸP
        table: ({ node, ...props }) => (
          <div className="my-5 w-full overflow-x-auto rounded-xl border border-slate-200 shadow-sm">
            <table className="w-full text-left text-[16px]" {...props} />
          </div>
        ),
        thead: ({ node, ...props }) => (
          <thead className="bg-slate-50 text-slate-600" {...props} />
        ),
        th: ({ node, ...props }) => (
          <th className="border-b border-slate-200 px-4 py-3 font-semibold whitespace-nowrap" {...props} />
        ),
        td: ({ node, ...props }) => (
          <td className="border-b border-slate-100 px-4 py-3 align-top text-slate-700 last:border-b-0" {...props} />
        ),
      }}
    >
      {content}
    </ReactMarkdown>
  );
};

export default MarkdownRenderer;
```

## `src/components/UserMenu.tsx`

```tsx
'use client';

import { useAuth } from '@/context/AuthContext';
import Link from 'next/link';
import { LogOut } from 'lucide-react';

type UserMenuProps = {
  collapsed?: boolean;
};

export default function UserMenu({ collapsed = false }: UserMenuProps) {
  const { user, logout, isLoading } = useAuth();

  if (isLoading) return <div className="h-10 w-20 animate-pulse rounded bg-slate-200"></div>;

  if (collapsed) {
    return (
      <div
        className="flex cursor-pointer justify-center rounded-xl p-2 hover:bg-slate-200"
        title={user?.full_name}
      >
        <div className="flex h-9 w-9 items-center justify-center rounded-full bg-primary text-[11px] font-bold uppercase text-white shadow-sm">
          {user?.full_name?.[0] || 'U'}
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <Link
        href="/login"
        className="flex w-full justify-center rounded-xl bg-primary px-4 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-primary-hover"
      >
        Đăng nhập
      </Link>
    );
  }

  return (
    <div className="flex items-center gap-3">
      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-primary text-[12px] font-bold uppercase text-white shadow-sm">
        {user.full_name ? user.full_name[0] : 'U'}
      </div>
      <div className="flex-1 overflow-hidden">
        <p className="truncate text-[13px] font-semibold text-slate-800">{user.full_name || 'Người dùng'}</p>
        <p className="truncate text-[11px] text-slate-500">{user.email}</p>
      </div>
      <button
        onClick={logout}
        title="Đăng xuất"
        className="
          flex items-center gap-1.5
          rounded-xl
          border border-slate-200
          bg-white/70
          px-3 py-2
          text-[12px] font-semibold text-slate-600
          shadow-sm
          backdrop-blur
          transition-all
          hover:border-brand-pink/30
          hover:bg-brand-pink/10
          hover:text-brand-pink
          active:scale-95
        "
      >
        <LogOut size={14} />
        <span>Log out</span>
      </button>
    </div>
  );
}
```

## `src/context/AuthContext.tsx`

```tsx
'use client';

import { createContext, useContext, useEffect, useState, ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import api from '@/utils/api';
import { User } from '@/types/Auth';

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, full_name: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider = ({ children }: { children: ReactNode }) => {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const router = useRouter();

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
        logout();
      } finally {
        setIsLoading(false);
      }
    };
    initAuth();
  }, []);

  const login = async (email: string, password: string) => {
    const formData = new FormData();
    formData.append('username', email);
    formData.append('password', password);

    const { data } = await api.post('/auth/login', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });

    localStorage.setItem('accessToken', data.access_token);
    const userRes = await api.get<User>('/auth/me');
    setUser(userRes.data);
    router.push('/');
  };

  const signup = async (email: string, password: string, full_name: string) => {
    await api.post('/auth/register', {
      email,
      password,
      full_name,
    });

    await login(email, password);
  };

  const logout = () => {
    localStorage.removeItem('accessToken');
    setUser(null);
    router.push('/login');
  };

  return (
    <AuthContext.Provider value={{ user, isLoading, login, signup, logout }}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within an AuthProvider');
  return context;
};
```

## `src/services/chatAPI.ts`

```typescript
import { ChatMessage } from '@/types/ChatMessage';
import { FlightOffer } from '@/types/FlightOffer';
import api from '@/utils/api';

export const chatAPI = {
  getHistory: async (conversationId: string) => {
    const res = await api.get<ChatMessage[]>(`/conversations/${conversationId}/messages`);
    return res.data;
  },

  sendMessage: async (conversationId: string, content: string) => {
    const res = await api.post(`/conversations/${conversationId}/messages`, {
      message: content,
    });
    return res.data;
  },

  createConversation: async (title: string = 'New Chat') => {
    const res = await api.post('/conversations/', { title });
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
  
  getSavedFlights: async (threadId: string) => {
    const res = await api.get<{ flights: FlightOffer[] }>(`/flights/saved/${threadId}`);
    return res.data;
  },
};
```

## `src/types/Auth.ts`

```typescript
export interface User {
  id: string;
  email: string;
  full_name?: string;
  is_active: boolean;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
}
```

## `src/types/ChatMessage.ts`

```typescript
import { Role } from './enums/Role';
import { ComponentType } from './enums/ComponentType';

export interface FlightListPayload {
  search_id: string;
}

export interface ErrorPayload {
  msg: string;
}

export type ChatAction =
  | { type: ComponentType.FLIGHT_LIST | 'flight_list'; payload: FlightListPayload }
  | { type: ComponentType.ERROR | 'error'; payload: ErrorPayload };

export interface ChatMessage {
  conversation_id: string;
  message_id: string;
  role: Role;
  content: string;
  intent: string;
  action: ChatAction | null;
  created_at: string;
}
```

## `src/types/Conversation.ts`

```typescript
export type Conversation = {
  id: string;
  user_id: string;
  title: string;
  created_at: string;
  updated_at: string;
};
```

## `src/types/enums/ChatIntent.ts`

```typescript
export enum ChatIntent {
  GREETING = 'greeting',
  SEARCH_FLIGHT = 'search_flight',
  BOOK_TICKET = 'book_ticket',
  PROVIDE_INFO = 'provide_info',
  FILTER_RESULT = 'filter_result',
  COMPARE_FLIGHTS = 'compare_flights',
  ASK_DETAIL = 'ask_detail',
  GENERAL_QUESTION = 'general_question',
  OUT_OF_SCOPE = 'out_of_scope',
}
```

## `src/types/enums/ComponentType.ts`

```typescript
export enum ComponentType {
  NONE = 'none',
  DATE_PICKER = 'date_picker',
  FLIGHT_LIST = 'flight_list',
  CONFIRM_FORM = 'confirm_form',
  ERROR = 'ERROR',
}
```

## `src/types/enums/Role.ts`

```typescript
export enum Role {
  USER = 'user',
  ASSISTANT = 'assistant',
  SYSTEM = 'system',
}
```

## `src/types/FlightOffer.ts`

```typescript
// Nơi đi/Nơi đến
export interface FlightEndpoint {
  iata: string;
  city?: string; // Có thể optional vì bên trong segmentDetails không map city
  at: string;
  terminal: string;
}

// Chi tiết từng chặng bay (segment)
export interface SegmentDetail {
  carrierCode: string;
  operatingCarrier: string;
  isCodeshare: boolean;
  flightNumber: string;
  aircraft: string;
  duration: string;
  layoverTime?: string;
  cabin: string;
  bookingClass: string;
  fareBasis: string;
  departure: FlightEndpoint;
  arrival: FlightEndpoint;
}

// Thông tin 1 chiều bay (có thể gồm nhiều chặng/segments)
export interface Itinerary {
  duration: string;
  stops: number;
  flightNumber: string;
  departure: FlightEndpoint;
  arrival: FlightEndpoint;
  segmentDetails: SegmentDetail[];
}

// Cấu trúc tổng thể của 1 vé
export interface FlightOffer {
  id: string;
  price: number;
  basePrice: number;
  taxAndFees: number;
  currency: string;
  cabin: string;
  fareOption: string;
  bookableSeats: number | string;
  lastTicketingDate: string;
  validatingAirline: string;
  checkedBaggage: string;
  cabinBaggage: string;
  airlines: string[];
  itineraries: Itinerary[];
}
```

## `src/utils/api.ts`

```typescript
import axios from 'axios';

const api = axios.create({
  baseURL: process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000/api/v1',
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use(
  (config) => {
    if (typeof window !== 'undefined') {
      const token = localStorage.getItem('accessToken');
      if (token) {
        config.headers.Authorization = `Bearer ${token}`;
      }
    }
    return config;
  },
  (error) => Promise.reject(error)
);

export default api;
```

## `tsconfig.json`

```json
{
  "compilerOptions": {
    "target": "ES2017",
    "lib": ["dom", "dom.iterable", "esnext"],
    "allowJs": true,
    "skipLibCheck": true,
    "strict": true,
    "noEmit": true,
    "esModuleInterop": true,
    "module": "esnext",
    "moduleResolution": "bundler",
    "resolveJsonModule": true,
    "isolatedModules": true,
    "jsx": "react-jsx",
    "incremental": true,
    "plugins": [
      {
        "name": "next"
      }
    ],
    "paths": {
      "@/*": ["./src/*"]
    }
  },
  "include": [
    "next-env.d.ts",
    "**/*.ts",
    "**/*.tsx",
    ".next/types/**/*.ts",
    ".next/dev/types/**/*.ts",
    "**/*.mts"
  ],
  "exclude": ["node_modules"]
}
```
