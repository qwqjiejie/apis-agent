"""Lightweight schema compatibility helpers for document metadata."""

from __future__ import annotations

from sqlalchemy import inspect, text

from app.common.logger import logger
from app.infrastructure.postgres.database import get_engine


_COLUMN_DDL = {
    "title": "VARCHAR(500)",
    "tags": "VARCHAR(1000)",
    "storage_path": "VARCHAR(1000)",
    "enabled": "BOOLEAN NOT NULL DEFAULT FALSE",
    "vector_count": "INTEGER NOT NULL DEFAULT 0",
    "vector_sync_status": "VARCHAR(32) NOT NULL DEFAULT 'pending'",
    "embedding_model_version": "VARCHAR(100)",
    "version": "INTEGER NOT NULL DEFAULT 1",
    "deleted_at": "TIMESTAMPTZ",
}

_INDEX_DDL = {
    "idx_file_enabled_status": (
        "CREATE INDEX IF NOT EXISTS idx_file_enabled_status "
        "ON agentx_file(enabled, status)"
    ),
}


def ensure_document_schema() -> None:
    """Add RAG knowledge-base columns when an older database is reused."""
    engine = get_engine()
    inspector = inspect(engine)
    try:
        existing = {column["name"] for column in inspector.get_columns("agentx_file")}
    except Exception as exc:
        logger.warning("[RAG] 跳过文档表兼容迁移: %s", exc)
        return

    with engine.begin() as conn:
        for column, ddl in _COLUMN_DDL.items():
            if column in existing:
                continue
            conn.execute(text(f"ALTER TABLE agentx_file ADD COLUMN IF NOT EXISTS {column} {ddl}"))
            logger.info("[RAG] 已补齐 agentx_file.%s", column)
        for ddl in _INDEX_DDL.values():
            conn.execute(text(ddl))
