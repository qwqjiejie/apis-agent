import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timezone

from fastapi import UploadFile
from minio import Minio
from minio.error import S3Error

from app.modules.documents.embedding import embed_texts, embedding_available
from app.config.settings import get_settings
from app.common.exceptions import FileTooLargeError, UnsupportedFileTypeError, InvalidMimeTypeError
from app.common.logger import logger
from app.modules.documents.events import event_bus
from app.modules.documents.status import DocumentStatus
from app.infrastructure.milvus.vector_store import vector_store
from app.infrastructure.minio.client import create_minio_client, ensure_bucket
from app.infrastructure.postgres.models.file import AiFileInfo, FileInfoRepo
from app.modules.documents.chunking import split_markdown_by_headings, split_text
from app.modules.documents.parsing import (
    get_file_type,
    is_supported,
    parse_file,
    validate_mime_type,
)

UPLOAD_STREAM_CHUNK_SIZE = 1024 * 1024


class FileService:

    def __init__(
        self,
        *,
        vector_store_instance=None,
        minio_client: Minio | None = None,
        db_available: bool = True,
    ):
        self._db_ok = db_available
        self._minio = minio_client
        self._minio_initialized = minio_client is not None
        self._vector_store = vector_store_instance or vector_store
        self._upload_dir = get_settings().upload_path

    def configure(self, *, minio_client: Minio | None, db_available: bool = True):
        """Receive initialized infrastructure from the application lifespan."""
        self._db_ok = db_available
        self._minio = minio_client
        self._minio_initialized = True

    def _get_minio(self) -> Minio | None:
        if not self._minio_initialized:
            self._minio = self._build_minio()
            self._minio_initialized = True
        return self._minio

    def _build_minio(self) -> Minio | None:
        if not get_settings().minio_host:
            return None
        try:
            return create_minio_client()
        except Exception:
            return None

    def _ensure_bucket(self):
        minio = self._get_minio()
        if not minio:
            return
        try:
            ensure_bucket(minio)
        except S3Error:
            pass

    # ---- upload ----

    async def upload(
        self,
        file: UploadFile,
        session_id: str = "",
        *,
        user_id: str,
    ) -> dict:
        original_name = file.filename or "unknown"
        file_type = get_file_type(original_name)
        if not is_supported(original_name):
            raise UnsupportedFileTypeError(file_type)

        mime_valid, expected_mime = validate_mime_type(original_name, file.content_type)
        if not mime_valid:
            raise InvalidMimeTypeError(expected_mime, file.content_type or "")

        file_id = str(uuid.uuid4())
        local_path, file_size, file_hash = await self._receive_upload(file, file_id, original_name)

        # SHA-256 deduplication check
        dup_result = await asyncio.to_thread(
            self._check_duplicate,
            file_hash,
            original_name,
            user_id,
        )
        if dup_result:
            self._remove_local(local_path)
            logger.info(f"[Document] 去重跳过: {original_name} (hash={file_hash[:16]})")
            return dup_result

        await event_bus.publish(file_id, DocumentStatus.UPLOADING.value, message="正在存储文件...", progress=10)

        # Storage
        minio_path = ""
        await event_bus.publish(file_id, DocumentStatus.STORING.value, message="存储中...", progress=20)

        try:
            minio = self._get_minio()
            if minio:
                try:
                    self._ensure_bucket()
                    date_prefix = datetime.now().strftime("%Y-%m-%d")
                    obj_name = f"upload_file/{date_prefix}/{original_name}"
                    with open(local_path, "rb") as source:
                        minio.put_object(
                            get_settings().minio_bucket,
                            obj_name,
                            data=source,
                            length=file_size,
                        )
                    minio_path = obj_name
                except S3Error as e:
                    logger.error(f"MinIO 上传失败: {e}")

            # Text parsing: prefer MinerU for PDFs, otherwise use the default parser.
            await event_bus.publish(file_id, DocumentStatus.PARSING.value, message="正在解析文件内容...", progress=40)
            extracted_text = None
            if local_path:
                if file_type == "pdf":
                    from app.readers.mineru_reader import mineru_reader
                    logger.info(f"[FileService] 尝试 MinerU 解析: {original_name}")
                    extracted_text = await mineru_reader.parse(local_path)
                if not extracted_text:
                    extracted_text = parse_file(local_path, original_name)

            # Text chunking and vectorization
            embed_flag = 0
            if extracted_text and embedding_available() and self._vector_store.ready:
                await event_bus.publish(file_id, DocumentStatus.SPLITTING.value, message="正在文本分块...", progress=60)
                await event_bus.publish(file_id, DocumentStatus.INDEXING.value, message="正在写入向量索引...", progress=75)
                embed_flag = await self._vectorize_async(file_id, extracted_text, file_type=file_type)
        finally:
            self._remove_local(local_path)

        final_status = DocumentStatus.READY if extracted_text else DocumentStatus.FAILED

        if self._db_ok:
            try:
                await asyncio.to_thread(
                    self._save_record,
                    file_id=file_id,
                    file_name=original_name,
                    file_type=file_type,
                    file_size=file_size,
                    file_hash=file_hash,
                    minio_path=minio_path,
                    extracted_text=extracted_text,
                    status=final_status,
                    embed_flag=embed_flag,
                    session_id=session_id,
                    user_id=user_id,
                )
            except Exception as e:
                logger.error(f"保存文件记录失败: {e}")

        await event_bus.publish(file_id, final_status.value, message="处理完成", progress=100)

        return {
            "fileId": file_id,
            "fileName": original_name,
            "fileType": file_type,
            "fileSize": file_size,
            "fileHash": file_hash,
            "status": final_status.value,
            "extractedText": extracted_text or "",
        }

    def _save_record(
        self,
        *,
        file_id: str,
        file_name: str,
        file_type: str,
        file_size: int,
        file_hash: str,
        minio_path: str,
        extracted_text: str | None,
        status: DocumentStatus,
        embed_flag: int,
        session_id: str,
        user_id: str,
    ) -> None:
        now = datetime.now(timezone.utc)
        with FileInfoRepo() as repo:
            repo.save(AiFileInfo(
                file_id=file_id,
                file_name=file_name,
                file_type=file_type,
                file_size=file_size,
                file_hash=file_hash,
                minio_path=minio_path or None,
                extracted_text=extracted_text,
                status=status.value,
                embed=bool(embed_flag),
                session_id=session_id or None,
                user_id=user_id,
                created_at=now,
                updated_at=now,
            ))

    def _check_duplicate(
        self,
        file_hash: str,
        filename: str,
        user_id: str,
    ) -> dict | None:
        """Check for a duplicate; a non-None result means it exists and upload is skipped."""
        if not self._db_ok:
            return None
        try:
            with FileInfoRepo() as repo:
                rows, _ = repo.paginate(1, 1000, AiFileInfo.user_id == user_id)
            for r in rows:
                if r.file_name == filename:
                    return {  # Treat a same-name file as a replacement and return the existing record.
                        "fileId": r.file_id,
                        "fileName": r.file_name,
                        "fileType": r.file_type,
                        "fileSize": r.file_size,
                        "fileHash": file_hash,
                        "status": DocumentStatus.SKIPPED.value,
                        "message": "同名文件已存在，请先删除再上传",
                    }
                    logger.info(f"[Document] 同名文件 '{filename}'，需删除后重新上传")
        except Exception:
            pass
        return None

    def _vectorize(self, file_id: str, text: str, *, file_type: str = "") -> int:
        chunks = split_markdown_by_headings(text) if file_type in {"pdf", "md", "markdown"} else split_text(text)
        if not chunks:
            return 0
        vector_count = 0
        batch_size = max(1, get_settings().rag_embed_batch_size)
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start:start + batch_size]
            vectors = embed_texts(batch)
            if not vectors:
                return 0
            inserted = self._vector_store.insert_chunks(file_id, batch, vectors, start_chunk_idx=start)
            if inserted <= 0:
                return 0
            vector_count += inserted
        return vector_count

    async def _vectorize_async(self, file_id: str, text: str, *, file_type: str = "") -> int:
        """Vectorize asynchronously in a thread pool to avoid blocking the event loop."""
        return await asyncio.to_thread(self._vectorize, file_id, text, file_type=file_type)

    def _remove_local(self, path: str):
        try:
            os.remove(path)
        except OSError:
            pass

    async def _receive_upload(self, file: UploadFile, file_id: str, filename: str) -> tuple[str, int, str]:
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        ext = os.path.splitext(filename)[1]
        save_path = self._upload_dir / f"{file_id}{ext}"
        tmp_path = save_path.with_suffix(save_path.suffix + ".part")
        file_hash = hashlib.sha256()
        file_size = 0
        max_upload_size_mb = get_settings().max_upload_size_mb
        max_size_bytes = max_upload_size_mb * 1024 * 1024 if max_upload_size_mb > 0 else 0
        try:
            with tmp_path.open("wb") as target:
                while True:
                    chunk = await file.read(UPLOAD_STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    file_size += len(chunk)
                    if max_size_bytes and file_size > max_size_bytes:
                        raise FileTooLargeError(max_upload_size_mb)
                    file_hash.update(chunk)
                    target.write(chunk)
            tmp_path.replace(save_path)
        except Exception:
            self._remove_local(str(tmp_path))
            raise
        return str(save_path), file_size, file_hash.hexdigest()

    # ---- list ----

    def list_files(
        self,
        page: int = 1,
        size: int = 20,
        *,
        user_id: str,
    ) -> tuple[list[dict], int]:
        if not self._db_ok:
            return [], 0
        with FileInfoRepo() as repo:
            rows, total = repo.paginate(
                page,
                size,
                AiFileInfo.user_id == user_id,
                order_by=AiFileInfo.created_at.desc(),
            )
        records = [
            {
                "fileId": r.file_id, "fileName": r.file_name,
                "fileType": r.file_type, "fileSize": r.file_size,
                "status": r.status, "createdAt": str(r.created_at) if r.created_at else "",
            }
            for r in rows
        ]
        return records, total

    # ---- info ----

    def get_info(self, file_id: str, *, user_id: str) -> dict | None:
        if not self._db_ok:
            return None
        with FileInfoRepo() as repo:
            r = repo.find_one(
                AiFileInfo.file_id == file_id,
                AiFileInfo.user_id == user_id,
            )
        if not r:
            return None
        return {
            "fileId": r.file_id, "fileName": r.file_name,
            "fileType": r.file_type, "fileSize": r.file_size,
            "status": r.status, "createdAt": str(r.created_at) if r.created_at else "",
            "conversationId": r.session_id or "",
        }

    # ---- content ----

    def get_content(self, file_id: str, *, user_id: str) -> dict | None:
        if not self._db_ok:
            return None
        with FileInfoRepo() as repo:
            r = repo.find_one(
                AiFileInfo.file_id == file_id,
                AiFileInfo.user_id == user_id,
            )
        if not r:
            return None
        return {
            "fileId": r.file_id,
            "fileName": r.file_name,
            "extractedText": r.extracted_text or "",
        }

    # ---- delete ----

    def delete(self, file_id: str, *, user_id: str) -> bool:
        if self._db_ok:
            with FileInfoRepo() as repo:
                info = repo.find_one(
                    AiFileInfo.file_id == file_id,
                    AiFileInfo.user_id == user_id,
                )
                if info:
                    minio = self._get_minio()
                    if minio and info.minio_path:
                        try:
                            minio.remove_object(
                                get_settings().minio_bucket,
                                info.minio_path,
                            )
                        except S3Error:
                            pass
                    if self._vector_store.ready:
                        self._vector_store.delete_by_file(file_id)
                    return repo.delete_by(
                        AiFileInfo.file_id == file_id,
                        AiFileInfo.user_id == user_id,
                    ) > 0
        return False

    # ---- exists ----

    def exists(self, file_id: str, *, user_id: str) -> bool:
        if not self._db_ok:
            return False
        with FileInfoRepo() as repo:
            return repo.find_one(
                AiFileInfo.file_id == file_id,
                AiFileInfo.user_id == user_id,
            ) is not None


file_service = FileService()
