/**
 * Danh sách id hội thoại của KHÁCH chưa đăng nhập, lưu trong localStorage của trình duyệt này.
 * Backend vẫn lưu hội thoại khách (user_id rỗng) nhưng không biết khách nào tạo → trình duyệt tự nhớ id, sidebar gọi
 * POST /conversations/guest-lookup để lấy tiêu đề / thời điểm mới nhất.
 * Tên khoá cố ý KHÔNG bắt đầu bằng chat_ / conversation_ …: clearUserSessionStorage (AuthContext) xoá các tiền tố đó khi
 * đăng nhập / đăng xuất. Đăng nhập → claimGuestConversations chuyển hội thoại vào tài khoản và bỏ id khỏi danh sách
 * (id backend không nhận — đã thuộc tài khoản khác / đã xoá — cũng bị bỏ ở lần tải danh sách khách sau).
 */
const STORAGE_KEY = 'flychat_guest_conversation_ids';
// giới hạn khớp backend (GuestConversationLookup.ids max_length)
const MAX_GUEST_CONVERSATIONS = 100;

/** Id hội thoại khách, mới nhất trước. */
export function getGuestConversationIds(): string[] {
  if (typeof window === 'undefined') return [];
  try {
    const parsed = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

/** Ghi đè danh sách (vd bỏ id backend không còn trả: đã xoá). */
export function setGuestConversationIds(ids: string[]): void {
  if (typeof window === 'undefined') return;
  localStorage.setItem(STORAGE_KEY, JSON.stringify(ids.slice(0, MAX_GUEST_CONVERSATIONS)));
}

/** Thêm hội thoại mới lên đầu. */
export function addGuestConversationId(id: string): void {
  setGuestConversationIds([id, ...getGuestConversationIds().filter((existing) => existing !== id)]);
}

/**
 * Vừa đăng nhập: chuyển hội thoại khách của trình duyệt này vào tài khoản (POST /conversations/claim-guest — token
 * đã có trong localStorage). Id đã chuyển bỏ khỏi danh sách khách; lỗi mạng → giữ nguyên để lần đăng nhập sau thử lại,
 * không chặn việc đăng nhập. Trả số hội thoại đã chuyển.
 */
export async function claimGuestConversations(
  claim: (ids: string[]) => Promise<{ claimed: string[] }>
): Promise<number> {
  const ids = getGuestConversationIds();
  if (ids.length === 0) return 0;
  try {
    const { claimed } = await claim(ids);
    const claimedSet = new Set(claimed);
    setGuestConversationIds(ids.filter((id) => !claimedSet.has(id)));
    return claimed.length;
  } catch (error) {
    console.error('Không chuyển được hội thoại khách vào tài khoản:', error);
    return 0;
  }
}

/** Bỏ hội thoại khỏi danh sách (sau khi xoá). */
export function removeGuestConversationId(id: string): void {
  setGuestConversationIds(getGuestConversationIds().filter((existing) => existing !== id));
}
