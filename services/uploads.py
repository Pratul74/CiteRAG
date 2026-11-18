from __future__ import annotations

import os
import unicodedata
from pathlib import Path

import chardet
import filetype

from core.config import settings


ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".markdown"}


class UploadValidationError(ValueError):
    def __init__(self, message: str, code: str = "unsupported_file_type"):
        super().__init__(message)
        self.code = code


def sanitize_filename(filename: str | None) -> str:
    raw = (filename or "uploaded.txt").replace("\\", "/").rsplit("/", 1)[-1]
    normalized = unicodedata.normalize("NFKC", raw)
    cleaned = "".join(
        char for char in normalized
        if char.isprintable() and char not in '<>:"|?*'
    ).strip().strip(".")[:200]
    return cleaned or "uploaded.txt"


def validate_upload_content(filename: str, contents: bytes) -> str:
    safe_name = sanitize_filename(filename)
    extension = Path(safe_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise UploadValidationError("Only PDF, TXT, and Markdown files are supported.")

    if extension == ".pdf":
        if b"%PDF-" not in contents[:1024]:
            raise UploadValidationError(
                "The uploaded file does not contain a valid PDF signature.",
                code="file_type_mismatch",
            )
        return safe_name

    detected = filetype.guess(contents)
    if detected is not None and not detected.mime.startswith("text/"):
        raise UploadValidationError(
            "The file content does not match a text or Markdown document.",
            code="file_type_mismatch",
        )

    encoding = chardet.detect(contents).get("encoding") or "utf-8"
    try:
        text = contents.decode(encoding, errors="strict")
    except (LookupError, UnicodeDecodeError) as exc:
        raise UploadValidationError(
            "The text file encoding is not supported.", code="invalid_text_encoding"
        ) from exc
    disallowed_controls = sum(
        ord(char) < 32 and char not in "\t\n\r\f" for char in text
    )
    if "\x00" in text or not text.strip() or disallowed_controls > max(1, len(text) // 100):
        raise UploadValidationError(
            "The file content does not appear to be readable text or Markdown.",
            code="file_type_mismatch",
        )
    return safe_name


def store_upload(document_id, filename: str, contents: bytes) -> str:
    directory = settings.UPLOAD_STORAGE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    suffix = Path(filename).suffix.lower()
    storage_key = f"{document_id.hex}{suffix}"
    target = directory / storage_key
    temporary = directory / f".{document_id.hex}.tmp"
    try:
        with temporary.open("xb") as upload_file:
            upload_file.write(contents)
            upload_file.flush()
            os.fsync(upload_file.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return storage_key


def stored_upload_path(storage_key: str) -> Path:
    if Path(storage_key).name != storage_key or storage_key in {".", ".."}:
        raise ValueError("Invalid internal upload key")
    root = settings.UPLOAD_STORAGE_DIR.resolve()
    path = (root / storage_key).resolve()
    if path.parent != root:
        raise ValueError("Invalid internal upload path")
    return path
