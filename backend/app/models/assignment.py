from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class AssignmentCreate(BaseModel):
    officer_id: str
    consumer_ids: List[str] = Field(..., min_length=1, max_length=500)


class AssignmentResponse(BaseModel):
    id: str
    officer_id: str
    consumer_id: str
    assigned_by: Optional[str] = None
    assigned_at: Optional[datetime] = None
    is_active: bool
