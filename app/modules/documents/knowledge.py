"""RAG knowledge-base document lifecycle and grounded chat service."""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from minio import Minio
from minio.error import S3Error
from sqlalchemy import asc, desc, or_

from app.common.exceptions import FileTooLargeError, InvalidMimeTypeError, UnsupportedFileTypeError
from app.common.langfuse_client import observe
from app.common.llm import build_llm
from app.common.logger import logger
from app.common.streaming import extract_text_content
from app.config.settings import get_settings
from app.infrastructure.milvus.vector_store import vector_store
from app.infrastructure.minio.client import ensure_bucket
from app.infrastructure.postgres.models.file import AiFileInfo, FileInfoRepo
from app.modules.documents.chunking import split_markdown_by_headings, split_text
from app.modules.documents.embedding import embed_query, embed_texts, embedding_available
from app.modules.documents.events import event_bus
from app.modules.documents.parsing import get_file_type, is_supported, parse_file, validate_mime_type
from app.modules.documents.status import DocumentStatus


UNKNOWN_KB_ANSWER = "当前知识库中未找到相关内容"
UPLOAD_STREAM_CHUNK_SIZE = 1024 * 1024

KB_CHAT_PROMPT = """你只能根据以下参考资料回答问题，如果资料中没有相关信息，请直接说明无法回答，不得推测或编造。

规则:
1. 不引入外部知识，不使用模型自身常识补全。
2. 每个结论都必须能被参考资料直接支持。
3. 如果参考资料只能回答问题的一部分，先回答资料能支持的部分，再明确说明资料中未找到其余部分。
4. 如果参考资料完全没有相关信息，只输出: 当前知识库中未找到相关内容
5. 回答后不要自行编造引用，引用由系统单独附加。

对话上下文:
{history}

用户问题:
{question}

参考资料:
{context}

回答:"""


@dataclass
class RagTaskRecord:
    task_id: str
    doc_id: str
    task_type: str
    status: str = "queued"
    progress: int = 0
    retry_count: int = 0
    max_retries: int = 3
    error: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "docId": self.doc_id,
            "type": self.task_type,
            "status": self.status,
            "progress": self.progress,
            "retryCount": self.retry_count,
            "maxRetries": self.max_retries,
            "error": self.error,
            "createdAt": self.created_at.isoformat(),
            "updatedAt": self.updated_at.isoformat(),
        }


