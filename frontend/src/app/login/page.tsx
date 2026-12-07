'use client';
/** Trang đăng nhập / đăng ký. */

import { useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/context/AuthContext';
import { notify } from '@/lib/notify';
import {
  AlertCircle,
  ThumbsUp,
  ThumbsDown,
  Copy,
  MessageSquare,
  Info,
  ArrowLeft,
  ArrowRight,
  Eye,
  EyeOff,
  Bot,
  Plane,
} from 'lucide-react';
import { FcGoogle } from 'react-icons/fc';
import { FaApple } from 'react-icons/fa';
import { Input } from '@/components/ui/Input';
import { Button } from '@/components/ui/Button';

/** Form đăng nhập hoặc đăng ký, chuyển qua lại giữa hai chế độ. */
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
      const msg = isLoginView
        ? 'Email hoặc mật khẩu không chính xác.'
        : err.response?.data?.detail || 'Đăng ký thất bại. Vui lòng thử lại.';
      setError(msg);
      notify.error(isLoginView ? 'Đăng nhập không thành công' : 'Đăng ký không thành công', {
        id: 'auth-submit-error',
        description: msg,
      });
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
    <div className="bg-background text-foreground flex min-h-screen w-full overflow-y-auto">
      {/* CỘT TRÁI: GIỚI THIỆU SẢN PHẨM (Desktop) */}
      <div className="border-sidebar-border bg-sidebar text-sidebar-foreground relative hidden flex-col justify-between border-r p-10 lg:flex lg:w-[50%] xl:p-14">
        <div>
          <div className="mb-4 inline-flex items-center gap-2 rounded-full border border-sidebar-border bg-sidebar-accent px-3.5 py-1.5 text-[12px] font-semibold tracking-wider uppercase">
            <Plane size={14} />
            <span>FlyChat</span>
          </div>
          <h1 className="max-w-xl text-3xl leading-tight font-bold tracking-tight xl:text-4xl">
            Tìm kiếm, so sánh & lựa chọn chuyến bay dễ dàng cùng AI
          </h1>
          <p className="text-sidebar-foreground/75 mt-3 max-w-lg text-[14px] leading-relaxed">
            Trợ lý hội thoại tiếng Việt kết hợp bảng chuyến bay trực quan và kho tri thức chính sách hãng hàng không.
          </p>
        </div>

        <div className="border-sidebar-border bg-sidebar-accent/70 space-y-4 rounded-2xl border p-6 shadow-md">
          <div className="flex items-start gap-3">
            <div className="bg-sidebar-primary text-sidebar-primary-foreground flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
              <Bot size={16} />
            </div>
            <div className="text-sidebar-foreground/90 min-w-0 flex-1 space-y-3 text-[13px] leading-relaxed">
              <p>
                Xin chào! Tôi là trợ lý AI hỗ trợ tìm kiếm và tư vấn vé máy bay thông minh. Bạn có
                thể trò chuyện bằng ngôn ngữ tự nhiên để tìm chuyến bay phù hợp, so sánh các lựa
                chọn và tra cứu thông tin hàng không nhanh chóng:
              </p>
              <ol className="list-outside list-decimal space-y-1.5 pl-5">
                <li>
                  <b>Tìm kiếm vé máy bay:</b> Tra cứu chuyến bay theo điểm đi, điểm đến, ngày bay,
                  số lượng hành khách và hạng ghế với dữ liệu thời gian thực.
                </li>
                <li>
                  <b>Lọc và sắp xếp kết quả:</b> Lọc chuyến bay theo hãng hàng không, mức giá, giờ
                  khởi hành, thời lượng bay hoặc lựa chọn bay thẳng.
                </li>
                <li>
                  <b>Phân tích và so sánh chuyến bay:</b> Đánh giá ưu nhược điểm giữa các lựa chọn vé
                  dựa trên giá vé, hành lý và thời gian bay.
                </li>
                <li>
                  <b>Tra cứu chính sách hàng không:</b> Cung cấp thông tin hành lý xách tay, ký gửi,
                  đổi vé, hoàn vé và quy định của từng hãng bay.
                </li>
                <li>
                  <b>Tra cứu khuyến mãi:</b> Tìm kiếm chương trình ưu đãi và mã giảm giá vé máy bay
                  đang còn hiệu lực.
                </li>
              </ol>
            </div>

            <div className="flex flex-col items-center gap-1 self-center">
              <Button variant="icon" type="button" aria-label="Hữu ích">
                <ThumbsUp size={15} />
              </Button>
              <Button variant="icon" type="button" aria-label="Chưa tốt">
                <ThumbsDown size={15} />
              </Button>
              <Button variant="icon" type="button" aria-label="Sao chép">
                <Copy size={15} />
              </Button>
              <Button variant="icon" type="button" aria-label="Phản hồi">
                <MessageSquare size={15} />
              </Button>
              <Button variant="icon" type="button" aria-label="Thông tin">
                <Info size={15} />
              </Button>
            </div>
          </div>

          <div className="border-sidebar-border bg-sidebar/80 text-sidebar-foreground/60 flex items-center gap-3 rounded-xl border px-3.5 py-2.5 text-[13px]">
            <Bot size={16} className="text-sidebar-foreground/70 shrink-0" />
            <span className="flex-1 truncate">Tìm vé Hà Nội đi Đà Nẵng ngày mai...</span>
            <span className="bg-sidebar-primary text-sidebar-primary-foreground flex h-7 w-7 shrink-0 items-center justify-center rounded-lg">
              <ArrowRight size={15} />
            </span>
          </div>
        </div>
      </div>

      {/* CỘT PHẢI: BIỂU MẪU ĐĂNG NHẬP / ĐĂNG KÝ */}
      <div className="relative flex w-full flex-col items-center justify-center px-4 py-10 sm:px-8 lg:w-[50%]">
        <div className="mb-3 flex w-full max-w-md items-center justify-start">
          <Link
            href="/chat"
            className="text-muted-foreground hover:text-foreground hover:bg-muted/60 focus-visible:ring-ring inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-[13px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none"
          >
            <ArrowLeft size={15} />
            <span>Quay lại khung chat</span>
          </Link>
        </div>

        <div className="border-border bg-card text-card-foreground w-full max-w-md space-y-6 rounded-2xl border p-6 shadow-sm sm:p-8">
          <div className="text-center">
            <p className="text-primary mb-1 text-[11.5px] font-semibold tracking-wider uppercase lg:hidden">
              FlyChat
            </p>
            <h2 className="text-foreground text-2xl font-bold tracking-tight">
              {isLoginView ? 'Đăng nhập' : 'Đăng ký tài khoản'}
            </h2>
            <p className="text-muted-foreground mt-1.5 text-[13.5px]">
              {isLoginView
                ? 'Truy cập hệ thống FlyChat'
                : 'Tạo tài khoản mới để bắt đầu trải nghiệm'}
            </p>
          </div>

          {error && (
            <div
              role="alert"
              className="border-destructive/30 bg-destructive/10 text-destructive flex items-center gap-2.5 rounded-xl border px-3.5 py-2.5 text-[13px]"
            >
              <AlertCircle size={16} className="shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <form className="space-y-4" onSubmit={handleSubmit}>
            {!isLoginView && (
              <Input
                id="fullName"
                type="text"
                label="Họ và tên *"
                placeholder="Nguyễn Văn A"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                required
              />
            )}

            <Input
              id="email"
              type="email"
              label="Địa chỉ Email *"
              placeholder="name@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />

            <Input
              id="password"
              type={showPassword ? 'text' : 'password'}
              label="Mật khẩu *"
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              icon={showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
              onIconClick={() => setShowPassword(!showPassword)}
            />

            <div className="pt-1">
              <Button type="submit" variant="primary" disabled={isSubmitting}>
                {isSubmitting ? 'Đang xử lý…' : isLoginView ? 'Đăng nhập' : 'Tạo tài khoản'}
              </Button>
            </div>
          </form>

          <div className="text-muted-foreground text-center text-[13px]">
            {isLoginView ? 'Chưa có tài khoản? ' : 'Đã có tài khoản? '}
            <button
              type="button"
              onClick={toggleView}
              className="text-primary hover:text-accent focus-visible:ring-ring cursor-pointer rounded border-none bg-transparent px-1 font-semibold hover:underline focus-visible:ring-2 focus-visible:outline-none"
            >
              {isLoginView ? 'Đăng ký ngay' : 'Đăng nhập'}
            </button>
          </div>

          <div className="relative flex justify-center text-[12px]">
            <div className="absolute inset-0 flex items-center">
              <div className="border-border w-full border-t" />
            </div>
            <span className="bg-card text-muted-foreground relative px-3">Hoặc tiếp tục với</span>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <Button type="button" variant="outline">
              <FcGoogle size={19} /> Google
            </Button>
            <Button type="button" variant="outline">
              <FaApple size={19} /> Apple
            </Button>
          </div>

          <div className="border-border/50 border-t pt-4 text-center">
            <Link
              href="/chat"
              className="text-muted-foreground hover:text-primary inline-flex items-center justify-center gap-1.5 text-[13px] font-medium transition-colors"
            >
              <span>Tiếp tục trò chuyện ở chế độ Khách</span>
              <ArrowRight size={14} />
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
