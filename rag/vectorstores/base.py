from abc import ABC, abstractmethod
from models import Chunk

class BaseVectorStore(ABC):
    @abstractmethod
    def add(self, chunks: list[Chunk]):
        pass

    @abstractmethod
    def search(self, embedding: list[float], k: int):
        pass