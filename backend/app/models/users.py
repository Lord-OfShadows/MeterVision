from typing import Optional

from pydantic import BaseModel, EmailStr, Field

from app.models.enums import UserRole


class UserCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=72)
    role: UserRole
    phone_number: Optional[str] = Field(default=None, max_length=20)


class UserUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    role: Optional[UserRole] = None
    phone_number: Optional[str] = Field(default=None, max_length=20)


class UserResponse(BaseModel):
    id: str
    name: str
    email: EmailStr
    role: UserRole
    phone_number: Optional[str] = None
    is_active: bool = True
