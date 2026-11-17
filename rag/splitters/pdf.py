import re
from bisect import bisect_right
from collections import defaultdict

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .base import BaseSplitter


class PDFSplitter(BaseSplitter):
    PAGE_JOINER = "\n\n"

    def __init__(self, chunk_size: int = 1000, chunk_overlap: int = 150):
        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""],
            add_start_index=True,
        )

    def split(self, docs: list[Document]) -> list[Document]:
        groups: dict[str, list[Document]] = defaultdict(list)
        for d in docs:
            groups[d.metadata["source_id"]].append(d)

        chunks: list[Document] = []
        for source_id, group in groups.items():
            if all("page" in d.metadata for d in group):
                chunks.extend(self._split_paged(source_id, group))
            else:
                chunks.extend(self._split_plain(source_id, group))
        return chunks
    def _split_paged(self, source_id: str, pages: list[Document]) -> list[Document]:
        texts, starts, page_nums, ocr_flags = [], [], [], {}
        offset = 0
        for p in pages:
            text = self._clean(p.page_content)
            if not text:
                continue
            starts.append(offset)
            page_nums.append(p.metadata["page"])
            ocr_flags[p.metadata["page"]] = p.metadata.get("ocr", False)
            texts.append(text)
            offset += len(text) + len(self.PAGE_JOINER)

        if not texts:
            return []

        full_text = self.PAGE_JOINER.join(texts)
        base = {k: v for k, v in pages[0].metadata.items() if k not in ("page", "ocr")}

        result = []
        for i, chunk in enumerate(self._splitter.create_documents([full_text])):
            start = chunk.metadata["start_index"]
            end = start + len(chunk.page_content) - 1

            first = page_nums[bisect_right(starts, start) - 1]
            last = page_nums[bisect_right(starts, end) - 1]

            result.append(
                Document(
                    page_content=chunk.page_content,
                    metadata={
                        **base,
                        "chunk_id": f"{source_id}:{i}",
                        "chunk_index": i,
                        "page_start": first,
                        "page_end": last,
                        "ocr": any(ocr_flags[n] for n in page_nums if first <= n <= last),
                    },
                )
            )
        return result

    def _split_plain(self, source_id: str, group: list[Document]) -> list[Document]:
        chunks = self._splitter.split_documents(group)
        for i, c in enumerate(chunks):
            c.metadata.pop("start_index", None)
            c.metadata.update(chunk_id=f"{source_id}:{i}", chunk_index=i)
        return chunks

    @staticmethod
    def _clean(text: str) -> str:
        text = text.replace("\x00", "")
        text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
        text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
        