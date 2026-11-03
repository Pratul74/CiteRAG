from abc import ABC, abstractmethod

class BaseEmbedding(ABC):
    @abstractmethod
    def embed(self, text: str) -> list[float]:
        pass

    @abstractmethod
    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        pass

    @abstractmethod
    async def aembed(self, text: str) -> list[float]:
        pass

    @abstractmethod
    async def aembed_batch(self, texts: list[str]) -> list[list[float]]:
        pass
