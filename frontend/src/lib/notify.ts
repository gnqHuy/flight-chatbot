/** Hàm hiển thị thông báo (toast) dùng chung, bọc thư viện sonner. */
import { toast, type ExternalToast } from 'sonner';

export interface NotifyAction {
  label: string;
  onClick: () => void;
}

export interface NotifyOptions {
  /** Định danh duy nhất để chống trùng lặp toast khi bấm liên tiếp */
  id?: string | number;
  /** Dòng mô tả phụ phía dưới tiêu đề */
  description?: string;
  /** Thời lượng hiển thị (ms) — mặc định tự chỉnh theo loại thông báo */
  duration?: number;
  /** Nút hành động nhanh ngay trên toast (ví dụ: "Xem vé đã lưu") */
  action?: NotifyAction;
}

/** Đổi tuỳ chọn thông báo sang tuỳ chọn của sonner. */
function toSonnerOptions(options: NotifyOptions | undefined, defaultDuration: number): ExternalToast {
  return {
    id: options?.id,
    description: options?.description,
    duration: options?.duration ?? defaultDuration,
    ...(options?.action
      ? {
          action: {
            label: options.action.label,
            onClick: options.action.onClick,
          },
        }
      : {}),
  };
}

export const notify = {
  /** Thông báo thành công (mặc định 3000ms) */
  success(title: string, options?: NotifyOptions) {
    return toast.success(title, toSonnerOptions(options, 3000));
  },

  /** Thông báo lỗi (mặc định 5500ms để người dùng kịp đọc nguyên nhân) */
  error(title: string, options?: NotifyOptions) {
    return toast.error(title, toSonnerOptions(options, 5500));
  },

  /** Thông báo cảnh báo (mặc định 4000ms) */
  warning(title: string, options?: NotifyOptions) {
    return toast.warning(title, toSonnerOptions(options, 4000));
  },

  /** Thông báo thông tin nhẹ (mặc định 3000ms) */
  info(title: string, options?: NotifyOptions) {
    return toast.info(title, toSonnerOptions(options, 3000));
  },

  /** Thông báo theo tiến trình Promise */
  promise<T>(
    promise: Promise<T> | (() => Promise<T>),
    messages: {
      loading: string;
      success: string | ((data: T) => string);
      error: string | ((err: unknown) => string);
    },
    options?: Pick<NotifyOptions, 'id' | 'description'>
  ) {
    return toast.promise(promise, {
      ...messages,
      id: options?.id,
      description: options?.description,
    });
  },

  /** Đóng một hoặc toàn bộ toast */
  dismiss(id?: string | number) {
    return toast.dismiss(id);
  },
};
