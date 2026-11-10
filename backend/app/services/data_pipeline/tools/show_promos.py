"""
Xem kết quả luồng khuyến mãi: mỗi khuyến mãi đang bật đi tới bước nào + dòng flight_promotions (chỉ đọc DB).

    python -m app.services.data_pipeline.tools.show_promos                 # mọi hãng
    python -m app.services.data_pipeline.tools.show_promos VN              # 1 hãng
    python -m app.services.data_pipeline.tools.show_promos VN --full       # + mô tả, điều kiện đầy đủ
    python -m app.services.data_pipeline.tools.show_promos VN --off        # cả khuyến mãi đã tắt

Khuyến mãi có chunk nhưng KHÔNG có dòng flight_promotions = LLM trả promo = null (không nhận ra là 1 chương
trình cụ thể, vd trang tổng hợp) → chatbot vẫn tìm được qua Qdrant, nhưng không tự gợi ý khi tìm chuyến bay.
"""
import argparse
from collections import Counter

from sqlmodel import Session, func, select

import app.database.models  # noqa: F401
from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.crawler_staging import CrawlerStaging
from app.database.models.crawler_url import CrawlerUrl
from app.database.models.flight_promotion import FlightPromotion
from app.database.models.kb_chunk import KbChunk


def _d(x) -> str:
    return x.strftime("%d/%m/%Y") if x else "?"


def main() -> None:
    ap = argparse.ArgumentParser(description="Xem kết quả luồng khuyến mãi")
    ap.add_argument("airline", nargs="*", default=["VN", "VJ", "QH"])
    ap.add_argument("--full", action="store_true", help="in đủ mô tả + điều kiện")
    ap.add_argument("--off", action="store_true", help="in cả khuyến mãi đã tắt")
    a = ap.parse_args()
    with Session(engine) as s:
        for code in [c.upper() for c in a.airline]:
            airline = s.exec(select(Airline).where(Airline.code == code)).first()
            if not airline:
                continue
            q = (select(CrawlerUrl).where(CrawlerUrl.airline_id == airline.id)
                 .where(CrawlerUrl.category == "promotion").order_by(CrawlerUrl.kind, CrawlerUrl.url))
            if not a.off:
                q = q.where(CrawlerUrl.is_active == True)  # noqa: E712
            urls = s.exec(q).all()
            n_chunks = dict(s.exec(select(KbChunk.url_id, func.count()).where(KbChunk.url_id.in_([u.id for u in urls]))
                                   .group_by(KbChunk.url_id)).all()) if urls else {}
            promos = {p.url_id: p for p in s.exec(select(FlightPromotion)
                                                  .where(FlightPromotion.url_id.in_([u.id for u in urls])))} \
                if urls else {}
            states: Counter = Counter()
            print(f"\n{'═' * 110}\n{code}: {len(urls)} khuyến mãi{' (cả đã tắt)' if a.off else ' đang bật'} · "
                  f"{len(promos)} dòng flight_promotions")
            for u in urls:
                st = s.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == u.id)).first()
                state = st.status if st else "CHƯA TẢI"
                if st and st.status == "SKIPPED":
                    state += f" ({st.skip_reason})"
                elif st and st.status == "ERROR":
                    state += f" ({st.error_stage}: {(st.error_message or '')[:60]})"
                states[state.split(" ")[0]] += 1
                p = promos.get(u.id)
                print(f"\n[{u.kind}{'' if u.is_active else ', ĐÃ TẮT'}] {u.url}\n"
                      f"  {state} · {n_chunks.get(u.id, 0)} chunk · "
                      f"{'flight_promotions ✓' if p else 'KHÔNG có dòng flight_promotions'}")
                if not p:
                    if u.title:
                        print(f"  tiêu đề: {u.title}")
                    continue
                print(f"  tên      : {p.promo_name}")
                print(f"  mã       : {p.promo_code or '(không cần mã)'} · giảm: {p.discount_text or '?'} · "
                      f"phạm vi: {p.scope}")
                print(f"  đặt vé   : {_d(p.booking_start_date)} → {_d(p.booking_end_date)} · "
                      f"bay: {_d(p.travel_start_date)} → {_d(p.travel_end_date)}")
                if p.routes or p.markets or p.fare_classes:
                    routes = ", ".join(f"{r.get('from') or '*'}-{r.get('to') or '*'}" for r in p.routes)
                    print(f"  chặng    : {routes or '-'} · thị trường: {', '.join(p.markets) or '-'} · "
                          f"hạng: {', '.join(p.fare_classes) or '-'}")
                lim = None if a.full else 160
                if p.description:
                    print(f"  mô tả    : {p.description[:lim]}")
                if p.conditions:
                    print(f"  điều kiện: {p.conditions[:lim]}")
            print(f"\n{code} — trạng thái: {dict(states)}")


if __name__ == "__main__":
    main()
