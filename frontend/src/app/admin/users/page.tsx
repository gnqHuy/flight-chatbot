'use client';
/** Trang admin Người dùng: danh sách tài khoản, đổi vai trò / khoá, và nhật ký thao tác admin. */

import { useCallback, useEffect, useState } from 'react';
import { Search } from 'lucide-react';
import { adminAPI, errorText } from '@/services/adminAPI';
import type { AdminUserRow, AuditRow, Page } from '@/types/Admin';
import { useAuth } from '@/context/AuthContext';
import { fmtDateTime, fmtInt } from '@/components/admin/format';
import CustomSelect from '@/components/ui/CustomSelect';
import { notify } from '@/lib/notify';

const ACTION_LABELS: Record<string, string> = {
  'pii.reveal': 'Xem dữ liệu cá nhân',
  'turn.replay': 'Chạy lại một lượt',
  'user.update': 'Sửa người dùng',
  'airline.create': 'Thêm hãng bay',
  'airline.update': 'Sửa hãng bay',
  'airline.delete': 'Xoá hãng bay',
  'airline.bulk_create': 'Thêm hãng bay hàng loạt',
};

/** Hai tab người dùng và nhật ký thao tác. */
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
      notify.success(`Đã ${what}`);
      loadUsers();
    } catch (e) {
      const err = errorText(e);
      setMsg(err);
      notify.error('Không thể cập nhật người dùng', { description: err });
    }
  };

  return (
    <div className="mx-auto max-w-[1200px] space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-foreground text-xl font-semibold tracking-tight">Người dùng & Phân quyền</h1>
          <p className="text-muted-foreground mt-0.5 text-[13px]">
            Hai vai trò: người dùng (chỉ chat) và quản trị viên (vào được trang này)
          </p>
        </div>
        <div className="border-border bg-card flex rounded-xl border p-0.5 shadow-sm">
          {(['users', 'audit'] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTab(t)}
              className={`focus-visible:ring-ring rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                tab === t
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:bg-muted hover:text-foreground'
              }`}
            >
              {t === 'users' ? 'Người dùng' : 'Nhật ký thao tác'}
            </button>
          ))}
        </div>
      </header>

      {msg && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive rounded-xl border px-4 py-2.5 text-[13px]">
          {msg}
        </div>
      )}

      {tab === 'users' ? (
        <>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setQuery(q.trim());
            }}
            className="border-border bg-card focus-within:border-primary flex w-fit items-center gap-2 rounded-xl border px-3 py-1.5 shadow-sm transition-colors"
          >
            <Search size={15} className="text-muted-foreground" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Tìm theo email hoặc tên…"
              className="text-foreground placeholder:text-muted-foreground w-72 bg-transparent text-[13px] outline-none"
            />
          </form>
          <div className="border-border bg-card overflow-hidden rounded-2xl border shadow-sm">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
                  <tr>
                    <th className="px-4 py-2.5 font-semibold">Người dùng</th>
                    <th className="px-4 py-2.5 font-semibold">Vai trò</th>
                    <th className="px-4 py-2.5 text-right font-semibold">Hội thoại</th>
                    <th className="px-4 py-2.5 text-right font-semibold">Lượt chat</th>
                    <th className="px-4 py-2.5 font-semibold">Hoạt động cuối</th>
                    <th className="px-4 py-2.5 font-semibold">Tạo lúc</th>
                    <th className="px-4 py-2.5 font-semibold">Trạng thái</th>
                  </tr>
                </thead>
                <tbody className="divide-border/50 divide-y">
                  {!users && (
                    <tr>
                      <td colSpan={7} className="px-4 py-8">
                        <div className="bg-muted mx-auto h-4 w-48 animate-pulse rounded" />
                      </td>
                    </tr>
                  )}
                  {users && !users.items.length && (
                    <tr>
                      <td colSpan={7} className="text-muted-foreground px-4 py-10 text-center text-[13px]">
                        Không có người dùng nào khớp bộ lọc
                      </td>
                    </tr>
                  )}
                  {users?.items.map((u) => {
                    const isMe = u.id === me?.id;
                    return (
                      <tr
                        key={u.id}
                        className={`transition-colors ${u.is_active ? 'hover:bg-muted/50' : 'bg-muted/40 text-muted-foreground'}`}
                      >
                        <td className="px-4 py-2.5">
                          <p className="text-foreground font-medium">
                            {u.full_name || '—'}
                            {isMe && <span className="text-muted-foreground ml-1 text-[11px]">(bạn)</span>}
                          </p>
                          <p className="text-muted-foreground text-[12px]">{u.email}</p>
                        </td>
                        <td className="px-4 py-2.5">
                          <CustomSelect<'user' | 'admin'>
                            value={u.role}
                            disabled={isMe}
                            onChange={(val) => patch(u, { role: val })}
                            options={[
                              { value: 'user', label: 'Người dùng' },
                              { value: 'admin', label: 'Quản trị viên' },
                            ]}
                            ariaLabel={`Vai trò của ${u.email}`}
                            rounded="xl"
                            size="sm"
                            menuMinWidth="min-w-[150px]"
                          />
                        </td>
                        <td className="text-foreground px-4 py-2.5 text-right font-mono text-[12.5px] tabular-nums">
                          {fmtInt(u.conversations)}
                        </td>
                        <td className="text-foreground px-4 py-2.5 text-right font-mono text-[12.5px] tabular-nums">
                          {fmtInt(u.turns)}
                        </td>
                        <td className="text-muted-foreground px-4 py-2.5 tabular-nums">{fmtDateTime(u.last_active_at)}</td>
                        <td className="text-muted-foreground px-4 py-2.5 tabular-nums">{fmtDateTime(u.created_at)}</td>
                        <td className="px-4 py-2.5">
                          <button
                            disabled={isMe}
                            onClick={() => patch(u, { is_active: !u.is_active })}
                            className={`focus-visible:ring-ring rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50 ${
                              u.is_active
                                ? 'border-primary/30 bg-secondary text-secondary-foreground'
                                : 'border-destructive/30 bg-destructive/10 text-destructive'
                            }`}
                          >
                            {u.is_active ? 'Hoạt động' : 'Đã khoá'}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="border-border/60 text-muted-foreground border-t px-4 py-2.5 text-[12px] tabular-nums">
              {users ? `${users.total} người dùng` : 'Đang tải…'}
            </p>
          </div>
        </>
      ) : (
        <div className="border-border bg-card overflow-hidden rounded-2xl border shadow-sm">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
              <thead className="border-border bg-muted/60 text-muted-foreground border-b text-[11.5px] uppercase tracking-wider">
                <tr>
                  <th className="px-4 py-2.5 font-semibold">Thời gian</th>
                  <th className="px-4 py-2.5 font-semibold">Ai</th>
                  <th className="px-4 py-2.5 font-semibold">Thao tác</th>
                  <th className="px-4 py-2.5 font-semibold">Đối tượng</th>
                  <th className="px-4 py-2.5 font-semibold">Chi tiết</th>
                </tr>
              </thead>
              <tbody className="divide-border/50 divide-y">
                {!audit && (
                  <tr>
                    <td colSpan={5} className="px-4 py-8">
                      <div className="bg-muted mx-auto h-4 w-48 animate-pulse rounded" />
                    </td>
                  </tr>
                )}
                {audit?.items.map((a) => (
                  <tr key={a.id} className="hover:bg-muted/50 transition-colors">
                    <td className="text-muted-foreground px-4 py-2.5 whitespace-nowrap tabular-nums">{fmtDateTime(a.created_at)}</td>
                    <td className="text-foreground/90 px-4 py-2.5">{a.user_email}</td>
                    <td className="text-foreground px-4 py-2.5 font-medium">{ACTION_LABELS[a.action] || a.action}</td>
                    <td className="text-muted-foreground max-w-[220px] truncate px-4 py-2.5 font-mono text-[11px]">{a.target || '—'}</td>
                    <td className="text-muted-foreground max-w-[320px] truncate px-4 py-2.5 font-mono text-[12px]">
                      {Object.keys(a.detail || {}).length ? JSON.stringify(a.detail) : '—'}
                    </td>
                  </tr>
                ))}
                {audit && !audit.items.length && (
                  <tr>
                    <td colSpan={5} className="text-muted-foreground px-4 py-10 text-center">
                      Chưa có thao tác nào
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
