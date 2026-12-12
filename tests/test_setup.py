import runpy
from pathlib import Path
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection

from config.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenActionError,
    custom_exception_handler,
)
from config.storage import CloudinaryMediaStorage, save_uploaded_media

LOCAL_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}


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


def test_cors_regexes_gated_on_debug(api_client, monkeypatch, settings):
    settings_path = Path(settings.BASE_DIR) / "config" / "settings.py"
    monkeypatch.delenv("CORS_ALLOWED_ORIGIN_REGEXES", raising=False)

    monkeypatch.setenv("DEBUG", "True")
    dev_ns = runpy.run_path(str(settings_path))
    assert len(dev_ns["CORS_ALLOWED_ORIGIN_REGEXES"]) == 3

    settings.CORS_ALLOWED_ORIGIN_REGEXES = dev_ns["CORS_ALLOWED_ORIGIN_REGEXES"]
    dev_resp = api_client.get("/api/schema/", HTTP_ORIGIN="http://192.168.1.25:8081")
    assert dev_resp.headers.get("Access-Control-Allow-Origin") == "http://192.168.1.25:8081"

    monkeypatch.setenv("DEBUG", "False")
    prod_ns = runpy.run_path(str(settings_path))
    assert prod_ns["CORS_ALLOWED_ORIGIN_REGEXES"] == []

    settings.CORS_ALLOWED_ORIGIN_REGEXES = prod_ns["CORS_ALLOWED_ORIGIN_REGEXES"]
    prod_resp = api_client.get("/api/schema/", HTTP_ORIGIN="http://192.168.1.25:8081")
    assert "Access-Control-Allow-Origin" not in prod_resp.headers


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


def test_custom_exception_handler_normalizes_django_validation_error():
    list_resp = custom_exception_handler(DjangoValidationError("Invalid field value."), {})
    assert list_resp is not None
    assert list_resp.status_code == 400
    assert list_resp.data == ["Invalid field value."]

    dict_resp = custom_exception_handler(
        DjangoValidationError({"email": ["Enter a valid email."]}),
        {},
    )
    assert dict_resp is not None
    assert dict_resp.status_code == 400
    assert dict_resp.data == {"email": ["Enter a valid email."]}

    assert custom_exception_handler(RuntimeError("unexpected"), {}) is None


def test_save_uploaded_media_stores_valid_jpg_and_returns_url(tmp_path, settings):
    settings.STORAGES = LOCAL_STORAGES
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


def test_save_uploaded_media_sanitizes_subdir_traversal(tmp_path, settings):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"
    uploaded = SimpleUploadedFile(
        "photo.png", b"\x89PNG\r\n\x1a\n", content_type="image/png"
    )

    url = save_uploaded_media(
        uploaded,
        subdir="../salons/../../photos",
        allowed_exts=(".png",),
        max_mb=5,
    )

    assert ".." not in url
    assert url.startswith("/media/salons/photos/")
    relative_path = url.removeprefix("/media/")
    saved_file = (tmp_path / relative_path).resolve()
    assert saved_file.exists()
    assert saved_file.is_relative_to(tmp_path.resolve())


def test_save_uploaded_media_rejects_missing_and_empty_files(tmp_path, settings):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path

    with pytest.raises(BusinessRuleError):
        save_uploaded_media(None, subdir="salons", allowed_exts=(".jpg",))

    empty_file = SimpleUploadedFile("empty.jpg", b"", content_type="image/jpeg")
    with pytest.raises(BusinessRuleError):
        save_uploaded_media(empty_file, subdir="salons", allowed_exts=(".jpg",))


def test_save_uploaded_media_rejects_disallowed_extension(tmp_path, settings):
    settings.STORAGES = LOCAL_STORAGES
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
    settings.STORAGES = LOCAL_STORAGES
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


def test_cloudinary_media_storage_methods_and_dispatch(settings):
    storage = CloudinaryMediaStorage()
    assert storage.exists("salons/avatar.jpg") is False
    assert (
        storage.url("https://res.cloudinary.com/demo/image/upload/salons/avatar.jpg")
        == "https://res.cloudinary.com/demo/image/upload/salons/avatar.jpg"
    )

    uploaded = SimpleUploadedFile("avatar.jpg", b"\xff\xd8\xff\xe0img", content_type="image/jpeg")
    with patch("config.storage.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/demo/image/upload/salons/avatar.jpg"
        }
        saved = storage._save("salons/avatar.jpg", uploaded)
        assert saved == "https://res.cloudinary.com/demo/image/upload/salons/avatar.jpg"
        mock_upload.assert_called_once_with(
            uploaded,
            resource_type="auto",
            public_id="avatar",
            folder="salons",
        )

        mock_upload.reset_mock()
        storage._save("root.jpg", uploaded)
        mock_upload.assert_called_once_with(
            uploaded,
            resource_type="auto",
            public_id="root",
        )

    settings.STORAGES = {
        "default": {"BACKEND": "config.storage.CloudinaryMediaStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }
    with patch("config.storage.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {
            "secure_url": "https://res.cloudinary.com/demo/image/upload/salons/mocked.jpg"
        }
        returned_url = save_uploaded_media(
            SimpleUploadedFile("cover.jpg", b"\xff\xd8\xff\xe0img", content_type="image/jpeg"),
            subdir="salons",
            allowed_exts=(".jpg",),
        )
        assert returned_url == "https://res.cloudinary.com/demo/image/upload/salons/mocked.jpg"
