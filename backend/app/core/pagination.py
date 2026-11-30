"""
Offset pagination shared by list endpoints.

List endpoints keep returning a bare JSON array (backward compatible with
the Flutter app and dashboard) and expose paging metadata in headers:

    X-Total-Count  total rows matching the filters (when known)
    X-Page         1-based page number
    X-Page-Size    page size actually used

Ordering must always be stable: callers order by a timestamp AND `id`.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Query, Response

from app.core.config import settings

TOTAL_HEADER = "X-Total-Count"
PAGE_HEADER = "X-Page"
PAGE_SIZE_HEADER = "X-Page-Size"
EXPOSED_HEADERS = [TOTAL_HEADER, PAGE_HEADER, PAGE_SIZE_HEADER]


@dataclass(frozen=True)
class PageParams:
    page: int
    page_size: int

    @property
    def start(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def end(self) -> int:
        # PostgREST .range() is inclusive
        return self.start + self.page_size - 1


def page_params(
    page: int = Query(1, ge=1, description="1-based page number"),
    page_size: int = Query(
        None,
        ge=1,
        description="Rows per page (capped at MAX_PAGE_SIZE)",
    ),
) -> PageParams:
    size = page_size or settings.DEFAULT_PAGE_SIZE
    return PageParams(page=page, page_size=min(size, settings.MAX_PAGE_SIZE))


def set_page_headers(response: Response, params: PageParams, total: int | None) -> None:
    if total is not None:
        response.headers[TOTAL_HEADER] = str(total)
    response.headers[PAGE_HEADER] = str(params.page)
    response.headers[PAGE_SIZE_HEADER] = str(params.page_size)
