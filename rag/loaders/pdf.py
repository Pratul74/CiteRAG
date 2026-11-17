from pathlib import Path

import pymupdf
import pytesseract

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

        with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:

            pages = []
            ocr_pages = []

            for page_no, page in enumerate(doc):

                text = page.get_text("text").strip()

                if len(text)<self.MIN_CHAR_LEN:
                    text=self._ocr_page(page)
                    ocr_pages.append(page_no)

                pages.append(
                    Page(page_number=page_no, text=text)
                )


        if not pages:
            raise LoaderError(f"Text not found in {filename}")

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
        

        
