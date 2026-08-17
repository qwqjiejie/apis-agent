import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import model_validator
from pydantic_settings import BaseSettings


def _get_env_file() -> Path:
    env_file = os.getenv("APIS_ENV_FILE")
    if env_file:
        return Path(env_file)
    return Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # Runtime environment and data directory
    app_env: str = "development"
    data_dir: str = "~/.local/share/apis-agent"

    # LLM configuration
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o"
    fallback_model: str = ""  # Fallback model name (leave empty to disable fallback)

    # Ragas judge configuration. The judge reuses the main OpenAI-compatible API.
    # Leave empty to use llm_model; set a stronger model for formal evaluations.
    ragas_judge_model: str = ""

    # Vision model configuration (image recognition)
    vision_model: str = "qwen3.7-plus"

    # Search configuration
    tavily_api_key: str = ""

    # Service configuration
    server_host: str = "0.0.0.0"
    server_port: int = 8080
    log_level: str = "INFO"
    jwt_secret: str = ""

    # Agent configuration
    max_agent_iterations: int = 5
    max_history_rounds: int = 20
    max_query_length: int = 10000

    # PostgreSQL configuration for application data
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_user: str = "postgres"
    pg_password: str = ""
    pg_db: str = "apis_agent"
    pg_pool_size: int = 10
    pg_max_overflow: int = 20

    # Dedicated PostgreSQL connection for LangGraph (checkpointer and store)
    # Leave empty to build it automatically from pg_* settings.
    langgraph_db_url: str = ""

    # MinIO configuration
    minio_host: str = ""
    minio_port: int = 9000
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "apis"
    upload_dir: str = "uploads"
    managed_skills_dir: str = "skills"
    artifacts_dir: str = "artifacts"
    evaluation_results_dir: str = "evaluations"
    # 0 means unlimited. RAG document upload streams to disk to avoid loading large files into memory.
    max_upload_size_mb: int = 0

    # Milvus configuration
    milvus_host: str = ""
    milvus_port: int = 19530
    milvus_user: str = ""
    milvus_pass: str = ""
    milvus_db: str = "default"

    # Redis configuration
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""

    # Neo4j knowledge graph configuration (optional)
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""

    # Embedding configuration
    # Leave base URL / API key empty to reuse the main OpenAI-compatible LLM config.
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-v4"
    embedding_dim: int = 1024

    # RAG knowledge base configuration
    rag_chunk_size: int = 800
    rag_chunk_overlap: int = 120
    rag_top_k: int = 5
    rag_similarity_threshold: float = 0.6
    rag_embed_batch_size: int = 10
    rag_task_max_concurrency: int = 2
    rag_task_timeout_seconds: int = 300
    rag_task_max_retries: int = 3
    rag_status_poll_interval_seconds: int = 4

    # Task control configuration
    task_lock_timeout_seconds: int = 300

    # External infrastructure reliability
    external_connect_timeout_seconds: float = 5.0
    external_operation_timeout_seconds: float = 60.0
    external_retry_attempts: int = 2
    ragas_metric_timeout_seconds: float = 120.0
    ragas_judge_max_tokens: int = 1024
    ragas_judge_disable_thinking: bool = False
    ragas_judge_system_prompt: str = ""

    # Deep-research configuration
    deep_research_max_concurrency: int = 3
    deep_research_max_iterations: int = 3
    deep_research_max_sub_tasks: int = 6

    # Model gateway configuration
    gateway_health_probe_interval_sec: int = 30
    gateway_circuit_breaker_threshold: int = 5
    gateway_circuit_breaker_cooldown_sec: int = 30

    # Rate-limit configuration
    rate_limit_enabled: bool = True
    rate_limit_user_per_min: int = 60
    rate_limit_ip_per_min: int = 300
    rate_limit_window_sec: int = 60

    # Langfuse tracing configuration (leave empty to disable)
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""

    # Context compression configuration
    compression_enabled: bool = True
    compression_layer_1_keep_recent_rounds: int = 2
    compression_layer_2_threshold_ratio: float = 0.75
    max_context_tokens: int = 128000

    model_config = {"env_file": str(_get_env_file()), "env_file_encoding": "utf-8", "extra": "ignore"}

    def resolve_data_path(self, child: str) -> Path:
        root = Path(self.data_dir).expanduser()
        if not root.is_absolute():
            root = Path(__file__).resolve().parents[2] / root
        path = Path(child).expanduser()
        return path if path.is_absolute() else root / path

    @property
    def upload_path(self) -> Path:
        return self.resolve_data_path(self.upload_dir)

    @property
    def managed_skills_path(self) -> Path:
        return self.resolve_data_path(self.managed_skills_dir)

    @property
    def artifacts_path(self) -> Path:
        return self.resolve_data_path(self.artifacts_dir)

    @property
    def evaluation_results_path(self) -> Path:
        return self.resolve_data_path(self.evaluation_results_dir)

    @property
    def resolved_ragas_judge_model(self) -> str:
        return self.ragas_judge_model or self.llm_model

    @property
    def resolved_embedding_base_url(self) -> str:
        return self.embedding_base_url or self.llm_base_url

    @property
    def resolved_embedding_api_key(self) -> str:
        return self.embedding_api_key or self.llm_api_key

    @property
    def bundled_skills_path(self) -> Path:
        return Path(__file__).resolve().parents[1] / "skills"

    @model_validator(mode="after")
    def validate_critical_config(self) -> "Settings":
        if not self.llm_api_key:
            raise ValueError("llm_api_key 未配置，LLM API 密钥为必填项")
        parsed = urlparse(self.llm_base_url)
        if not parsed.scheme or not parsed.netloc:
            raise ValueError(f"llm_base_url 格式无效: {self.llm_base_url}")
        if self.embedding_base_url:
            parsed_embedding = urlparse(self.embedding_base_url)
            if not parsed_embedding.scheme or not parsed_embedding.netloc:
                raise ValueError(f"embedding_base_url 格式无效: {self.embedding_base_url}")
        if self.app_env.lower() == "production":
            missing = [
                name
                for name, value in (
                    ("pg_password", self.pg_password),
                )
                if not value
            ]
            if missing:
                raise ValueError(
                    "生产环境缺少必填配置: " + ", ".join(missing)
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
