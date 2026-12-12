from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection

from config.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenActionError,
    custom_exception_handler,
)
from config.storage import save_uploaded_media


@pytest.mark.django_db
def test_postgres_backend_and_baku_timezone():
    assert connection.vendor == "postgresql"
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        assert cursor.fetchone() == (1,)
    assert settings.TIME_ZONE == "Asia/Baku"
    assert settings.USE_TZ is True


def test_openapi_schema_endpoint_returns_200(api_client):
    response = api_client.get("/api/schema/")
    assert response.status_code == 200
    assert "openapi" in response.content.decode("utf-8").lower()


def test_swagger_docs_endpoint_returns_200(api_client):
    response = api_client.get("/api/docs/")
    assert response.status_code == 200
    assert "swagger" in response.content.decode("utf-8").lower()


def test_cors_allows_expo_dev_origin(api_client):
    response = api_client.get("/api/schema/", HTTP_ORIGIN="http://localhost:8081")
    assert response.status_code == 200
    assert response.headers.get("Access-Control-Allow-Origin") in {
        "http://localhost:8081",
        "*",
    }


def test_custom_exception_handler_status_codes():
    assert settings.REST_FRAMEWORK["EXCEPTION_HANDLER"] == (
        "config.exceptions.custom_exception_handler"
    )

    conflict_resp = custom_exception_handler(ConflictError("Slot already booked."), {})
    assert conflict_resp is not None
    assert conflict_resp.status_code == 409
    assert conflict_resp.data["detail"] == "Slot already booked."

    rule_resp = custom_exception_handler(BusinessRuleError("Invalid request."), {})
    assert rule_resp is not None
    assert rule_resp.status_code == 400
    assert rule_resp.data["detail"] == "Invalid request."

    forbidden_resp = custom_exception_handler(ForbiddenActionError("Not allowed."), {})
    assert forbidden_resp is not None
    assert forbidden_resp.status_code == 403
    assert forbidden_resp.data["detail"] == "Not allowed."


def test_save_uploaded_media_stores_valid_jpg_and_returns_url(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"
    uploaded = SimpleUploadedFile(
        "salon_cover.jpg", b"\xff\xd8\xff\xe0fakejpeg", content_type="image/jpeg"
    )

    url = save_uploaded_media(
        uploaded,
        subdir="salons",
        allowed_exts=(".jpg", ".jpeg", ".png"),
        max_mb=5,
    )

    assert isinstance(url, str)
    assert url.startswith("/media/salons/")
    assert url.endswith(".jpg")
    relative_path = url.removeprefix("/media/")
    assert Path(tmp_path / relative_path).exists()


def test_save_uploaded_media_rejects_disallowed_extension(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    uploaded = SimpleUploadedFile(
        "malware.exe", b"MZ\x90\x00", content_type="application/octet-stream"
    )

    with pytest.raises(BusinessRuleError):
        save_uploaded_media(
            uploaded,
            subdir="salons",
            allowed_exts=(".jpg", ".jpeg", ".png"),
            max_mb=5,
        )


def test_save_uploaded_media_rejects_oversized_file(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    uploaded = SimpleUploadedFile(
        "too_big.jpg", b"x" * (1024 * 1024 + 1), content_type="image/jpeg"
    )

    with pytest.raises(BusinessRuleError):
        save_uploaded_media(
            uploaded,
            subdir="salons",
            allowed_exts=(".jpg",),
            max_mb=1,
        )
