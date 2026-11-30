"""
app/services/dashboard_service.py

Admin / LCR dashboard aggregates. Counts use PostgREST `count=exact` with
`limit(1)` so rows are not transferred. The trend chart fetches only
`created_at` for at most MAX_TREND_DAYS days.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from supabase import Client

from app.core.exceptions import validation_error
from app.models.dashboard import DashboardFilter, DashboardResponse, DashboardSummary, DashboardTrend

MAX_TREND_DAYS = 92


class DashboardService:

    def __init__(self, db: Client):
        self.db = db

    def get_dashboard(self, filters: DashboardFilter) -> DashboardResponse:
        if filters.from_date and filters.to_date and filters.from_date > filters.to_date:
            raise validation_error("from_date must be on or before to_date.")
        return DashboardResponse(
            summary=DashboardSummary(**self.get_summary(filters)),
            trends=[DashboardTrend(**t) for t in self.get_trends(filters)],
        )

    # ---------------------------------------------------------
    # helpers
    # ---------------------------------------------------------

    def _readings(self, filters: DashboardFilter, columns: str = "id", dated: bool = True):
        select = f"{columns}, consumers!inner(subdivision)" if filters.subdivision else columns
        query = self.db.table("meter_readings").select(select, count="exact")
        if filters.subdivision:
            query = query.eq("consumers.subdivision", filters.subdivision)
        if filters.officer_id:
            query = query.eq("officer_id", filters.officer_id)
        if dated and filters.from_date:
            query = query.gte("created_at", filters.from_date.isoformat())
        if dated and filters.to_date:
            query = query.lte("created_at", f"{filters.to_date.isoformat()}T23:59:59.999999")
        return query

    @staticmethod
    def _count(query) -> int:
        return query.limit(1).execute().count or 0

    # ---------------------------------------------------------
    # summary
    # ---------------------------------------------------------

    def get_summary(self, filters: DashboardFilter | None = None) -> dict:
        filters = filters or DashboardFilter()

        consumers = self.db.table("consumers").select("id", count="exact").is_("deleted_at", "null")
        if filters.subdivision:
            consumers = consumers.eq("subdivision", filters.subdivision)

        today_start = datetime.combine(date.today(), time.min, tzinfo=timezone.utc).isoformat()

        anomalies = self.db.table("anomalies").select(
            "id, meter_readings!inner(officer_id)" if filters.officer_id else "id", count="exact"
        ).eq("status", "pending")
        if filters.officer_id:
            anomalies = anomalies.eq("meter_readings.officer_id", filters.officer_id)

        return {
            "total_consumers": self._count(consumers),
            "total_readings": self._count(self._readings(filters)),
            # reviewed (approved) today, regardless of when captured
            "completed_today": self._count(
                self._readings(filters, dated=False).eq("reading_status", "completed").gte("reviewed_at", today_start)
            ),
            "pending_readings": self._count(self._readings(filters, dated=False).eq("reading_status", "pending")),
            "review_readings": self._count(self._readings(filters, dated=False).eq("reading_status", "review")),
            "anomalies": self._count(anomalies),
            "pending_lcr": self._count(
                self.db.table("lcr_cases").select("id", count="exact").in_("status", ["pending", "revisit_required"])
            ),
            "offline_pending": self._count(
                self.db.table("sync_queue").select("id", count="exact").eq("sync_status", "pending")
            ),
            "sync_failed": self._count(
                self.db.table("sync_queue").select("id", count="exact").eq("sync_status", "failed")
            ),
        }

    # ---------------------------------------------------------
    # trends
    # ---------------------------------------------------------

    def get_trends(self, filters: DashboardFilter | None = None) -> list[dict]:
        filters = filters or DashboardFilter()
        end_date = filters.to_date or date.today()
        start_date = filters.from_date or end_date - timedelta(days=6)
        if (end_date - start_date).days >= MAX_TREND_DAYS:
            start_date = end_date - timedelta(days=MAX_TREND_DAYS - 1)

        trend_filters = filters.model_copy(update={"from_date": start_date, "to_date": end_date})
        readings = self._readings(trend_filters, columns="created_at").range(0, 99_999).execute()

        anomalies = (
            self.db.table("anomalies").select("created_at")
            .gte("created_at", start_date.isoformat())
            .lte("created_at", f"{end_date.isoformat()}T23:59:59.999999")
            .range(0, 99_999)
            .execute()
        )

        reading_count: dict[str, int] = {}
        anomaly_count: dict[str, int] = {}
        for row in readings.data or []:
            day = str(row["created_at"])[:10]
            reading_count[day] = reading_count.get(day, 0) + 1
        for row in anomalies.data or []:
            day = str(row["created_at"])[:10]
            anomaly_count[day] = anomaly_count.get(day, 0) + 1

        result = []
        current = start_date
        while current <= end_date:
            key = current.isoformat()
            result.append({"date": current, "readings": reading_count.get(key, 0), "anomalies": anomaly_count.get(key, 0)})
            current += timedelta(days=1)
        return result
