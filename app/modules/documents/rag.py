from app.common.langfuse_client import observe
from app.modules.documents.retrieval import build_context_enhanced


@observe(name="rag.build_context")
async def build_context(query: str, file_id: str, full_text: str, top_k: int = 5) -> str:
    """Build RAG context with query rewriting, multi-path recall, RRF, and dynamic trimming."""
    return await build_context_enhanced(query, file_id, full_text, top_k)
