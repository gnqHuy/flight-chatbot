'use client';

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
    return payload?.msg ? <div className="mt-1 ml-12 text-sm font-medium text-red-500">{payload.msg}</div> : null;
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

const ActionRenderer: React.FC<Props> = ({ action, onViewFlightList, onSubmit }) => {
  if (!action || !action.type) return null;
  const render = RENDERERS[String(action.type).toLowerCase()];
  return render ? <>{render({ action, onViewFlightList, onSubmit: onSubmit || noSubmit })}</> : null;
};

function Indented({ children }: { children: React.ReactNode }) {
  return <div className="mb-3 ml-12 max-w-[85%]">{children}</div>;
}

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
    blue: 'border-blue-100 text-blue-600 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 [&_svg]:text-blue-500',
    indigo: 'border-indigo-100 text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700 [&_svg]:text-indigo-500',
  };
  return (
    <div className="ml-12">
      <button
        onClick={onClick}
        className={`group relative flex w-fit items-center gap-2.5 overflow-hidden rounded-xl border bg-white px-4 py-2.5 text-sm font-semibold shadow-sm transition-all duration-300 ease-out hover:-translate-y-0.5 hover:shadow-md ${tones[tone]}`}
      >
        <span className="transition-transform duration-300 group-hover:scale-110">{icon}</span>
        <span>{children}</span>
      </button>
    </div>
  );
}

export default ActionRenderer;
