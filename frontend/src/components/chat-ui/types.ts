import type { ChatAction } from '@/types/ChatMessage';

/** Gửi form giao diện (ui-submit). Ném lỗi khi backend từ chối → component hiện lỗi, cho chọn lại. */
export type SubmitForm = (action: ChatAction, values: Record<string, unknown>) => Promise<void>;
