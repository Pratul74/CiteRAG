from .base import BaseRepository
from models import Document

class DocumentRepo(BaseRepository[Document]):
    def __init__(self, db):
        super().__init__(Document, db)

    async def create(self, **kwargs):
        return await super().create(**kwargs)