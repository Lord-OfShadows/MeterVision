"""
app/routers/users.py

  POST   /users/            admin
  GET    /users/            admin
  GET    /users/officers    admin, lcr
  GET    /users/{id}        admin, or the user themself
  PUT    /users/{id}        admin
  DELETE /users/{id}        admin (deactivates, never deletes)
"""

from fastapi import APIRouter, Depends, Response
from supabase import Client

from app.core.deps import get_supabase
from app.core.exceptions import not_found
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import ADMIN, get_current_user, require_admin, require_admin_or_lcr
from app.models.enums import UserRole
from app.models.users import UserCreate, UserResponse, UserUpdate
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["Users"])


def get_user_service(db: Client = Depends(get_supabase)) -> UserService:
    return UserService(db)


@router.post("/", response_model=UserResponse, status_code=201)
def create_user(
    request: UserCreate,
    current_user: dict = Depends(require_admin),
    service: UserService = Depends(get_user_service),
):
    return service.create_user(request, current_user["id"])


@router.get("/", response_model=list[UserResponse])
def get_users(
    response: Response,
    role: UserRole | None = None,
    include_inactive: bool = True,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_admin),
    service: UserService = Depends(get_user_service),
):
    rows, total = service.get_users(paging.start, paging.end, role, include_inactive)
    set_page_headers(response, paging, total)
    return rows


@router.get("/officers", response_model=list[UserResponse])
def get_officers(
    current_user: dict = Depends(require_admin_or_lcr),
    service: UserService = Depends(get_user_service),
):
    return service.get_officers()


@router.get("/{user_id}", response_model=UserResponse)
def get_user(
    user_id: str,
    current_user: dict = Depends(get_current_user),
    service: UserService = Depends(get_user_service),
):
    if current_user["role"] != ADMIN and current_user["id"] != user_id:
        raise not_found("User not found.")
    return service.get_user(user_id)


@router.put("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: str,
    request: UserUpdate,
    current_user: dict = Depends(require_admin),
    service: UserService = Depends(get_user_service),
):
    return service.update_user(user_id, request, current_user["id"])


@router.delete("/{user_id}")
def delete_user(
    user_id: str,
    current_user: dict = Depends(require_admin),
    service: UserService = Depends(get_user_service),
):
    return service.deactivate_user(user_id, current_user["id"])
