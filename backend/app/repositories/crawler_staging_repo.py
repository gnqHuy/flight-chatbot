from sqlmodel import Session, select, func
from sqlalchemy.orm import joinedload
from typing import List, Optional, Dict
from datetime import datetime, timezone

from app.core.enums import UrlType
from app.database.models.crawler_staging import CrawlerStaging, StagingStatus
from app.database.models.crawler_url import CrawlerUrl

class CrawlerStagingRepository:
    def __init__(self, session: Session):
        self.session = session

    def save_raw_content(
        self,
        url_id: int,
        airline_id: int,
        raw_text: str,
        pipeline_run_id: Optional[str] = None,
        content_hash: Optional[str] = None,
    ) -> CrawlerStaging:
        """
        Lưu hoặc cập nhật nội dung thô vừa cào được.
        Hỗ trợ lưu content_hash để check xem web có bị đổi nội dung không.
        """
        statement = select(CrawlerStaging).where(CrawlerStaging.url_id == url_id)
        existing = self.session.exec(statement).first()

        if existing:
            existing.raw_text = raw_text
            existing.status = StagingStatus.CRAWLED
            existing.error_message = None
            existing.pipeline_run_id = pipeline_run_id
            existing.content_hash = content_hash
            existing.updated_at = datetime.now(timezone.utc)
            obj = existing
        else:
            obj = CrawlerStaging(
                url_id=url_id,
                airline_id=airline_id,
                raw_text=raw_text,
                status=StagingStatus.CRAWLED,
                pipeline_run_id=pipeline_run_id,
                content_hash=content_hash,
                updated_at=datetime.now(timezone.utc)
            )
        
        self.session.add(obj)
        return obj

    def get_pending_llm_tasks(
        self, 
        url_type: UrlType, 
        pipeline_run_id: Optional[str] = None, 
        limit: int = 100
    ) -> List[CrawlerStaging]:
        """
        Lấy các URL đã cào xong (CRAWLED) đang chờ LLM bóc tách JSON.
        """
        statement = (
            select(CrawlerStaging)
            .join(CrawlerUrl, CrawlerStaging.url_id == CrawlerUrl.id) 
            .where(CrawlerStaging.status == StagingStatus.CRAWLED)
            .where(CrawlerUrl.url_type == url_type)
            .options(joinedload(CrawlerStaging.url_obj)) 
        )
        
        if pipeline_run_id:
            statement = statement.where(CrawlerStaging.pipeline_run_id == pipeline_run_id)

        return list(self.session.exec(statement.limit(limit)).all())

    def update_formatted_data(self, staging_id: int, json_data: dict):
        """Cập nhật dữ liệu sau khi LLM bóc tách JSON thành công"""
        obj = self.session.get(CrawlerStaging, staging_id)
        if obj:
            obj.formatted_data = json_data
            obj.status = StagingStatus.LLM_FORMATTED
            obj.updated_at = datetime.now(timezone.utc)
            self.session.add(obj)

    def mark_as_error(self, staging_id: int, error_msg: str):
        """Đánh dấu lỗi nếu LLM bị sập hoặc trả về sai định dạng"""
        obj = self.session.get(CrawlerStaging, staging_id)
        if obj:
            obj.status = StagingStatus.ERROR
            obj.error_message = error_msg
            obj.updated_at = datetime.now(timezone.utc)
            self.session.add(obj)

    def get_by_url_id(self, url_id: int) -> Optional[CrawlerStaging]:
        return self.session.exec(select(CrawlerStaging).where(CrawlerStaging.url_id == url_id)).first()

    def count_by_status(self) -> Dict[str, int]:
        """(Kế thừa MCP) Thống kê số lượng URL theo từng trạng thái để làm Dashboard"""
        return {
            s.value: self.session.exec(
                select(func.count(CrawlerStaging.id)).where(CrawlerStaging.status == s)
            ).one()
            for s in StagingStatus
        }