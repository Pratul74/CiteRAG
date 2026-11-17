from pydantic import BaseModel, Field
from pathlib import Path

class DocumentStats:

    document_type: str

    total_words: int

    total_sentences: int

    total_paragraphs: int

    avg_paragraph_length: float

    heading_count: int

    code_block_count: int

    table_count: int

    list_count: int


class DocumentCreate(BaseModel):
    title: str
    source: str
