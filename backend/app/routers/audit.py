"""
app/routers/audit.py  (admin only)
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import require_admin
from app.models.audit import AuditLogFilter, AuditLogResponse
from app.services.audit_service import AuditService

router = APIRouter(prefix="/audit-logs", tags=["Audit"])


@router.get("/", response_model=list[AuditLogResponse])
def list_audit_logs(
    response: Response,
    user_id: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_admin),
    db: Client = Depends(get_supabase),
):
    filters = AuditLogFilter(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        from_date=from_date,
        to_date=to_date,
    )
    rows, total = AuditService(db).get_logs(filters, paging.start, paging.end)
    set_page_headers(response, paging, total)
    return rows
