/** Instance axios gọi backend, tự gắn token đăng nhập. */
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
      } else if (config.headers) {
        delete config.headers.Authorization;
      }
    }
    return config;
  },
  (error) => Promise.reject(error)
);

/** Xóa hoàn toàn header Authorization mặc định trên instance axios (khi đăng xuất). */
export function clearApiAuthHeader() {
  delete api.defaults.headers.common['Authorization'];
}

export default api;
