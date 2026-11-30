from functools import lru_cache

from supabase import Client, create_client

from app.core.config import settings


@lru_cache(maxsize=1)
def create_supabase_client() -> Client:
    """Process-wide Supabase client (service-role key), created on first use."""
    return create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_KEY)


def get_supabase() -> Client:
    """FastAPI dependency (overridden with a fake in tests)."""
    return create_supabase_client()
