"""OnlineEval collection and A/B comparison.

Collects real user interaction data (ratings and feedback), groups statistics by
Agent configuration, and supports A/B comparisons across prompts, models, and tools.

Evaluation metrics:
- User satisfaction (positive rating rate)
- Time to first response
- Tool call count
- Answer completion rate
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("apis")


@dataclass
class EvalRecord:
    """Evaluation record for one interaction."""
    session_id: str
    agent_version: str = "default"      # Agent configuration version identifier (A/B group)
    rating: int = 0                      # User rating: 1=positive, -1=negative, 0=unrated
    comment: str = ""
    first_response_ms: int = 0           # Time to first response
    total_response_ms: int = 0           # Total response time
    tool_count: int = 0                  # Tool call count
    query_length: int = 0                # Question length
    answer_length: int = 0               # Answer length
    completed: bool = True               # Whether the interaction completed successfully
    model_name: str = ""                 # Model name used
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class OnlineEvalCollector:
    """Online evaluation collector.

    Usage:
        collector = OnlineEvalCollector()
        collector.record(record)
        summary = collector.summary(agent_version="v2")
    """

    def __init__(self, max_records: int = 10000):
        self._records: list[EvalRecord] = []
        self._max = max_records

    def record(self, record: EvalRecord):
        self._records.append(record)
        if len(self._records) > self._max:
            self._records = self._records[-self._max:]

    def summary(self, agent_version: str = "") -> dict[str, Any]:
        """Aggregate metrics by agent_version."""
        records = self._records
        if agent_version:
            records = [r for r in records if r.agent_version == agent_version]

        if not records:
            return {"count": 0}

        rated = [r for r in records if r.rating != 0]
        thumbs_up = [r for r in rated if r.rating == 1]
        completed_list = [r for r in records if r.completed]

        return {
            "count": len(records),
            "rated_count": len(rated),
            "thumbs_up_rate": round(len(thumbs_up) / len(rated), 3) if rated else 0,
            "completion_rate": round(len(completed_list) / len(records), 3) if records else 0,
            "avg_first_response_ms": round(
                sum(r.first_response_ms for r in records) / len(records)
            ) if records else 0,
            "avg_tool_count": round(
                sum(r.tool_count for r in records) / len(records), 1
            ) if records else 0,
            "avg_query_length": round(
                sum(r.query_length for r in records) / len(records)
            ) if records else 0,
        }

    def compare(self, version_a: str, version_b: str) -> dict[str, Any]:
        """Compare metrics for two Agent versions."""
        return {
            version_a: self.summary(version_a),
            version_b: self.summary(version_b),
        }

    def get_records(self, limit: int = 100) -> list[dict]:
        """Return the most recent evaluation records."""
        return [
            {
                "sessionId": r.session_id,
                "agentVersion": r.agent_version,
                "rating": r.rating,
                "comment": r.comment,
                "firstResponseMs": r.first_response_ms,
                "toolCount": r.tool_count,
                "completed": r.completed,
                "modelName": r.model_name,
                "timestamp": r.timestamp,
            }
            for r in self._records[-limit:]
        ]


online_eval = OnlineEvalCollector()
