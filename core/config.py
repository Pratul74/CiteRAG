from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, model_validator
from pathlib import Path

class Settings(BaseSettings):
    GOOGLE_API_KEY:str

    MISTRAL_API_KEY:str

    HUGGING_FACE_API_KEY:str

    DATABASE_URL: str

    EMBEDDING_DIMENSION: int

    MAX_UPLOAD_BYTES: int = Field(default=25 * 1024 * 1024, ge=1)

    MAX_PDF_PAGES: int = Field(default=500, ge=1)

    MAX_EXTRACTED_TEXT_CHARS: int = Field(default=5_000_000, ge=1)

    MAX_CHUNKS_PER_DOCUMENT: int = Field(default=10_000, ge=1)

    UPLOAD_STORAGE_DIR: Path = Path("uploads")

    INGESTION_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)

    INGESTION_RETRY_DELAY_SECONDS: float = Field(default=0.5, ge=0, le=60)

    CITERAG_AUTH_TOKENS: str = "{}"

    CORS_ALLOWED_ORIGINS: str = "http://localhost:5173"

    MAX_REQUEST_BODY_BYTES: int = Field(default=27 * 1024 * 1024, ge=1024)

    ASK_RATE_LIMIT_PER_MINUTE: int = Field(default=20, ge=1)

    UPLOAD_RATE_LIMIT_PER_HOUR: int = Field(default=10, ge=1)

    LLM_CALL_TIMEOUT_SECONDS: float = Field(default=15, gt=0, le=120)

    ASK_TOTAL_TIMEOUT_SECONDS: float = Field(default=45, gt=0, le=300)

    LLM_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=5)

    LLM_RETRY_BASE_DELAY_SECONDS: float = Field(default=0.25, ge=0, le=10)

    RETRIEVAL_TOP_K: int = Field(default=5, ge=1, le=20)

    RETRIEVAL_SCORE_THRESHOLD: float = Field(default=0.0, ge=-1.0, le=1.0)

    CHUNK_SIZE: int = Field(default=1000, ge=100, le=20_000)

    CHUNK_OVERLAP: int | None = Field(default=None, ge=0, le=10_000)

    AUTH_SESSION_TTL_HOURS: int = Field(default=12, ge=1, le=720)

    AUTH_RATE_LIMIT_PER_MINUTE: int = Field(default=10, ge=1)
    
    DATA_RETENTION_DAYS: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_chunk_settings(self):
        if self.CHUNK_OVERLAP is not None and self.CHUNK_OVERLAP >= self.CHUNK_SIZE:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        return self

    model_config=SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )

settings = Settings()
