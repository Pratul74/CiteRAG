from pathlib import Path

import pymupdf
import pytesseract
from pytesseract import TesseractNotFoundError

from core.config import settings
from .base import BaseLoader
from .document import PDFDocument, Page
from .exceptions import LoaderError
from utils import hash_id


class PDFLoader(BaseLoader):

    MIN_CHAR_LEN = 20

    def load(self, source: str | Path | bytes) -> PDFDocument:

        if isinstance(source, (str, Path)):
            raw_bytes = Path(source).read_bytes()
            filename = Path(source).name
        else:
            raw_bytes = source
            filename = "uploaded.pdf"

        try:
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        except Exception as exc:
            raise LoaderError(
                "The PDF is malformed or truncated. Upload a readable PDF.",
                code="invalid_pdf",
            ) from exc

        try:
            if doc.needs_pass:
                raise LoaderError(
                    "Password-protected PDFs are not supported.",
                    code="encrypted_pdf",
                )
            if doc.page_count == 0:
                raise LoaderError("The PDF contains no pages.", code="empty_pdf")
            if doc.page_count > settings.MAX_PDF_PAGES:
                raise LoaderError(
                    f"The PDF exceeds the {settings.MAX_PDF_PAGES}-page limit.",
                    code="page_limit_exceeded",
                )

            pages = []
            ocr_pages = []
            for page_no, page in enumerate(doc):
                text = page.get_text("text").strip()
                if len(text) < self.MIN_CHAR_LEN:
                    try:
                        text = self._ocr_page(page).strip()
                    except TesseractNotFoundError as exc:
                        raise LoaderError(
                            "This PDF has scanned pages, but OCR is unavailable. Upload a searchable PDF.",
                            code="ocr_unavailable",
                        ) from exc
                    except Exception as exc:
                        raise LoaderError(
                            "Scanned PDF pages could not be read. Upload a searchable PDF.",
                            code="ocr_failed",
                        ) from exc
                    ocr_pages.append(page_no)
                pages.append(Page(page_number=page_no, text=text))
        except LoaderError:
            raise
        except Exception as exc:
            raise LoaderError(
                "The PDF is malformed or truncated. Upload a readable PDF.",
                code="invalid_pdf",
            ) from exc
        finally:
            doc.close()

        if not any(page.text.strip() for page in pages):
            raise LoaderError(
                "The PDF has no extractable text. It may be image-only or blank; upload a searchable PDF.",
                code="image_only_pdf",
            )

        return PDFDocument(
            source_id=hash_id(raw_bytes),
            source_type="pdf",
            title=filename,
            pages=pages,
            meta_data={
                "filename": filename,
                "page_count": len(pages),
                "ocr_pages": ocr_pages,
            },
        )

    def _ocr_page(self, page: pymupdf.Page) -> str:

        pix = page.get_pixmap(dpi=300)

        image = pix.pil_image()

        return pytesseract.image_to_string(image)
        

        
