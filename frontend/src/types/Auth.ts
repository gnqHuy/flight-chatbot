/** Kiểu dữ liệu người dùng và phản hồi đăng nhập. */
export interface User {
  id: string;
  email: string;
  full_name?: string;
  is_active: boolean;
  role?: 'user' | 'admin';
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
}