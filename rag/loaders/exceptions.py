class LoaderError(Exception):
    """Raised when a source can't be read or produces no usable text."""

    def __init__(self, message: str, code: str = "document_processing_failed"):
        super().__init__(message)
        self.code = code
