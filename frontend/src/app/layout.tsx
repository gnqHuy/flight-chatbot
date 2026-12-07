/** Layout gốc của ứng dụng: font, AuthProvider, khung AppShell và toaster. */
import type { Metadata } from 'next';
import { Geist, Geist_Mono } from 'next/font/google';
import './globals.css';
import { AuthProvider } from '@/context/AuthContext';
import AppShell from '@/components/AppShell';
import AppToaster from '@/components/ui/AppToaster';

import { Inter, Lora, Fira_Code } from 'next/font/google';

const fontSans = Inter({
  subsets: ['latin', 'vietnamese'],
  variable: '--font-app-sans',
});

const fontSerif = Lora({
  subsets: ['latin', 'vietnamese'],
  variable: '--font-app-serif',
});

const fontMono = Fira_Code({
  subsets: ['latin'],
  variable: '--font-app-mono',
});

const geistSans = Geist({
  variable: '--font-geist-sans',
  subsets: ['latin'],
});

const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
});

export const metadata: Metadata = {
  title: 'FlyChat',
  description: 'FlyChat – Trợ lý AI tìm kiếm vé máy bay',
};

/** Bọc mọi trang bằng provider xác thực và khung giao diện chung. */
export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="vi" suppressHydrationWarning className={`${fontSans.variable} ${fontSerif.variable} ${fontMono.variable}`}>
      <body suppressHydrationWarning className={`${geistSans.variable} ${geistMono.variable} antialiased`}>
        <AuthProvider>
          <AppShell>{children}</AppShell>
          <AppToaster />
        </AuthProvider>
      </body>
    </html>
  );
}