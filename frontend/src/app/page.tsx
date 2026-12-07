/** Trang gốc: chuyển hướng sang /chat. */
import { redirect } from 'next/navigation';

/** Chuyển hướng sang /chat. */
export default function HomePage() {
  redirect('/chat');
}
