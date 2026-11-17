from langchain_core.documents import Document as LCDocument
from rag.loaders.document import PDFDocument

def to_langchain_document(docs) -> list[LCDocument]:
    if not isinstance(docs, list):
        docs = [docs]
    out: list[LCDocument] = []
    for doc in docs:
        meta = {k: v for k,v in doc.meta_data.items() if k!="ocr_pages"}
        meta.update(
            source_id = doc.source_id,
            source_type = doc.source_type,
            title=doc.title,
        )
        if isinstance(doc, PDFDocument):
            ocr_pages = set(doc.meta_data.get('ocr_pages', []))
            for page in doc.pages:
                if not page.text.strip():
                    continue
                out.append(
                    LCDocument(
                        page_content=page.text,
                        metadata = {
                            **meta,
                            "page": page.page_number +1,
                            "ocr": page.page_number in ocr_pages,
                        },
                    )
                )
        else:
            out.append(LCDocument(
                page_content=doc.raw_text, metadata = meta
            ))
    return out