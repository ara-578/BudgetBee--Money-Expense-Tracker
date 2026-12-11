from pathlib import Path


class ReceiptOcrUnavailable(RuntimeError):
    """Raised when the optional local Tesseract OCR dependency is unavailable."""


def read_receipt_text(image_path: str | Path) -> str:
    try:
        import pytesseract
        from PIL import Image
    except ImportError as error:
        raise ReceiptOcrUnavailable(
            "Local receipt OCR requires the optional pytesseract and Pillow "
            "packages, plus a local Tesseract executable."
        ) from error

    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"Receipt image not found: {path}")
    try:
        return pytesseract.image_to_string(Image.open(path)).strip()
    except pytesseract.pytesseract.TesseractNotFoundError as error:
        raise ReceiptOcrUnavailable(
            "Tesseract is not installed or is not available on PATH."
        ) from error