class RagKnowledgeService:
    """Manage RAG documents and asynchronous vector synchronization."""

    def __init__(self, *, vector_store_instance=None, minio_client: Minio | None = None):
        self._vector_store = vector_store_instance or vector_store
        self._minio = minio_client
        self._queue: asyncio.Queue[RagTaskRecord] | None = None
        self._workers: list[asyncio.Task] = []
        self._tasks: dict[str, RagTaskRecord] = {}
        self._doc_locks: dict[str, asyncio.Lock] = {}
        self._running = False

    def configure(self, *, minio_client: Minio | None = None, vector_store_instance=None):
        self._minio = minio_client
        if vector_store_instance is not None:
            self._vector_store = vector_store_instance

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._queue = asyncio.Queue()
        worker_count = max(1, get_settings().rag_task_max_concurrency)
        self._workers = [
            asyncio.create_task(self._worker(f"rag-worker-{i + 1}"))
            for i in range(worker_count)
        ]
        logger.info("[RAG] 文档任务队列已启动: workers=%d", worker_count)

    async def shutdown(self) -> None:
        self._running = False
        for worker in self._workers:
            worker.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers = []
        self._queue = None

    async def create_document(
        self,
        file: UploadFile,
        *,
        user_id: str,
        title: str = "",
        tags: str = "",
        session_id: str = "",
    ) -> dict:
        doc_id = str(uuid.uuid4())
        metadata = await self._receive_upload(file, doc_id)
        storage_path = metadata["storage_path"]
        minio_path = self._put_minio_from_path(metadata["file_name"], storage_path, metadata["file_size"])
        now = datetime.now(timezone.utc)

        with FileInfoRepo() as repo:
            repo.save(AiFileInfo(
                file_id=doc_id,
                file_name=metadata["file_name"],
                title=title.strip() or metadata["file_name"],
                tags=tags.strip() or None,
                file_type=metadata["file_type"],
                file_size=metadata["file_size"],
                file_hash=metadata["file_hash"],
                minio_path=minio_path or None,
                storage_path=storage_path,
                extracted_text="",
                status=DocumentStatus.UPLOADING.value,
                enabled=False,
                embed=False,
                error_msg="",
                chunk_count=0,
                vector_count=0,
                vector_sync_status="pending",
                embedding_model_version=get_settings().embedding_model,
                version=1,
                session_id=session_id or None,
                user_id=user_id,
                created_at=now,
                updated_at=now,
            ))

        await event_bus.publish(doc_id, DocumentStatus.UPLOADING.value, message="文件已接收，等待后台处理", progress=5)
        await self.enqueue(doc_id, "index")
        return self.get_document(doc_id, user_id=user_id) or {"docId": doc_id}

    async def replace_document(
        self,
        doc_id: str,
        file: UploadFile,
        *,
        user_id: str,
    ) -> dict | None:
        with FileInfoRepo() as repo:
            existing = repo.find_one(
                AiFileInfo.file_id == doc_id,
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
            )
        if not existing:
            return None

        metadata = await self._receive_upload(file, doc_id)
        storage_path = metadata["storage_path"]
        minio_path = self._put_minio_from_path(metadata["file_name"], storage_path, metadata["file_size"])
        now = datetime.now(timezone.utc)

        with FileInfoRepo() as repo:
            row = repo.find_one(
                AiFileInfo.file_id == doc_id,
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
            )
            if not row:
                return None
            row.file_name = metadata["file_name"]
            row.title = row.title or metadata["file_name"]
            row.file_type = metadata["file_type"]
            row.file_size = metadata["file_size"]
            row.file_hash = metadata["file_hash"]
            row.storage_path = storage_path
            row.minio_path = minio_path or row.minio_path
            row.extracted_text = ""
            row.status = DocumentStatus.UPLOADING.value
            row.embed = False
            row.error_msg = ""
            row.chunk_count = 0
            row.vector_count = 0
            row.vector_sync_status = "pending"
            row.embedding_model_version = get_settings().embedding_model
            row.version = (row.version or 0) + 1
            row.updated_at = now
            repo.save(row)

        await event_bus.publish(doc_id, DocumentStatus.UPLOADING.value, message="替换文件已接收，等待重建向量", progress=5)
        await self.enqueue(doc_id, "rebuild")
        return self.get_document(doc_id, user_id=user_id)

    def update_metadata(
        self,
        doc_id: str,
        *,
        user_id: str,
        title: str | None = None,
        tags: str | None = None,
        version: int | None = None,
    ) -> dict | None:
        with FileInfoRepo() as repo:
            row = repo.find_one(
                AiFileInfo.file_id == doc_id,
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
            )
            if not row:
                return None
            if version is not None and row.version != version:
                raise ValueError("文档已被其他操作更新，请刷新后重试")
            if title is not None:
                row.title = title.strip() or row.file_name
            if tags is not None:
                row.tags = tags.strip() or None
            row.version = (row.version or 0) + 1
            row.updated_at = datetime.now(timezone.utc)
            repo.save(row)
            return self._format_document(row)

    def list_documents(
        self,
        *,
        user_id: str,
        page: int = 1,
        size: int = 20,
        keyword: str = "",
        status: str = "",
        enabled: bool | None = None,
        sort_by: str = "createdAt",
        sort_order: str = "desc",
        include_vector_count: bool = False,
    ) -> tuple[list[dict], int]:
        clauses = [AiFileInfo.user_id == user_id, AiFileInfo.deleted_at.is_(None)]
        if keyword:
            like = f"%{keyword.strip()}%"
            clauses.append(or_(AiFileInfo.file_name.ilike(like), AiFileInfo.title.ilike(like), AiFileInfo.tags.ilike(like)))
        if status:
            clauses.append(AiFileInfo.status == status)
        if enabled is not None:
            clauses.append(AiFileInfo.enabled == enabled)

        order_map = {
            "fileName": AiFileInfo.file_name,
            "fileSize": AiFileInfo.file_size,
            "status": AiFileInfo.status,
            "enabled": AiFileInfo.enabled,
            "chunkCount": AiFileInfo.chunk_count,
            "createdAt": AiFileInfo.created_at,
            "updatedAt": AiFileInfo.updated_at,
        }
        order_col = order_map.get(sort_by, AiFileInfo.created_at)
        order_by = asc(order_col) if sort_order == "asc" else desc(order_col)

        with FileInfoRepo() as repo:
            rows, total = repo.paginate(page, size, *clauses, order_by=order_by)

        records = [self._format_document(row) for row in rows]
        if include_vector_count and self._vector_store.ready:
            for record in records:
                record["milvusVectorCount"] = self._vector_store.count_by_file(record["docId"])
        return records, total

    def get_document(self, doc_id: str, *, user_id: str) -> dict | None:
        with FileInfoRepo() as repo:
            row = repo.find_one(
                AiFileInfo.file_id == doc_id,
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
            )
        return self._format_document(row) if row else None

    def get_content(self, doc_id: str, *, user_id: str) -> dict | None:
        with FileInfoRepo() as repo:
            row = repo.find_one(
                AiFileInfo.file_id == doc_id,
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
            )
        if not row:
            return None
        return {
            **self._format_document(row),
            "extractedText": row.extracted_text or "",
        }

    async def set_enabled(self, doc_ids: list[str], *, user_id: str, enabled: bool) -> list[dict]:
        updated = []
        with FileInfoRepo() as repo:
            for doc_id in doc_ids:
                row = repo.find_one(
                    AiFileInfo.file_id == doc_id,
                    AiFileInfo.user_id == user_id,
                    AiFileInfo.deleted_at.is_(None),
                )
                if not row or row.status != DocumentStatus.READY.value:
                    continue
                row.enabled = enabled
                row.version = (row.version or 0) + 1
                row.updated_at = datetime.now(timezone.utc)
                repo.save(row)
                updated.append(self._format_document(row))
                await event_bus.publish(
                    doc_id,
                    row.status,
                    message="文档已启用" if enabled else "文档已禁用",
                    progress=100,
                )
        return updated

    async def delete_documents(self, doc_ids: list[str], *, user_id: str) -> int:
        count = 0
        with FileInfoRepo() as repo:
            for doc_id in doc_ids:
                row = repo.find_one(
                    AiFileInfo.file_id == doc_id,
                    AiFileInfo.user_id == user_id,
                    AiFileInfo.deleted_at.is_(None),
                )
                if not row:
                    continue
                row.enabled = False
                row.deleted_at = datetime.now(timezone.utc)
                row.updated_at = row.deleted_at
                row.vector_sync_status = "deleting"
                row.version = (row.version or 0) + 1
                repo.save(row)
                count += 1
                deleted = await asyncio.to_thread(self._vector_store.delete_by_file, doc_id)
                if not deleted:
                    await self.enqueue(doc_id, "delete")
        return count

    async def retry_document(self, doc_id: str, *, user_id: str) -> dict | None:
        with FileInfoRepo() as repo:
            row = repo.find_one(
                AiFileInfo.file_id == doc_id,
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
            )
            if not row or row.status != DocumentStatus.FAILED.value:
                return None
            row.status = DocumentStatus.UPLOADING.value
            row.error_msg = ""
            row.embed = False
            row.enabled = False
            row.vector_sync_status = "pending"
            row.updated_at = datetime.now(timezone.utc)
            repo.save(row)
        await self.enqueue(doc_id, "retry")
        return self.get_document(doc_id, user_id=user_id)

    async def enqueue(self, doc_id: str, task_type: str) -> str:
        if self._queue is None:
            await self.start()
        task = RagTaskRecord(
            task_id=f"rag_{uuid.uuid4().hex[:12]}",
            doc_id=doc_id,
            task_type=task_type,
            max_retries=get_settings().rag_task_max_retries,
        )
        self._tasks[task.task_id] = task
        await self._queue.put(task)
        return task.task_id

    def list_tasks(self, *, user_id: str = "") -> list[dict]:
        tasks = sorted(self._tasks.values(), key=lambda item: item.created_at, reverse=True)
        if not user_id:
            return [task.to_dict() for task in tasks]
        doc_ids = {task.doc_id for task in tasks}
        if not doc_ids:
            return []
        with FileInfoRepo() as repo:
            owned = {
                row.file_id for row in repo.find_by(
                    AiFileInfo.file_id.in_(doc_ids),
                    AiFileInfo.user_id == user_id,
                )
            }
        return [task.to_dict() for task in tasks if task.doc_id in owned]

    async def reconcile(self, *, user_id: str) -> dict:
        rebuilt = 0
        with FileInfoRepo() as repo:
            rows = repo.find_by(
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
                order_by=AiFileInfo.created_at.desc(),
            )
            for row in rows:
                model_mismatch = row.embedding_model_version and row.embedding_model_version != get_settings().embedding_model
                missing_vectors = row.status == DocumentStatus.READY.value and (row.vector_count or 0) == 0
                if model_mismatch or missing_vectors:
                    row.status = DocumentStatus.UPLOADING.value
                    row.embed = False
                    row.enabled = False
                    row.vector_sync_status = "pending"
                    row.updated_at = datetime.now(timezone.utc)
                    repo.save(row)
                    await self.enqueue(row.file_id, "reconcile")
                    rebuilt += 1
        return {"scheduledRebuilds": rebuilt}

    @observe(name="rag.kb_chat")
    async def chat(
        self,
        *,
        user_id: str,
        question: str,
        history: list[dict] | None = None,
        top_k: int | None = None,
        threshold: float | None = None,
    ) -> dict:
        clean_question = question.strip()
        if not clean_question:
            return {"answer": UNKNOWN_KB_ANSWER, "unknown": True, "sources": []}

        top_k = top_k or get_settings().rag_top_k
        threshold = threshold if threshold is not None else get_settings().rag_similarity_threshold
        docs = self._ready_enabled_docs(user_id)
        if not docs:
            return {"answer": UNKNOWN_KB_ANSWER, "unknown": True, "sources": []}

        chunks = await self._retrieve_kb_chunks(clean_question, docs, top_k=max(top_k, 1))
        chunks = [chunk for chunk in chunks if chunk.get("score", 0) >= threshold]
        if not chunks:
            return {"answer": UNKNOWN_KB_ANSWER, "unknown": True, "sources": []}

        context = self._format_context(chunks)
        history_text = self._format_history(history or [])
        try:
            llm = build_llm(streaming=False)
            response = await llm.ainvoke(KB_CHAT_PROMPT.format(
                question=clean_question,
                history=history_text,
                context=context,
            ))
            answer = response.content if hasattr(response, "content") else response
            if not isinstance(answer, str):
                answer = extract_text_content(answer)
            answer = answer.strip() or UNKNOWN_KB_ANSWER
        except Exception as exc:
            logger.error("[RAG] 资料查询生成失败: %s", exc)
            answer = UNKNOWN_KB_ANSWER

        unknown = self._is_unknown(answer)
        if unknown:
            answer = UNKNOWN_KB_ANSWER
        return {
            "answer": answer,
            "unknown": unknown,
            "sources": self._format_sources(chunks),
        }

    async def stream_chat(
        self,
        *,
        user_id: str,
        question: str,
        history: list[dict] | None = None,
        top_k: int | None = None,
        threshold: float | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        clean_question = question.strip()
        if not clean_question:
            yield {"type": "text", "content": UNKNOWN_KB_ANSWER}
            yield {"type": "complete", "answer": UNKNOWN_KB_ANSWER, "unknown": True, "sources": []}
            return

        top_k = top_k or get_settings().rag_top_k
        threshold = threshold if threshold is not None else get_settings().rag_similarity_threshold
        docs = self._ready_enabled_docs(user_id)
        if not docs:
            yield {"type": "text", "content": UNKNOWN_KB_ANSWER}
            yield {"type": "complete", "answer": UNKNOWN_KB_ANSWER, "unknown": True, "sources": []}
            return

        chunks = await self._retrieve_kb_chunks(clean_question, docs, top_k=max(top_k, 1))
        chunks = [chunk for chunk in chunks if chunk.get("score", 0) >= threshold]
        if not chunks:
            yield {"type": "text", "content": UNKNOWN_KB_ANSWER}
            yield {"type": "complete", "answer": UNKNOWN_KB_ANSWER, "unknown": True, "sources": []}
            return

        context = self._format_context(chunks)
        history_text = self._format_history(history or [])
        answer_parts: list[str] = []
        try:
            llm = build_llm(streaming=True)
            prompt = KB_CHAT_PROMPT.format(
                question=clean_question,
                history=history_text,
                context=context,
            )
            async for chunk in llm.astream(prompt):
                additional = getattr(chunk, "additional_kwargs", {})
                reasoning = additional.get("reasoning_content", "") if additional else ""
                if reasoning:
                    yield {"type": "thinking", "content": reasoning}
                content = extract_text_content(getattr(chunk, "content", ""))
                if content:
                    answer_parts.append(content)
                    yield {"type": "text", "content": content}
        except Exception as exc:
            logger.error("[RAG] 资料查询流式生成失败: %s", exc)
            answer_parts = [UNKNOWN_KB_ANSWER]
            yield {"type": "error", "content": str(exc)}
            yield {"type": "text", "content": UNKNOWN_KB_ANSWER}

        answer = "".join(answer_parts).strip() or UNKNOWN_KB_ANSWER
        unknown = self._is_unknown(answer)
        if unknown:
            answer = UNKNOWN_KB_ANSWER
        yield {
            "type": "complete",
            "answer": answer,
            "unknown": unknown,
            "sources": self._format_sources(chunks),
        }

    async def _worker(self, name: str) -> None:
        assert self._queue is not None
        while self._running:
            task = await self._queue.get()
            task.status = "running"
            task.updated_at = datetime.now(timezone.utc)
            try:
                await asyncio.wait_for(
                    self._process_task(task),
                    timeout=get_settings().rag_task_timeout_seconds,
                )
                task.status = "completed"
                task.progress = 100
                task.error = ""
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                task.retry_count += 1
                task.error = str(exc)
                logger.error("[RAG] %s 处理失败: task=%s doc=%s error=%s", name, task.task_id, task.doc_id, exc)
                if task.retry_count < task.max_retries and task.task_type != "delete":
                    task.status = "queued"
                    task.updated_at = datetime.now(timezone.utc)
                    await self._queue.put(task)
                else:
                    task.status = "failed"
                    await asyncio.to_thread(self._mark_failed, task.doc_id, str(exc))
            finally:
                task.updated_at = datetime.now(timezone.utc)
                self._queue.task_done()

    async def _process_task(self, task: RagTaskRecord) -> None:
        lock = self._doc_locks.setdefault(task.doc_id, asyncio.Lock())
        async with lock:
            if task.task_type == "delete":
                deleted = await asyncio.to_thread(self._vector_store.delete_by_file, task.doc_id)
                if not deleted:
                    raise RuntimeError("Milvus 删除未完成，等待补偿重试")
                self._update_vector_sync(task.doc_id, "deleted", vector_count=0)
                return
            await self._index_document(task.doc_id, task)

    async def _index_document(self, doc_id: str, task: RagTaskRecord) -> None:
        row = await asyncio.to_thread(self._load_doc_for_processing, doc_id)
        if not row:
            return
        if row.deleted_at:
            return

        await self._set_processing_state(doc_id, DocumentStatus.PARSING, "正在解析文件内容", 20, task)
        text = await asyncio.to_thread(self._parse_source, row.storage_path or "", row.file_name, row.file_type or "")
        if not text:
            raise RuntimeError("文件未解析出可用文本")

        await self._set_processing_state(doc_id, DocumentStatus.CHUNKING, "正在进行文本分块", 45, task)
        chunks = self._split_document_chunks(text, row.file_type or "")
        if not chunks:
            raise RuntimeError("文件未生成可用分块")

        await self._set_processing_state(doc_id, DocumentStatus.EMBEDDING, "正在重建向量索引", 70, task)
        deleted = await asyncio.to_thread(self._vector_store.delete_by_file, doc_id)
        if self._vector_store.ready and not deleted:
            self._update_vector_sync(doc_id, "error")
            raise RuntimeError("Milvus 旧向量删除失败")
        if not embedding_available() or not self._vector_store.ready:
            self._update_vector_sync(doc_id, "error")
            raise RuntimeError("Embedding 或 Milvus 服务不可用")
        vector_count = await asyncio.to_thread(
            self._embed_and_insert_chunks,
            doc_id,
            chunks,
            row.file_name,
            row.created_at.isoformat() if row.created_at else "",
        )
        if vector_count <= 0:
            self._update_vector_sync(doc_id, "error")
            raise RuntimeError("Milvus 向量写入失败")

        now = datetime.now(timezone.utc)
        with FileInfoRepo() as repo:
            current = repo.find_by_file_id(doc_id)
            if not current or current.deleted_at:
                return
            current.extracted_text = text
            current.status = DocumentStatus.READY.value
            current.embed = True
            current.error_msg = ""
            current.chunk_count = len(chunks)
            current.vector_count = vector_count
            current.vector_sync_status = "ok"
            current.embedding_model_version = get_settings().embedding_model
            current.updated_at = now
            repo.save(current)
        await event_bus.publish(doc_id, DocumentStatus.READY.value, message="处理完成，默认未启用", progress=100)

    async def _set_processing_state(
        self,
        doc_id: str,
        status: DocumentStatus,
        message: str,
        progress: int,
        task: RagTaskRecord,
    ) -> None:
        task.progress = progress
        task.updated_at = datetime.now(timezone.utc)
        now = datetime.now(timezone.utc)
        with FileInfoRepo() as repo:
            row = repo.find_by_file_id(doc_id)
            if row and not row.deleted_at:
                row.status = status.value
                row.error_msg = ""
                row.updated_at = now
                repo.save(row)
        await event_bus.publish(doc_id, status.value, message=message, progress=progress)

    def _load_doc_for_processing(self, doc_id: str) -> AiFileInfo | None:
        with FileInfoRepo() as repo:
            return repo.find_by_file_id(doc_id)

    def _embed_and_insert_chunks(self, doc_id: str, chunks: list[str], file_name: str, uploaded_at: str) -> int:
        vector_count = 0
        batch_size = max(1, get_settings().rag_embed_batch_size)
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start:start + batch_size]
            vectors = embed_texts(batch)
            if not vectors:
                raise RuntimeError("Embedding 生成失败")
            inserted = self._vector_store.insert_chunks(
                doc_id,
                batch,
                vectors,
                file_name=file_name,
                uploaded_at=uploaded_at,
                enabled=False,
                embedding_model_version=get_settings().embedding_model,
                start_chunk_idx=start,
            )
            if inserted <= 0:
                raise RuntimeError("Milvus 向量写入失败")
            vector_count += inserted
        return vector_count

    def _split_document_chunks(self, text: str, file_type: str) -> list[str]:
        settings = get_settings()
        if file_type in {"pdf", "md", "markdown"}:
            return split_markdown_by_headings(
                text,
                chunk_size=settings.rag_chunk_size,
                overlap=settings.rag_chunk_overlap,
            )
        return split_text(
            text,
            chunk_size=settings.rag_chunk_size,
            overlap=settings.rag_chunk_overlap,
        )

    def _mark_failed(self, doc_id: str, message: str) -> None:
        now = datetime.now(timezone.utc)
        with FileInfoRepo() as repo:
            row = repo.find_by_file_id(doc_id)
            if not row or row.deleted_at:
                return
            row.status = DocumentStatus.FAILED.value
            row.embed = False
            row.enabled = False
            row.error_msg = message
            row.vector_sync_status = "error"
            row.updated_at = now
            repo.save(row)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(event_bus.publish(doc_id, DocumentStatus.FAILED.value, message=message, progress=100))
        except RuntimeError:
            pass

    def _update_vector_sync(self, doc_id: str, status: str, *, vector_count: int | None = None) -> None:
        with FileInfoRepo() as repo:
            row = repo.find_by_file_id(doc_id)
            if not row:
                return
            row.vector_sync_status = status
            if vector_count is not None:
                row.vector_count = vector_count
            row.updated_at = datetime.now(timezone.utc)
            repo.save(row)

    async def _retrieve_kb_chunks(self, question: str, docs: dict[str, dict], *, top_k: int) -> list[dict]:
        if embedding_available() and self._vector_store.ready:
            query_vector = await asyncio.to_thread(embed_query, question)
            if query_vector:
                results = await asyncio.to_thread(
                    self._vector_store.search,
                    query_vector,
                    max(top_k * 4, 20),
                    file_ids=list(docs.keys()),
                )
                normalized = []
                for result in results:
                    doc_id = result.get("doc_id") or result.get("file_id")
                    doc = docs.get(doc_id)
                    if not doc:
                        continue
                    normalized.append({
                        **result,
                        "doc_id": doc_id,
                        "file_name": result.get("file_name") or doc["fileName"],
                    })
                if normalized:
                    return normalized[:top_k]
        return self._lexical_search(question, docs, top_k=top_k)

    def _ready_enabled_docs(self, user_id: str) -> dict[str, dict]:
        with FileInfoRepo() as repo:
            rows = repo.find_by(
                AiFileInfo.user_id == user_id,
                AiFileInfo.deleted_at.is_(None),
                AiFileInfo.status == DocumentStatus.READY.value,
                AiFileInfo.enabled.is_(True),
            )
        return {
            row.file_id: {
                "docId": row.file_id,
                "fileName": row.file_name,
                "text": row.extracted_text or "",
            }
            for row in rows
        }

    def _lexical_search(self, question: str, docs: dict[str, dict], *, top_k: int) -> list[dict]:
        import re

        terms = set(re.findall(r"[a-zA-Z0-9_]{2,}", question.lower()) + re.findall(r"[\u4e00-\u9fff]", question))
        scored = []
        for doc_id, doc in docs.items():
            chunks = split_text(doc["text"], chunk_size=get_settings().rag_chunk_size, overlap=get_settings().rag_chunk_overlap)
            for idx, chunk in enumerate(chunks):
                chunk_terms = set(re.findall(r"[a-zA-Z0-9_]{2,}", chunk.lower()) + re.findall(r"[\u4e00-\u9fff]", chunk))
                overlap = terms & chunk_terms
                if not overlap:
                    continue
                score = len(overlap) / max(len(terms), 1)
                scored.append({
                    "doc_id": doc_id,
                    "file_id": doc_id,
                    "file_name": doc["fileName"],
                    "chunk_idx": idx,
                    "text": chunk,
                    "score": score,
                    "retrieval": "lexical",
                })
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[:top_k]

    def _validate_upload_metadata(self, file_name: str, content_type: str | None) -> dict:
        file_type = get_file_type(file_name)
        if not is_supported(file_name):
            raise UnsupportedFileTypeError(file_type)
        mime_valid, expected_mime = validate_mime_type(file_name, content_type)
        if not mime_valid:
            raise InvalidMimeTypeError(expected_mime, content_type or "")
        return {
            "file_name": file_name,
            "file_type": file_type,
        }

    async def _receive_upload(self, file: UploadFile, doc_id: str) -> dict:
        file_name = file.filename or "unknown"
        metadata = self._validate_upload_metadata(file_name, file.content_type)
        storage_path = self._source_path(doc_id, file_name)
        file_hash = hashlib.sha256()
        file_size = 0
        max_size_mb = get_settings().max_upload_size_mb
        max_size_bytes = max_size_mb * 1024 * 1024 if max_size_mb and max_size_mb > 0 else 0

        tmp_path = storage_path.with_suffix(storage_path.suffix + ".part")
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tmp_path.open("wb") as target:
                while True:
                    chunk = await file.read(UPLOAD_STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    file_size += len(chunk)
                    if max_size_bytes and file_size > max_size_bytes:
                        raise FileTooLargeError(max_size_mb)
                    file_hash.update(chunk)
                    target.write(chunk)
            tmp_path.replace(storage_path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        return {
            **metadata,
            "file_size": file_size,
            "file_hash": file_hash.hexdigest(),
            "storage_path": str(storage_path),
        }

    def _source_path(self, doc_id: str, filename: str) -> Path:
        root = get_settings().upload_path / "rag"
        ext = Path(filename).suffix
        return root / f"{doc_id}{ext}"

    def _put_minio_from_path(self, filename: str, storage_path: str, file_size: int) -> str:
        if not self._minio:
            return ""
        try:
            ensure_bucket(self._minio)
            date_prefix = datetime.now().strftime("%Y-%m-%d")
            obj_name = f"rag_documents/{date_prefix}/{uuid.uuid4().hex}_{filename}"
            with open(storage_path, "rb") as source:
                self._minio.put_object(
                    get_settings().minio_bucket,
                    obj_name,
                    data=source,
                    length=file_size,
                )
            return obj_name
        except S3Error as exc:
            logger.warning("[RAG] MinIO 上传失败，保留本地副本: %s", exc)
            return ""

    def _parse_source(self, storage_path: str, file_name: str, file_type: str) -> str | None:
        if not storage_path or not os.path.exists(storage_path):
            return None
        if file_type == "pdf":
            try:
                from app.readers.mineru_reader import mineru_reader
                text = asyncio.run(mineru_reader.parse(storage_path))
                if text:
                    return text
            except Exception as exc:
                logger.info("[RAG] MinerU 解析失败，回退默认解析器: %s", exc)
        return parse_file(storage_path, file_name)

    def _format_document(self, row: AiFileInfo) -> dict:
        return {
            "docId": row.file_id,
            "fileId": row.file_id,
            "fileName": row.file_name,
            "title": row.title or row.file_name,
            "tags": row.tags or "",
            "fileType": row.file_type or "",
            "fileSize": row.file_size or 0,
            "chunkCount": row.chunk_count or 0,
            "vectorCount": row.vector_count or 0,
            "processingStatus": row.status,
            "status": row.status,
            "enabled": bool(row.enabled),
            "vectorSyncStatus": row.vector_sync_status or "pending",
            "embeddingModelVersion": row.embedding_model_version or "",
            "errorMsg": row.error_msg or "",
            "version": row.version or 1,
            "createdAt": row.created_at.isoformat() if row.created_at else "",
            "updatedAt": row.updated_at.isoformat() if row.updated_at else "",
        }

    def _format_context(self, chunks: list[dict]) -> str:
        lines = []
        for index, chunk in enumerate(chunks, 1):
            lines.append(
                f"[{index}] 文档: {chunk.get('file_name', '')}; "
                f"Chunk: {chunk.get('chunk_idx', 0)}\n{chunk.get('text', '').strip()}"
            )
        return "\n\n".join(lines)

    def _format_sources(self, chunks: list[dict]) -> list[dict]:
        return [
            {
                "docId": chunk.get("doc_id") or chunk.get("file_id"),
                "fileName": chunk.get("file_name", ""),
                "chunkId": chunk.get("chunk_idx", 0),
                "score": chunk.get("score", 0),
                "text": chunk.get("text", ""),
                "url": f"#/rag/documents/{chunk.get('doc_id') or chunk.get('file_id')}?chunk={chunk.get('chunk_idx', 0)}",
            }
            for chunk in chunks
        ]

    def _format_history(self, history: list[dict]) -> str:
        lines = []
        for item in history[-6:]:
            role = "用户" if item.get("role") == "user" else "助手"
            content = str(item.get("content", "")).strip()
            if content:
                lines.append(f"{role}: {content[:800]}")
        return "\n".join(lines) or "无"

    def _is_unknown(self, answer: str) -> bool:
        compact = "".join(answer.split())
        return compact in {
            UNKNOWN_KB_ANSWER,
            "无法回答",
            "无法根据参考资料回答",
            "不知道",
            "资料中没有相关信息",
        }


rag_knowledge_service = RagKnowledgeService()
