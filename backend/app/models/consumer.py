from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.models.enums import MeterType


class ConsumerCreate(BaseModel):
    consumer_number: str = Field(..., min_length=1, max_length=30)
    account_number: str = Field(..., min_length=1, max_length=30)
    consumer_name: str = Field(..., min_length=1, max_length=150)
    address: str = Field(..., min_length=1)
    phone_number: Optional[str] = Field(default=None, max_length=20)
    meter_number: str = Field(..., min_length=1, max_length=50)
    meter_type: MeterType
    subdivision: Optional[str] = Field(default=None, max_length=100)
    feeder: Optional[str] = Field(default=None, max_length=100)
    cycle: Optional[str] = Field(default=None, max_length=50)
    # Initial meter baseline; defaults to 0 in the database.
    previous_reading: Optional[float] = Field(default=0, ge=0, lt=100_000_000)


class ConsumerUpdate(BaseModel):
    consumer_name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    address: Optional[str] = None
    phone_number: Optional[str] = Field(default=None, max_length=20)
    subdivision: Optional[str] = Field(default=None, max_length=100)
    feeder: Optional[str] = Field(default=None, max_length=100)
    cycle: Optional[str] = Field(default=None, max_length=50)


class ConsumerResponse(BaseModel):
    id: str
    consumer_number: str
    account_number: str
    consumer_name: str
    address: str
    phone_number: Optional[str] = None
    meter_number: str
    meter_type: MeterType
    subdivision: Optional[str] = None
    feeder: Optional[str] = None
    cycle: Optional[str] = None
    previous_reading: Optional[float] = None
    is_active: bool = True
    archived_at: Optional[datetime] = None


class ConsumerSearchRequest(BaseModel):
    consumer_number: Optional[str] = Field(default=None, max_length=50)
    account_number: Optional[str] = Field(default=None, max_length=50)
    consumer_name: Optional[str] = Field(default=None, max_length=150)
    subdivision: Optional[str] = Field(default=None, max_length=100)
