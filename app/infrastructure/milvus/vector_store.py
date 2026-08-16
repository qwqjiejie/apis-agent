import logging

from pymilvus import MilvusClient, DataType

from app.config.settings import get_settings
from app.infrastructure.reliability import HealthCheckResult, retry_sync

logger = logging.getLogger("apis")

COLLECTION_NAME = "file_chunks"

FIELD_ID = "id"
FIELD_DOC_ID = "doc_id"
FIELD_FILE_ID = "file_id"
FIELD_CHUNK_IDX = "chunk_idx"
FIELD_TEXT = "text"
FIELD_VECTOR = "vector"
FIELD_FILE_NAME = "file_name"
FIELD_ENABLED = "enabled"
FIELD_UPLOADED_AT = "uploaded_at"
FIELD_EMBEDDING_MODEL_VERSION = "embedding_model_version"


class VectorStore:

    def __init__(self):
        self._client: MilvusClient | None = None
        self._ready = False
        self._connect_error: str | None = None

    def connect(self) -> bool:
        """Connect to Milvus explicitly; construction and import do not access external services."""
        if self._ready:
            return True
        if not get_settings().milvus_host:
            return False
        try:
            uri = f"http://{get_settings().milvus_host}:{get_settings().milvus_port}"
            token = f"{get_settings().milvus_user}:{get_settings().milvus_pass}" if get_settings().milvus_user else None

            self._client = MilvusClient(
                uri=uri,
                token=token,
                timeout=get_settings().external_connect_timeout_seconds,
            )
            db_name = get_settings().milvus_db or "default"
            if db_name != "default":
                dbs = [d for d in self._client.list_databases()]
                if db_name not in dbs:
                    self._client.create_database(db_name)
                    logger.info(f"Milvus database '{db_name}' 已创建")
                self._client.use_database(db_name)
            self._ensure_collection()
            self._ready = True
            self._connect_error = None
            logger.info(f"Milvus 连接成功: {uri}, db={db_name}")
        except Exception as e:
            self._connect_error = str(e)
            self._client = None
            self._ready = False
            logger.warning(f"Milvus 连接失败: {e}")
        return self._ready

    def health_check(self) -> HealthCheckResult:
        if not get_settings().milvus_host:
            return HealthCheckResult("Milvus", False, "not configured")
        if self.connect():
            return HealthCheckResult("Milvus", True)
        return HealthCheckResult("Milvus", False, self._connect_error or "unavailable")

    def check_milvus(self):
        """Require a working Milvus connection at startup or raise MilvusError."""
        if not get_settings().milvus_host:
            return
        if not self.connect():
            from app.common.exceptions import MilvusError
            raise MilvusError(f"Milvus 连接失败: {self._connect_error}")

    def _ensure_collection(self):
        if self._client.has_collection(COLLECTION_NAME):
            self._client.load_collection(COLLECTION_NAME)
            return
        dim = get_settings().embedding_dim
        try:
            schema = self._client.create_schema(
                auto_id=False,
                enable_dynamic_field=True,
            )
            schema.add_field(field_name="id", datatype=DataType.VARCHAR, is_primary=True, max_length=128)
            schema.add_field(field_name="vector", datatype=DataType.FLOAT_VECTOR, dim=dim)
            index_params = self._client.prepare_index_params()
            index_params.add_index(field_name="vector", index_type="IVF_FLAT", metric_type="COSINE", params={"nlist": 128})
            self._client.create_collection(
                collection_name=COLLECTION_NAME,
                schema=schema,
                index_params=index_params,
            )
            self._client.load_collection(COLLECTION_NAME)
            logger.info(f"Milvus collection '{COLLECTION_NAME}' 已创建, dim={dim}")
        except Exception as e:
            logger.warning(f"创建 collection 失败: {e}")

    @property
    def ready(self) -> bool:
        return self._ready

    def insert_chunks(
        self,
        file_id: str,
        chunks: list[str],
        vectors: list[list[float]],
        *,
        file_name: str = "",
        uploaded_at: str = "",
        enabled: bool = False,
        embedding_model_version: str = "",
        start_chunk_idx: int = 0,
    ) -> int:
        if not self._ready:
            return 0
        data = []
        for i, (chunk, vec) in enumerate(zip(chunks, vectors)):
            chunk_idx = start_chunk_idx + i
            data.append({
                "id": f"{file_id}_{chunk_idx}",
                "vector": vec,
                FIELD_DOC_ID: file_id,
                FIELD_FILE_ID: file_id,
                FIELD_CHUNK_IDX: chunk_idx,
                FIELD_TEXT: chunk[:2000],
                FIELD_FILE_NAME: file_name,
                FIELD_ENABLED: enabled,
                FIELD_UPLOADED_AT: uploaded_at,
                FIELD_EMBEDDING_MODEL_VERSION: embedding_model_version,
            })
        try:
            retry_sync(
                lambda: self._client.insert(
                    collection_name=COLLECTION_NAME,
                    data=data,
                ),
                attempts=get_settings().external_retry_attempts,
            )
            logger.info(f"Milvus 写入 {len(data)} 条, file_id={file_id}")
            return len(data)
        except Exception as e:
            logger.error(f"Milvus 写入失败: {e}")
            return 0

    def search(
        self,
        query_vector: list[float],
        top_k: int = 5,
        *,
        file_ids: list[str] | None = None,
        expr: str = "",
    ) -> list[dict]:
        if not self._ready:
            return []
        try:
            self._client.load_collection(COLLECTION_NAME)
            filter_expr = expr
            if file_ids is not None:
                if not file_ids:
                    return []
                quoted = ", ".join(f'"{item}"' for item in file_ids)
                filter_expr = f"{FIELD_FILE_ID} in [{quoted}]"
            results = self._client.search(
                collection_name=COLLECTION_NAME,
                data=[query_vector],
                limit=top_k,
                filter=filter_expr or None,
                output_fields=[
                    FIELD_DOC_ID,
                    FIELD_FILE_ID,
                    FIELD_TEXT,
                    FIELD_CHUNK_IDX,
                    FIELD_FILE_NAME,
                    FIELD_EMBEDDING_MODEL_VERSION,
                ],
            )
            if not results or not results[0]:
                return []
            return [
                {
                    "text": r["entity"].get(FIELD_TEXT, ""),
                    "doc_id": r["entity"].get(FIELD_DOC_ID, "") or r["entity"].get(FIELD_FILE_ID, ""),
                    "file_id": r["entity"].get(FIELD_FILE_ID, ""),
                    "file_name": r["entity"].get(FIELD_FILE_NAME, ""),
                    "score": r["distance"],
                    "chunk_idx": r["entity"].get(FIELD_CHUNK_IDX, 0),
                    "embedding_model_version": r["entity"].get(FIELD_EMBEDDING_MODEL_VERSION, ""),
                }
                for r in results[0]
            ]
        except Exception as e:
            logger.error(f"Milvus 搜索失败: {e}")
            return []

    def delete_by_file(self, file_id: str) -> bool:
        if not self._ready:
            return False
        try:
            self._client.delete(collection_name=COLLECTION_NAME, filter=f'{FIELD_FILE_ID} == "{file_id}"')
            return True
        except Exception as e:
            logger.error(f"Milvus 删除失败: {e}")
            return False

    def count_by_file(self, file_id: str) -> int:
        if not self._ready:
            return 0
        try:
            rows = self._client.query(
                collection_name=COLLECTION_NAME,
                filter=f'{FIELD_FILE_ID} == "{file_id}"',
                output_fields=[FIELD_ID],
            )
            return len(rows or [])
        except Exception as e:
            logger.error(f"Milvus 查询向量数量失败: {e}")
            return 0

    def close(self):
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._ready = False


vector_store = VectorStore()
