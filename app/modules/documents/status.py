import hashlib
from enum import Enum


class DocumentStatus(str, Enum):
    """Document processing pipeline states."""
    UPLOADING = "uploading"       # Receiving upload
    PARSING = "parsing"           # Parsing text with PDF/DOCX/OCR support
    CHUNKING = "chunking"         # Chunking text
    EMBEDDING = "embedding"       # Embedding and writing to Milvus
    READY = "ready"               # Processing completed
    FAILED = "failed"             # Processing failed
    SKIPPED = "skipped"           # Skipped as a duplicate

    # Backward-compatible aliases used by the legacy file upload flow.
    STORING = "uploading"
    SPLITTING = "chunking"
    INDEXING = "embedding"


def compute_file_hash(data: bytes) -> str:
    """Calculate the SHA-256 hash of file content."""
    return hashlib.sha256(data).hexdigest()
