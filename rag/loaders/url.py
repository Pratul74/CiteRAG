import re
from datetime import datetime, timezone

import httpx
import trafilatura
from httpx import HTTPError

from .base import BaseLoader
from .document import Document
from .exceptions import LoaderError
from .markdown import MarkdownLoader
from utils import hash_id


class UrlLoader(BaseLoader):
    HEADERS = {
        "User-Agent": (
            "CiteRAG/1.0 "
            "(https://github.com/Pratul74/CiteRAG; "
            "pratulkumar74@gmail.com)"
        )
    }

    @staticmethod
    def _clean_markdown(text: str) -> str:
        text = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    def load(self, source: str) -> list[Document]:
        url = source.strip()
        try:
            resp = httpx.get(
                url,
                timeout=15,
                follow_redirects=True,
                headers=self.HEADERS,
            )
            resp.raise_for_status()
        except HTTPError as e:
            raise LoaderError(f"Failed to fetch url: {url}") from e

        extracted = trafilatura.bare_extraction(
            filecontent=resp.text,
            include_comments=False,
            include_tables=True,
            output_format="markdown",
        )
        body = (getattr(extracted, "text", None) or getattr(extracted, "raw_text", None) or "") if extracted else ""
        if len(body.strip()) < 50:
            raise LoaderError(
                f"Could not extract meaningful content from {url}. "
                "Page may be JS-rendered — consider a Playwright-based fetch fallback."
            )

        title = (extracted.title or "").strip() or url
        final_url = str(resp.url)
        parent_id = hash_id(url)
        fetched_at = datetime.now(timezone.utc).isoformat()
        sections = MarkdownLoader().load(self._clean_markdown(body).encode("utf-8"))

        docs: list[Document] = []
        for n, sec in enumerate(sections):
            heading = sec.meta_data.get("heading")
            heading_path = sec.meta_data["heading_path"] if heading else title
            if heading and heading_path.startswith("uploaded.md"):
                heading_path = heading_path.replace("uploaded.md", title, 1)
            citation = f"{title} > {heading_path} ({final_url})" if heading_path != title else f"{title} ({final_url})"

            docs.append(
                Document(
                    source_id=hash_id(f"{parent_id}:{n}"),
                    source_type="url",
                    title=title,
                    raw_text=sec.raw_text,
                    meta_data={
                        "url": url,
                        "final_url": final_url,
                        "fetched_at": fetched_at,
                        "status_code": resp.status_code,
                        "parent_id": parent_id,
                        "section_index": n,
                        "heading": heading,
                        "heading_path": heading_path,
                        "level": sec.meta_data.get("level", 0),
                        "citation": citation,
                    },
                )
            )
        return docs


if __name__ == "__main__":
    response = UrlLoader().load()









            
        