from langchain_core.documents import Document
from langchain_text_splitters import Language, RecursiveCharacterTextSplitter

from .base import BaseSplitter


class MarkdownSplitter(BaseSplitter):
    def __init__(self, chunk_size: int = 1000, chunk_overlap: int = 150):
        self.chunk_size = chunk_size
        self._char_splitter = RecursiveCharacterTextSplitter.from_language(
            Language.MARKDOWN,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )

    def split(self, docs: list[Document]) -> list[Document]:
        final: list[Document] = []

        for doc in docs:
            text = doc.page_content.strip()
            if not text:
                continue

            pieces = [text] if len(text) <= self.chunk_size else self._char_splitter.split_text(text)

            for i, piece in enumerate(pieces):
                final.append(
                    Document(
                        page_content=piece,
                        metadata={
                            **doc.metadata,
                            "chunk_index": i,
                            "chunk_count": len(pieces),
                        },
                    )
                )
        return final
