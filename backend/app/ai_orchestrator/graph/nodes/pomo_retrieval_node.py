from sqlmodel import Session, select, or_

from app.ai_orchestrator.graph.state import ChatState
from app.database.database import engine
from app.database.models.airline import Airline
from app.database.models.flight_promotion import FlightPromotion
from app.utils.helpers import consume_task
from app.core.constants import CURRENT_TIME, CURRENT_TIME_STR, ContextTag
from app.ai_orchestrator.rag.vector_store import shared_embeddings

def promo_retrieval_node(state: ChatState) -> dict:
    print("\n🔹🔹🔹 --- VÀO TRẠM TÌM KIẾM KHUYẾN MÃI (PGVector + SQL) ---")
    
    search_filters = state.get("search_filters", {})
    action_targets = state.get("action_targets", {})
    user_message = state.get("user_message", "")
    
    tasks = state.get("tasks", [])
    remaining_tasks = consume_task(tasks, "PROMO_SEARCH") # Đảm bảo khớp Intent enum
    
    query = user_message 
    
    target_airline_list = action_targets.get("compare_airlines") or search_filters.get("preferred_airlines") or []
    target_airlines = [al.upper() for al in target_airline_list if al != "CLEAR"]

    try:
        query_vector = shared_embeddings.embed_query(query)
        
        with Session(engine) as session:
            stmt = select(FlightPromotion)
            
            if target_airlines:
                airline_objs = session.exec(select(Airline).where(Airline.code.in_(target_airlines))).all()
                airline_ids = [al.id for al in airline_objs]
                if airline_ids:
                    stmt = stmt.where(FlightPromotion.airline_id.in_(airline_ids))
            
            today = CURRENT_TIME.date()
            stmt = stmt.where(
                or_(
                    FlightPromotion.booking_end_date == None,
                    FlightPromotion.booking_end_date >= today
                )
            )
            
            stmt = stmt.order_by(FlightPromotion.embedding.cosine_distance(query_vector)).limit(3)
            
            docs = list(session.exec(stmt).all())
            
        if not docs:
            airline_msg = f" của hãng {', '.join(target_airlines)}" if target_airlines else ""
            return {
                "node_results": [f"{ContextTag.SYS_NOT_FOUND}: Hiện tại không có chương trình khuyến mãi nào phù hợp{airline_msg}."],
                "tasks": remaining_tasks 
            }
        
        result_string = (
            f"{ContextTag.PROMO_INFO}\n"
            f"- CÂU HỎI: '{query}'\n"
            f"- NGÀY HỆ THỐNG: {CURRENT_TIME_STR}\n"
        )
        
        for idx, promo in enumerate(docs, 1):
            b_end = promo.booking_end_date.strftime("%d/%m/%Y") if promo.booking_end_date else "Không giới hạn"
            
            result_string += f"\n▶ {idx}. {promo.promo_name}\n"
            result_string += f"   - Mã code: {promo.promo_code or 'Tự động áp dụng'}\n"
            result_string += f"   - Hạn đặt: {b_end}\n"
            result_string += f"   - Nội dung: {promo.description}\n"
            result_string += f"   - Điều kiện: {promo.conditions}\n"
            result_string += f"   - [Link chi tiết]: {promo.url}\n"
                
        return {
            "node_results": [result_string.strip()], 
            "tasks": remaining_tasks 
        }
    
    except Exception as e:
        print(f"❌ ERROR - Promo PGVector RAG Node: {e}")
        return {
            "node_results": [f"{ContextTag.SYS_ERROR}: Hệ thống tra cứu khuyến mãi đang gặp sự cố kết nối."],
            "tasks": remaining_tasks
        }