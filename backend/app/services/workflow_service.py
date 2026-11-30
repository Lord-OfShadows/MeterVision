"""
app/services/workflow_service.py

Calls the transactional PostgreSQL functions from migration 015 through
Supabase RPC. All multi-row workflow mutations (ingest, approve, reject,
LCR decisions) go through here so they are atomic in the database.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from supabase import Client

from app.core.db_errors import to_http


class WorkflowService:

    def __init__(self, db: Client):
        self.db = db

    def _rpc(self, function: str, params: dict, operation: str) -> dict:
        try:
            response = self.db.rpc(function, params).execute()
        except Exception as exc:  # noqa: BLE001 - mapped to a proper HTTP error
            raise to_http(exc, operation)
        data = response.data
        if isinstance(data, list):  # some PostgREST versions wrap scalars
            data = data[0] if data else {}
        return data or {}

    def ingest_reading(
        self,
        client_reading_id: UUID,
        consumer_id: str,
        officer_id: str,
        reading_value: float,
        latitude: float | None,
        longitude: float | None,
        captured_at: datetime,
        device_id: str | None,
        track_sync: bool,
    ) -> dict:
        return self._rpc(
            "mv_ingest_reading",
            {
                "p_client_reading_id": str(client_reading_id),
                "p_consumer_id": consumer_id,
                "p_officer_id": officer_id,
                "p_reading_value": reading_value,
                "p_latitude": latitude,
                "p_longitude": longitude,
                "p_captured_at": captured_at.isoformat(),
                "p_device_id": device_id,
                "p_track_sync": track_sync,
            },
            "submit the reading",
        )

    def approve_reading(self, reading_id: str, actor_id: str, remarks: str | None, corrected: float | None) -> dict:
        return self._rpc(
            "mv_approve_reading",
            {
                "p_reading_id": reading_id,
                "p_actor": actor_id,
                "p_remarks": remarks,
                "p_corrected_value": corrected,
            },
            "approve the reading",
        )

    def reject_reading(self, reading_id: str, actor_id: str, remarks: str | None) -> dict:
        return self._rpc(
            "mv_reject_reading",
            {"p_reading_id": reading_id, "p_actor": actor_id, "p_remarks": remarks},
            "reject the reading",
        )

    def lcr_decide(
        self,
        case_id: str,
        actor_id: str,
        actor_role: str,
        decision: str,
        corrected: float | None,
        remarks: str | None,
    ) -> dict:
        return self._rpc(
            "mv_lcr_decide",
            {
                "p_case_id": case_id,
                "p_actor": actor_id,
                "p_actor_role": actor_role,
                "p_decision": decision,
                "p_corrected_value": corrected,
                "p_remarks": remarks,
            },
            "record the LCR decision",
        )
