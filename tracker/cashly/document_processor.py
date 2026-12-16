from __future__ import annotations

import mimetypes
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

import pandas as pd
import pymupdf
from PIL import Image

from .receipt_ocr import ReceiptOcrUnavailable, read_receipt_text


MAX_DOCUMENT_SIZE = 25 * 1024 * 1024
MAX_DOCUMENTS_PER_REQUEST = 5
ALLOWED_EXTENSIONS = {
    ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff",
    ".avif", ".heic", ".heif",
    ".csv", ".txt", ".md", ".json", ".xml", ".html", ".htm", ".rtf",
    ".docx", ".xlsx", ".pptx",
}
PDF_SIGNATURE = b"%PDF-"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8\xff"
WEBP_SIGNATURE = b"RIFF"
GIF_SIGNATURES = (b"GIF87a", b"GIF89a")
BMP_SIGNATURE = b"BM"
TIFF_SIGNATURES = (b"II*\x00", b"MM\x00*")
ZIP_SIGNATURE = b"PK\x03\x04"


class UnsafeDocumentError(ValueError):
    pass


def validate_document(upload) -> tuple[str, str]:
    extension = Path(upload.name).suffix.casefold()
    if extension not in ALLOWED_EXTENSIONS:
        raise UnsafeDocumentError(
            "Unsupported file format. Attach a common image or document format "
            "such as JPG, JPEG, PNG, WEBP, PDF, CSV, text, DOCX, XLSX, or PPTX."
        )
    if upload.size <= 0:
        raise UnsafeDocumentError("The selected file is empty.")
    if upload.size > MAX_DOCUMENT_SIZE:
        raise UnsafeDocumentError("Each attachment must be 25 MB or smaller.")

    upload.seek(0)
    signature = upload.read(8)
    upload.seek(0)
    mime_type = mimetypes.guess_type(upload.name)[0] or ""
    if extension == ".pdf":
        if not signature.startswith(PDF_SIGNATURE):
            raise UnsafeDocumentError("The PDF file signature is invalid.")
        mime_type = "application/pdf"
    elif extension in {".jpg", ".jpeg"}:
        if not signature.startswith(JPEG_SIGNATURE):
            raise UnsafeDocumentError("The JPG/JPEG file signature is invalid.")
        mime_type = "image/jpeg"
    elif extension == ".png":
        if not signature.startswith(PNG_SIGNATURE):
            raise UnsafeDocumentError("The PNG file signature is invalid.")
        mime_type = "image/png"
    elif extension == ".webp":
        upload.seek(0)
        header = upload.read(12)
        upload.seek(0)
        if not (header.startswith(WEBP_SIGNATURE) and header[8:12] == b"WEBP"):
            raise UnsafeDocumentError("The WEBP file signature is invalid.")
        mime_type = "image/webp"
    elif extension == ".gif":
        if not signature.startswith(GIF_SIGNATURES):
            raise UnsafeDocumentError("The GIF file signature is invalid.")
        mime_type = "image/gif"
    elif extension == ".bmp":
        if not signature.startswith(BMP_SIGNATURE):
            raise UnsafeDocumentError("The BMP file signature is invalid.")
        mime_type = "image/bmp"
    elif extension in {".tif", ".tiff"}:
        if not signature.startswith(TIFF_SIGNATURES):
            raise UnsafeDocumentError("The TIFF file signature is invalid.")
        mime_type = "image/tiff"
    elif extension in {".avif", ".heic", ".heif"}:
        upload.seek(0)
        header = upload.read(16)
        upload.seek(0)
        if b"ftyp" not in header:
            raise UnsafeDocumentError("The image container signature is invalid.")
        mime_type = (
            "image/avif"
            if extension == ".avif"
            else "image/heif"
        )
    elif extension == ".csv":
        try:
            upload.read(4096).decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise UnsafeDocumentError("The CSV file must use UTF-8 text.") from error
        upload.seek(0)
        mime_type = "text/csv"
    elif extension in {".txt", ".md", ".json", ".xml", ".html", ".htm", ".rtf"}:
        try:
            upload.read(8192).decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise UnsafeDocumentError("This text document must use UTF-8 text.") from error
        upload.seek(0)
        mime_type = mimetypes.guess_type(upload.name)[0] or "text/plain"
    elif extension in {".docx", ".xlsx", ".pptx"}:
        if not signature.startswith(ZIP_SIGNATURE):
            raise UnsafeDocumentError("The Office document signature is invalid.")
        try:
            if not zipfile.is_zipfile(upload):
                raise UnsafeDocumentError("The Office document is invalid.")
        except (OSError, zipfile.BadZipFile) as error:
            raise UnsafeDocumentError("The Office document is invalid.") from error
        upload.seek(0)
        mime_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if extension == ".docx"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if extension == ".xlsx"
            else "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        )
    return extension, mime_type


def _extract_office_text(path: Path, extension: str) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            if extension == ".docx":
                names = [name for name in archive.namelist() if name.startswith("word/") and name.endswith(".xml")]
            elif extension == ".xlsx":
                names = [name for name in archive.namelist() if name.startswith("xl/worksheets/") and name.endswith(".xml")]
            else:
                names = [name for name in archive.namelist() if name.startswith("ppt/slides/") and name.endswith(".xml")]

            chunks = []
            for name in sorted(names):
                try:
                    root = ET.fromstring(archive.read(name))
                except ET.ParseError:
                    continue
                for element in root.iter():
                    if element.tag.rsplit("}", 1)[-1] in {"t", "text"}:
                        if element.text:
                            chunks.append(element.text)
            return "\n".join(chunks).strip() or "(No selectable text was found in this Office document.)"
    except (OSError, zipfile.BadZipFile) as error:
        raise UnsafeDocumentError("The Office document could not be read.") from error


def extract_document_text(file_path: str | Path, extension: str) -> str:
    path = Path(file_path)
    extension = extension.casefold()
    if extension == ".pdf":
        parts = []
        with pymupdf.open(path) as pdf:
            for page in pdf:
                parts.append(page.get_text("text"))
        text = "\n".join(parts).strip()
        return text or "(No selectable text was found in this PDF.)"
    if extension in {
        ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff",
        ".avif", ".heic", ".heif",
    }:
        try:
            with Image.open(path) as image:
                if getattr(image, "n_frames", 1) > 1:
                    image.seek(0)
                image.verify()
            return read_receipt_text(path)
        except ReceiptOcrUnavailable as error:
            return f"[OCR unavailable: {error}]"
        except Exception as error:
            raise UnsafeDocumentError("The uploaded image is invalid or unreadable.") from error
    if extension == ".csv":
        try:
            frame = pd.read_csv(path)
        except Exception as error:
            raise UnsafeDocumentError("The CSV file could not be parsed.") from error
        if len(frame) > 5000:
            frame = frame.head(5000)
        return "CSV columns: " + ", ".join(str(column) for column in frame.columns) + "\n" + frame.to_csv(index=False)
    if extension in {".txt", ".md", ".json", ".xml", ".html", ".htm", ".rtf"}:
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as error:
            raise UnsafeDocumentError("The text document could not be decoded.") from error
    if extension in {".docx", ".xlsx", ".pptx"}:
        return _extract_office_text(path, extension)
    raise UnsafeDocumentError("Unsupported document type.")
