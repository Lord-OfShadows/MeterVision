"""
app/routers/images.py

  POST   /images/upload      officer (own reading), admin
  GET    /images/            admin, lcr
  GET    /images/{id}        admin, lcr / officer (own reading)
  DELETE /images/{id}        admin

Handlers are plain `def`: the Supabase client, Pillow and OpenCV are all
blocking, so FastAPI runs them in its threadpool instead of on the event
loop.
"""

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from supabase import Client

from app.core.deps import get_supabase
from app.core.pagination import PageParams, page_params, set_page_headers
from app.core.security import ADMIN, OFFICER, require_admin, require_admin_or_lcr, require_any_role, require_role
from app.models.enums import ImageQuality
from app.models.image import ImageResponse, ImageUploadRequest, ImageUploadResponse
from app.services.image_service import ImageService

router = APIRouter(prefix="/images", tags=["Images"])


def get_image_service(db: Client = Depends(get_supabase)) -> ImageService:
    return ImageService(db)


@router.post("/upload", response_model=ImageUploadResponse)
def upload_image(
    reading_id: str = Form(...),
    latitude: float | None = Form(None),
    longitude: float | None = Form(None),
    file: UploadFile = File(...),
    current_user: dict = Depends(require_role(OFFICER, ADMIN)),
    service: ImageService = Depends(get_image_service),
):
    request = ImageUploadRequest(reading_id=reading_id, latitude=latitude, longitude=longitude)
    return service.upload_image(current_user, request, file)


@router.get("/", response_model=list[ImageResponse])
def list_images(
    response: Response,
    quality: ImageQuality | None = None,
    paging: PageParams = Depends(page_params),
    current_user: dict = Depends(require_admin_or_lcr),
    service: ImageService = Depends(get_image_service),
):
    rows, total = service.list_images(quality.value if quality else None, paging.start, paging.end)
    set_page_headers(response, paging, total)
    return rows


@router.get("/{image_id}", response_model=ImageResponse)
def get_image(
    image_id: str,
    current_user: dict = Depends(require_any_role),
    service: ImageService = Depends(get_image_service),
):
    return service.get_image(current_user, image_id)


@router.delete("/{image_id}")
def delete_image(
    image_id: str,
    current_user: dict = Depends(require_admin),
    service: ImageService = Depends(get_image_service),
):
    return service.delete_image(image_id, current_user["id"])
