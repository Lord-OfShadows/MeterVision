"""
app/routers/assignments.py  (admin only)
"""

from fastapi import APIRouter, Depends, Response

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import require_admin
from app.models.assignment import AssignmentCreate, AssignmentResponse
from app.services.assignment_service import AssignmentService

router = APIRouter(prefix="/assignments", tags=["Assignments"])


def get_assignment_service(db=Depends(get_supabase)) -> AssignmentService:
    return AssignmentService(db)


@router.post("/", response_model=list[AssignmentResponse], status_code=201)
def assign_consumers(
    request: AssignmentCreate,
    current_user: dict = Depends(require_admin),
    service: AssignmentService = Depends(get_assignment_service),
):
    return service.assign(request, current_user["id"])


@router.get("/", response_model=list[AssignmentResponse])
def list_assignments(
    response: Response,
    officer_id: str | None = None,
    consumer_id: str | None = None,
    active_only: bool = True,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_admin),
    service: AssignmentService = Depends(get_assignment_service),
):
    rows, total = service.list(officer_id, consumer_id, active_only, paging.start, paging.end)
    set_page_headers(response, paging, total)
    return rows


@router.delete("/{assignment_id}", response_model=AssignmentResponse)
def deactivate_assignment(
    assignment_id: str,
    current_user: dict = Depends(require_admin),
    service: AssignmentService = Depends(get_assignment_service),
):
    return service.deactivate(assignment_id, current_user["id"])
