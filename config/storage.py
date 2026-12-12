import uuid
from pathlib import Path

import cloudinary.uploader
from django.core.files.storage import Storage, default_storage
from django.utils.deconstruct import deconstructible

from config.exceptions import BusinessRuleError


@deconstructible
class CloudinaryMediaStorage(Storage):
    """Minimal Django Storage backend backed by Cloudinary when CLOUDINARY_URL is set."""

    def _save(self, name, content):
        folder = str(Path(name).parent).replace("\\", "/")
        public_id = Path(name).stem
        options = {"resource_type": "auto", "public_id": public_id}
        if folder and folder != ".":
            options["folder"] = folder
        result = cloudinary.uploader.upload(content, **options)
        return result["secure_url"]

    def url(self, name):
        return name

    def exists(self, name):
        return False


def save_uploaded_media(
    uploaded_file,
    subdir: str,
    allowed_exts: tuple[str, ...],
    max_mb: int = 5,
) -> str:
    """Validate and save an uploaded media file via Django default_storage, returning its URL."""
    if not uploaded_file or not getattr(uploaded_file, "name", None):
        raise BusinessRuleError("No file provided.")

    ext = Path(uploaded_file.name).suffix.lower()
    normalized_exts = {
        e.lower() if e.startswith(".") else f".{e.lower()}" for e in allowed_exts
    }
    if ext not in normalized_exts:
        raise BusinessRuleError(
            f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(normalized_exts))}."
        )

    size = getattr(uploaded_file, "size", 0) or 0
    if size <= 0:
        raise BusinessRuleError("Uploaded file is empty.")
    if size > max_mb * 1024 * 1024:
        raise BusinessRuleError(f"File exceeds maximum allowed size of {max_mb} MB.")

    clean_parts = [
        p
        for p in subdir.replace("\\", "/").split("/")
        if p and p not in (".", "..") and ":" not in p
    ]
    clean_subdir = "/".join(clean_parts)
    filename = f"{uuid.uuid4().hex}{ext}"
    relative_path = f"{clean_subdir}/{filename}" if clean_subdir else filename

    saved_name = default_storage.save(relative_path, uploaded_file)
    return default_storage.url(saved_name)
