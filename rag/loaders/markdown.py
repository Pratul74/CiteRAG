from pathlib import Path

from markdown_it import MarkdownIt

from .base import BaseLoader
from .document import Document
from .exceptions import LoaderError
from utils import hash_id


class MarkdownLoader(BaseLoader):
    def load(self, source: str | Path | bytes) -> list[Document]:
        text, filename = self._read(source)
        if not text.strip():
            raise LoaderError(f"Empty markdown file: {filename}")

        doc_id = hash_id(text)
        lines = text.splitlines()
        tokens = MarkdownIt().parse(text)

        heads = [
            (t.map[0], t.map[1], int(t.tag[1]), tokens[i + 1].content)
            for i, t in enumerate(tokens)
            if t.type == "heading_open" and t.level == 0
        ]

        blocks: list[tuple[int, int, list[tuple[int, str]], int]] = []
        first_start = heads[0][0] if heads else len(lines)

        if first_start > 0:
            blocks.append((0, first_start, [], 0))

        stack: list[tuple[int, str]] = []
        for idx, (start, head_end, level, title) in enumerate(heads):
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            end = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
            blocks.append((start, end, list(stack), head_end))

        docs: list[Document] = []
        for start, end, hstack, body_start in blocks:
            body = "\n".join(lines[body_start:end]).strip()
            if not body:
                continue

            titles = [t for _, t in hstack]
            heading = titles[-1] if titles else None
            heading_path = " > ".join(titles) if titles else filename
            n = len(docs)

            docs.append(
                Document(
                    source_id=hash_id(f"{doc_id}:{n}"),
                    source_type="markdown",
                    title=heading or filename,
                    raw_text=body,
                    meta_data={
                        "filename": filename,
                        "parent_id": doc_id,
                        "section_index": n,
                        "heading": heading,
                        "heading_path": heading_path,
                        "level": hstack[-1][0] if hstack else 0,
                        "start_line": start + 1,
                        "end_line": end,
                    },
                )
            )

        if not docs:
            raise LoaderError(f"No content found in markdown file: {filename}")
        return docs

    @staticmethod
    def _read(source: str | Path | bytes) -> tuple[str, str]:
        if isinstance(source, (str, Path)) and Path(source).exists():
            path = Path(source)
            return path.read_text(encoding="utf-8", errors="replace"), path.name
        if isinstance(source, bytes):
            return source.decode("utf-8", errors="replace"), "uploaded.md"
        return str(source), "inline.md"


if __name__ == "__main__":
    response = MarkdownLoader().load()