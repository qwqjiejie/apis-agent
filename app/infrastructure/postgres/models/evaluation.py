from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, Float, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.postgres.models.session import Base
from app.infrastructure.postgres.repository import BaseRepository


def _now():
    return datetime.now(timezone.utc)


class AiRagEvaluation(Base):
    __tablename__ = "agentx_rag_evaluation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evaluation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0)
    threshold: Mapped[float] = mapped_column(Float, default=0.7)
    rag_endpoint: Mapped[str | None] = mapped_column(String(1000))
    selected_metrics: Mapped[list | None] = mapped_column(JSONB)
    concurrency: Mapped[int] = mapped_column(Integer, default=1)
    weights: Mapped[dict | None] = mapped_column(JSONB)
    dataset_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    model_config: Mapped[dict] = mapped_column(JSONB, default=dict)
    models: Mapped[dict] = mapped_column(JSONB, default=dict)
    stages: Mapped[list] = mapped_column(JSONB, default=list)
    metric_definitions: Mapped[dict] = mapped_column(JSONB, default=dict)
    report_json: Mapped[dict | None] = mapped_column(JSONB)
    overall_score: Mapped[float | None] = mapped_column(Float)
    error_msg: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    __table_args__ = (
        Index("uk_rag_eval_id", "evaluation_id", unique=True),
        Index("idx_rag_eval_user_created", "user_id", "created_at"),
        Index("idx_rag_eval_status", "status"),
    )


class AiRagEvaluationCase(Base):
    __tablename__ = "agentx_rag_evaluation_case"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), default="")
    sample_index: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str | None] = mapped_column(Text)
    reference_contexts: Mapped[list | None] = mapped_column(JSONB)
    response: Mapped[str | None] = mapped_column(Text)
    retrieved_contexts: Mapped[list | None] = mapped_column(JSONB)
    metrics: Mapped[dict | None] = mapped_column(JSONB)
    result_json: Mapped[dict | None] = mapped_column(JSONB)
    error_msg: Mapped[str | None] = mapped_column(Text)
    difficulty: Mapped[str | None] = mapped_column(String(32))
    category: Mapped[str | None] = mapped_column(String(100))
    question_type: Mapped[str | None] = mapped_column(String(32))
    source_mode: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    __table_args__ = (
        Index("uk_rag_eval_case_id", "case_id", unique=True),
        Index("idx_rag_eval_case_eval_status", "evaluation_id", "status", "sample_index"),
        Index("idx_rag_eval_case_eval_index", "evaluation_id", "sample_index"),
        Index("idx_rag_eval_case_user", "user_id"),
    )


class RagEvaluationRepo(BaseRepository[AiRagEvaluation]):
    model = AiRagEvaluation

    def find_by_evaluation_id(self, evaluation_id: str) -> AiRagEvaluation | None:
        return self.find_one(AiRagEvaluation.evaluation_id == evaluation_id)


class RagEvaluationCaseRepo(BaseRepository[AiRagEvaluationCase]):
    model = AiRagEvaluationCase
