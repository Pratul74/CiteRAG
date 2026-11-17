import chardet
from pathlib import Path

from .base import BaseLoader
from .document import Document
from .exceptions import LoaderError
from utils import hash_id


class TextLoader(BaseLoader):
    def __init__(self, max_chars: int = 1500):
        self.max_chars = max_chars

    def load(self, source: str | Path | bytes) -> list[Document]:
        if isinstance(source, (str, Path)) and Path(source).exists():
            raw_bytes = Path(source).read_bytes()
            filename = Path(source).name
        elif isinstance(source, bytes):
            raw_bytes = source
            filename = "uploaded.txt"
        else:
            raw_bytes = str(source).encode("utf-8")
            filename = "inline.txt"

        encoding = chardet.detect(raw_bytes).get("encoding") or "utf-8"
        try:
            text = raw_bytes.decode(encoding, errors="replace")
        except LookupError:
            encoding = "utf-8"
            text = raw_bytes.decode(encoding, errors="replace")

        if not text.strip():
            raise LoaderError(f"Empty text file: {filename}")

        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.split("\n")

        doc_id = hash_id(raw_bytes)
        docs: list[Document] = []

        for start, end in self._pack(lines):
            body = "\n".join(lines[start:end]).strip()
            n = len(docs)
            start_line, end_line = start + 1, end

            docs.append(
                Document(
                    source_id=hash_id(f"{doc_id}:{n}"),
                    source_type="txt",
                    title=filename,
                    raw_text=body,
                    meta_data={
                        "filename": filename,
                        "detected_encoding": encoding,
                        "parent_id": doc_id,
                        "section_index": n,
                        "start_line": start_line,
                        "end_line": end_line,
                        "citation": f"{filename}, lines {start_line}-{end_line}"
                        if start_line != end_line
                        else f"{filename}, line {start_line}",
                    },
                )
            )

        return docs

    def _units(self, lines: list[str]) -> list[tuple[int, int]]:
        units, i, n = [], 0, len(lines)
        while i < n:
            if not lines[i].strip():
                i += 1
                continue
            j = i
            while j < n and lines[j].strip():
                j += 1

            if sum(len(l) + 1 for l in lines[i:j]) <= self.max_chars:
                units.append((i, j))
            else:
                s, size = i, 0
                for k in range(i, j):
                    ln = len(lines[k]) + 1
                    if size + ln > self.max_chars and k > s:
                        units.append((s, k))
                        s, size = k, 0
                    size += ln
                units.append((s, j))
            i = j
        return units

    def _pack(self, lines: list[str]) -> list[tuple[int, int]]:
        chunks: list[tuple[int, int]] = []
        cur: tuple[int, int] | None = None
        for s, e in self._units(lines):
            if cur is None:
                cur = (s, e)
            elif len("\n".join(lines[cur[0]:e])) <= self.max_chars:
                cur = (cur[0], e)
            else:
                chunks.append(cur)
                cur = (s, e)
        if cur:
            chunks.append(cur)
        return chunks


if __name__ == "__main__":
    response = TextLoader().load()
    for r in response:
        print(r)
        print("\n")


        