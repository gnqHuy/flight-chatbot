'use client';

import { useCallback, useEffect, useState } from 'react';
import { Search } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { AdminUserRow, AuditRow, Page } from '@/types/Admin';
import { useAuth } from '@/context/AuthContext';
import { fmtDateTime, fmtInt } from '@/components/admin/format';

const ACTION_LABELS: Record<string, string> = {
  'pii.reveal': 'Xem dữ liệu cá nhân',
  'turn.replay': 'Chạy lại một lượt',
  'user.update': 'Sửa người dùng',
  'airline.create': 'Thêm hãng bay',
  'airline.update': 'Sửa hãng bay',
  'airline.delete': 'Xoá hãng bay',
  'airline.bulk_create': 'Thêm hãng bay hàng loạt',
};

export default function UsersPage() {
  const { user: me } = useAuth();
  const [tab, setTab] = useState<'users' | 'audit'>('users');
  const [users, setUsers] = useState<Page<AdminUserRow>>();
  const [audit, setAudit] = useState<Page<AuditRow>>();
  const [q, setQ] = useState('');
  const [query, setQuery] = useState('');
  const [msg, setMsg] = useState('');

  const loadUsers = useCallback(() => adminAPI.users({ q: query, size: 100 }).then(setUsers), [query]);
  useEffect(() => { loadUsers(); }, [loadUsers]);
  useEffect(() => { if (tab === 'audit') adminAPI.auditLogs({ size: 100 }).then(setAudit); }, [tab]);

  const patch = async (u: AdminUserRow, body: { role?: 'user' | 'admin'; is_active?: boolean }) => {
    const what = body.role ? `đổi vai trò của ${u.email} thành ${body.role}` : `${body.is_active ? 'mở khoá' : 'khoá'} tài khoản ${u.email}`;
    if (!window.confirm(`Xác nhận ${what}?`)) return;
    try {
      await adminAPI.patchUser(u.id, body);
      setMsg('');
      loadUsers();
    } catch (e) {
      setMsg(errorText(e));
    }
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-4 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Người dùng & Phân quyền</h1>
          <p className="text-[13px] text-slate-500">Hai vai trò: người dùng (chỉ chat) và quản trị viên (vào được trang này)</p>
        </div>
        <div className="flex rounded-xl border border-slate-200 bg-white p-0.5 shadow-sm">
          {(['users', 'audit'] as const).map((t) => (
            <button key={t} onClick={() => setTab(t)}
                    className={`rounded-lg px-3 py-1.5 text-[13px] font-medium ${tab === t ? 'bg-primary text-white' : 'text-slate-600 hover:bg-slate-100'}`}>
              {t === 'users' ? 'Người dùng' : 'Nhật ký thao tác'}
            </button>
          ))}
        </div>
      </header>

      {msg && <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-2 text-[13px] text-red-700">{msg}</div>}

      {tab === 'users' ? (
        <>
          <form onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}
                className="flex w-fit items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-1.5 shadow-sm">
            <Search size={15} className="text-slate-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Tìm theo email hoặc tên…" className="w-72 text-[13px] outline-none" />
          </form>
          <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
            <table className="w-full text-left text-[13px]">
              <thead className="bg-slate-50 text-[12px] text-slate-500">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Người dùng</th>
                  <th className="px-4 py-2.5 font-medium">Vai trò</th>
                  <th className="px-4 py-2.5 text-right font-medium">Hội thoại</th>
                  <th className="px-4 py-2.5 text-right font-medium">Lượt chat</th>
                  <th className="px-4 py-2.5 font-medium">Hoạt động cuối</th>
                  <th className="px-4 py-2.5 font-medium">Tạo lúc</th>
                  <th className="px-4 py-2.5 font-medium">Trạng thái</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {users?.items.map((u) => {
                  const isMe = u.id === me?.id;
                  return (
                    <tr key={u.id} className={u.is_active ? '' : 'bg-slate-50 text-slate-400'}>
                      <td className="px-4 py-2.5">
                        <p className="font-medium text-slate-800">{u.full_name || '—'}{isMe && <span className="ml-1 text-[11px] text-slate-400">(bạn)</span>}</p>
                        <p className="text-[12px] text-slate-500">{u.email}</p>
                      </td>
                      <td className="px-4 py-2.5">
                        <select value={u.role} disabled={isMe} onChange={(e) => patch(u, { role: e.target.value as 'user' | 'admin' })}
                                className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[12px] disabled:opacity-60">
                          <option value="user">Người dùng</option>
                          <option value="admin">Quản trị viên</option>
                        </select>
                      </td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{fmtInt(u.conversations)}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{fmtInt(u.turns)}</td>
                      <td className="px-4 py-2.5 text-slate-500">{fmtDateTime(u.last_active_at)}</td>
                      <td className="px-4 py-2.5 text-slate-500">{fmtDateTime(u.created_at)}</td>
                      <td className="px-4 py-2.5">
                        <button disabled={isMe} onClick={() => patch(u, { is_active: !u.is_active })}
                                className={`rounded-full border px-2.5 py-0.5 text-[12px] font-medium disabled:opacity-50 ${
                                  u.is_active ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-red-200 bg-red-50 text-red-700'
                                }`}>
                          {u.is_active ? 'Hoạt động' : 'Đã khoá'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <p className="border-t border-slate-100 px-4 py-2.5 text-[12px] text-slate-500">{users ? `${users.total} người dùng` : 'Đang tải…'}</p>
          </div>
        </>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
          <table className="w-full text-left text-[13px]">
            <thead className="bg-slate-50 text-[12px] text-slate-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Thời gian</th>
                <th className="px-4 py-2.5 font-medium">Ai</th>
                <th className="px-4 py-2.5 font-medium">Thao tác</th>
                <th className="px-4 py-2.5 font-medium">Đối tượng</th>
                <th className="px-4 py-2.5 font-medium">Chi tiết</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {audit?.items.map((a) => (
                <tr key={a.id}>
                  <td className="px-4 py-2.5 whitespace-nowrap text-slate-500">{fmtDateTime(a.created_at)}</td>
                  <td className="px-4 py-2.5 text-slate-700">{a.user_email}</td>
                  <td className="px-4 py-2.5 font-medium text-slate-800">{ACTION_LABELS[a.action] || a.action}</td>
                  <td className="max-w-[220px] truncate px-4 py-2.5 font-mono text-[11px] text-slate-500">{a.target || '—'}</td>
                  <td className="max-w-[320px] truncate px-4 py-2.5 text-[12px] text-slate-500">
                    {Object.keys(a.detail || {}).length ? JSON.stringify(a.detail) : '—'}
                  </td>
                </tr>
              ))}
              {audit && !audit.items.length && (
                <tr><td colSpan={5} className="px-4 py-10 text-center text-slate-400">Chưa có thao tác nào</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
