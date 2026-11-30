from fastapi import APIRouter, Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from supabase import Client

from app.core.config import settings
from app.core.deps import get_supabase
from app.core.exceptions import forbidden
from app.core.security import (
    ADMIN,
    bearer_scheme,
    get_current_user,
)
from app.models.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    RefreshSessionRequest,
    RegisterUserRequest,
    ResetPasswordRequest,
    UpdateProfileRequest,
)
from app.models.common import APIResponse, SuccessResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Auth"])


def get_auth_service(db: Client = Depends(get_supabase)) -> AuthService:
    return AuthService(db)


def get_registrar(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Client = Depends(get_supabase),
) -> dict | None:
    """
    Admins may always register users (with any role). Anonymous callers may
    only self-register when ALLOW_PUBLIC_REGISTRATION is enabled, and then
    always as a field officer.
    """
    if credentials is not None:
        user = get_current_user(credentials, db)
        if user["role"] != ADMIN:
            raise forbidden("Only administrators can create accounts.")
        return user
    if settings.ALLOW_PUBLIC_REGISTRATION:
        return None
    raise forbidden("Public registration is disabled. Ask an administrator for an account.")


# ---------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------

@router.post("/login", response_model=APIResponse, status_code=status.HTTP_200_OK)
def login(
    request: LoginRequest,
    http_request: Request,
    service: AuthService = Depends(get_auth_service),
):
    client_ip = http_request.client.host if http_request.client else None
    data = service.login(request, ip_address=client_ip)
    return APIResponse(success=True, message="Login successful.", data=data)


@router.post("/refresh", response_model=APIResponse, status_code=status.HTTP_200_OK)
def refresh_session(
    request: RefreshSessionRequest,
    service: AuthService = Depends(get_auth_service),
):
    data = service.refresh_session(request)
    return APIResponse(success=True, message="Session refreshed successfully.", data=data)


@router.post("/forgot-password", response_model=SuccessResponse)
def forgot_password(
    request: ForgotPasswordRequest,
    service: AuthService = Depends(get_auth_service),
):
    service.forgot_password(str(request.email))
    # Identical response whether or not the account exists.
    return SuccessResponse(
        success=True,
        message="If an account exists for this email, password reset instructions have been sent.",
    )


@router.post("/reset-password", response_model=SuccessResponse)
def reset_password(
    request: ResetPasswordRequest,
    service: AuthService = Depends(get_auth_service),
):
    service.reset_password(request)
    return SuccessResponse(success=True, message="Password has been reset. Please sign in again.")


@router.post("/register", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
def register_user(
    request: RegisterUserRequest,
    registrar: dict | None = Depends(get_registrar),
    service: AuthService = Depends(get_auth_service),
):
    data = service.register_user(request, created_by=registrar)
    return APIResponse(success=True, message="User registered successfully.", data=data)


# ---------------------------------------------------------------------
# Authenticated
# ---------------------------------------------------------------------

@router.post("/logout", response_model=SuccessResponse, status_code=status.HTTP_200_OK)
def logout(
    current_user: dict = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
):
    service.logout(current_user["id"])
    return SuccessResponse(success=True, message="Logout successful.")


@router.get("/me", response_model=APIResponse, status_code=status.HTTP_200_OK)
def get_profile(
    current_user: dict = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
):
    profile = service.get_profile(current_user["id"])
    return APIResponse(success=True, message="Profile fetched successfully.", data=profile)


@router.put("/profile", response_model=APIResponse, status_code=status.HTTP_200_OK)
def update_profile(
    request: UpdateProfileRequest,
    current_user: dict = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
):
    profile = service.update_profile(current_user["id"], request)
    return APIResponse(success=True, message="Profile updated successfully.", data=profile)


@router.put("/password", response_model=SuccessResponse, status_code=status.HTTP_200_OK)
def change_password(
    request: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
):
    service.change_password(current_user["id"], request)
    return SuccessResponse(success=True, message="Password changed successfully. Please sign in again.")
