import hashlib
from enum import Enum


class DocumentStatus(str, Enum):
    """Document processing pipeline states."""
    UPLOADING = "uploading"       # Receiving upload
    STORING = "storing"           # Storing in MinIO or locally
    PARSING = "parsing"           # Parsing text with PDF/DOCX/OCR support
    SPLITTING = "splitting"       # Chunking text
    INDEXING = "indexing"         # Writing to Milvus
    READY = "ready"               # Processing completed
    FAILED = "failed"             # Processing failed
    SKIPPED = "skipped"           # Skipped as a duplicate


def compute_file_hash(data: bytes) -> str:
    """Calculate the SHA-256 hash of file content."""
    return hashlib.sha256(data).hexdigest()
