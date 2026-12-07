'use client';
/** Hiển thị action giao diện (Generative UI) kèm tin nhắn bot: form, thẻ khuyến mãi, nút xem danh sách vé. */

import React from 'react';
import { ListFilter, Ticket } from 'lucide-react';
import type { ActionOf, ChatAction } from '@/types/ChatMessage';
import AgePicker from './chat-ui/AgePicker';
import DatePicker from './chat-ui/DatePicker';
import LocationPicker from './chat-ui/LocationPicker';
import PromoCards from './chat-ui/PromoCards';
import SourcesList from './chat-ui/SourcesList';
import type { SubmitForm } from './chat-ui/types';

type Props = {
  action: ChatAction | null | undefined;
  onViewFlightList?: (searchId: string) => void;
  /** gửi form (REQUIRE_LOCATION / REQUIRE_DATE / REQUIRE_AGE_CONFIRMATION) — ChatWindow gọi ui-submit */
  onSubmit?: SubmitForm;
};

type RendererProps = { action: ChatAction; onViewFlightList?: (searchId: string) => void; onSubmit: SubmitForm };

/** Hàm gửi form mặc định khi nơi hiển thị không hỗ trợ gửi. */
const noSubmit: SubmitForm = async () => {
  throw new Error('Không gửi được form ở đây');
};

/**
 * Registry: loại action → component. Thêm loại mới = thêm 1 dòng vào RENDERERS (+ type trong types/ChatMessage.ts).
 * Loại lạ / không có component → không hiện gì (tin nhắn cũ, action từ phiên bản backend khác).
 */
const RENDERERS: Record<string, (props: RendererProps) => React.ReactNode> = {
  flight_list: ({ action, onViewFlightList }) => {
    const payload = (action as ActionOf<'flight_list'>).payload;
    if (!payload?.search_id) return null;
    return (
      <ViewListButton onClick={() => onViewFlightList?.(payload.search_id)} tone="blue" icon={<Ticket size={18} strokeWidth={2.5} />}>
        Hiển thị danh sách vé
      </ViewListButton>
    );
  },
  apply_filters: ({ action, onViewFlightList }) => {
    // backend (filter_sort_flights_node) gửi {search_id, filters, sort}; bộ lọc được áp ở FlightListContainer
    const payload = (action as ActionOf<'apply_filters'>).payload;
    if (!payload?.search_id) return null;
    return (
      <ViewListButton onClick={() => onViewFlightList?.(payload.search_id)} tone="indigo" icon={<ListFilter size={18} strokeWidth={2.5} />}>
        Xem kết quả đã lọc
      </ViewListButton>
    );
  },
  error: ({ action }) => {
    const payload = (action as ActionOf<'error'>).payload;
    return payload?.msg ? <div className="text-destructive mt-1 ml-0 text-sm font-medium sm:ml-11">{payload.msg}</div> : null;
  },
  require_location: ({ action, onSubmit }) => (
    <Indented>
      <LocationPicker action={action as ActionOf<'require_location'>} onSubmit={onSubmit} />
    </Indented>
  ),
  require_date: ({ action, onSubmit }) => (
    <Indented>
      <DatePicker action={action as ActionOf<'require_date'>} onSubmit={onSubmit} />
    </Indented>
  ),
  require_age_confirmation: ({ action, onSubmit }) => (
    <Indented>
      <AgePicker action={action as ActionOf<'require_age_confirmation'>} onSubmit={onSubmit} />
    </Indented>
  ),
  show_promo_card: ({ action }) => {
    const payload = (action as ActionOf<'show_promo_card'>).payload;
    // flight_panel: hiện thành dải ưu đãi đầu panel danh sách vé (ChatLayout), không lặp lại trong tin nhắn
    if (payload?.placement !== 'message' || !payload.promos?.length) return null;
    return (
      <Indented>
        <PromoCards promos={payload.promos} />
      </Indented>
    );
  },
  show_sources: ({ action }) => {
    const payload = (action as ActionOf<'show_sources'>).payload;
    if (!payload?.sources?.length) return null;
    return (
      <Indented>
        <SourcesList sources={payload.sources} />
      </Indented>
    );
  },
};

/** Chọn component theo loại action. */
const ActionRenderer: React.FC<Props> = ({ action, onViewFlightList, onSubmit }) => {
  if (!action || !action.type) return null;
  const render = RENDERERS[String(action.type).toLowerCase()];
  return render ? <>{render({ action, onViewFlightList, onSubmit: onSubmit || noSubmit })}</> : null;
};

/** Khối thụt lề thẳng với nội dung tin nhắn bot. */
function Indented({ children }: { children: React.ReactNode }) {
  return <div className="mb-3 ml-0 max-w-full sm:ml-11 sm:max-w-[85%]">{children}</div>;
}

/** Nút mở panel danh sách vé. */
function ViewListButton({
  onClick,
  tone,
  icon,
  children,
}: {
  onClick: () => void;
  tone: 'blue' | 'indigo';
  icon: React.ReactNode;
  children: React.ReactNode;
}) {
  const tones = {
    blue: 'border-border bg-card text-primary hover:border-primary/40 hover:bg-muted/70 [&_svg]:text-primary',
    indigo: 'border-border bg-secondary/60 text-secondary-foreground hover:border-primary/40 hover:bg-secondary [&_svg]:text-primary',
  };
  return (
    <div className="ml-0 sm:ml-11">
      <button
        type="button"
        onClick={onClick}
        className={`focus-visible:ring-ring group relative flex w-fit items-center gap-2 rounded-xl border px-3.5 py-2 text-[13px] font-semibold shadow-2xs transition-colors focus-visible:ring-2 focus-visible:outline-none ${tones[tone]}`}
      >
        <span>{icon}</span>
        <span>{children}</span>
      </button>
    </div>
  );
}

export default ActionRenderer;
