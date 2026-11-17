from dataclasses import dataclass, field
from typing import Any

@dataclass
class Page:
    page_number: int
    text: str


@dataclass
class PDFDocument:
    source_id:str
    source_type:str
    title:str
    pages: list[Page]
    meta_data:dict[str, Any] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not any(p.text.strip() for p in self.pages)

@dataclass
class Document:
    source_id:str
    source_type:str
    title:str
    raw_text: str
    meta_data:dict[str, Any] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not self.raw_text or not self.raw_text.strip()
