from langchain_mistralai import MistralAIEmbeddings
from .base import BaseEmbedding
import os

class MistralEmbedding(BaseEmbedding):
    def __init__(self, model: str = "mistral-embed", api_key: str | None = None):
        self.model = model
        kwargs={
            "model": model
        }
        resolved_key = api_key or os.getenv('MISTRAL_API_KEY')
        kwargs['api_key'] = resolved_key
        self.embedding_model = MistralAIEmbeddings(**kwargs)

    def embed(self, text: str) -> list[float]:
        return self.embedding_model.embed_query(text)

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self.embedding_model.embed_documents(texts)

    async def aembed(self, text: str) -> list[float]:
        return await self.embedding_model.aembed_query(text)

    async def aembed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await self.embedding_model.aembed_documents(texts)

        
        

