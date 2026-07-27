"""Neo4j knowledge graph connection adapter.

Neo4j is optional and falls back automatically when unconfigured or initialization
fails. All graph operations pass through this manager so the business layer does
not depend directly on the Neo4j driver.
"""

from __future__ import annotations

import logging
from typing import Any

from app.config.settings import get_settings
from app.infrastructure.reliability import HealthCheckResult, retry_async

logger = logging.getLogger("apis")


class Neo4jManager:
    """Neo4j connection manager; when unconfigured, available=False and operations are skipped."""

    def __init__(self):
        self._driver = None
        self._available = False

    @property
    def available(self) -> bool:
        return self._available

    async def initialize(self, uri: str = "", user: str = "", password: str = ""):
        """Initialize the Neo4j connection, skipping it when any parameter is empty."""
        if not uri or not user or not password:
            logger.info("[Neo4j] 未配置，知识图谱功能降级")
            return

        try:
            from neo4j import AsyncGraphDatabase
            self._driver = AsyncGraphDatabase.driver(
                uri,
                auth=(user, password),
                connection_timeout=get_settings().external_connect_timeout_seconds,
            )
            # Connectivity check
            async with self._driver.session() as session:
                await session.run("RETURN 1")
            self._available = True
            logger.info(f"[Neo4j] 连接成功: {uri}")
        except ImportError:
            logger.warning("[Neo4j] neo4j 驱动未安装，知识图谱功能不可用。pip install neo4j")
        except Exception as e:
            logger.warning(f"[Neo4j] 初始化失败（降级，不影响核心功能）: {e}")

    async def health_check(self) -> HealthCheckResult:
        if not self._driver:
            return HealthCheckResult("Neo4j", False, "not configured")
        try:
            await retry_async(
                self._driver.verify_connectivity,
                attempts=get_settings().external_retry_attempts,
            )
            return HealthCheckResult("Neo4j", True)
        except Exception as exc:
            return HealthCheckResult("Neo4j", False, str(exc))

    async def close(self):
        if self._driver:
            await self._driver.close()
            self._available = False

    async def run_cypher(self, query: str, params: dict | None = None) -> list[dict[str, Any]]:
        """Execute a Cypher query and return its records."""
        if not self._available or not self._driver:
            return []
        try:
            async with self._driver.session() as session:
                result = await session.run(query, params or {})
                records = await result.data()
                return records
        except Exception as e:
            logger.warning(f"[Neo4j] 查询失败: {e}")
            return []

    async def upsert_entity(self, label: str, name: str, properties: dict | None = None):
        """Create or update an entity node."""
        props = properties or {}
        props["name"] = name
        props_str = ", ".join(f"{k}: ${k}" for k in props)
        await self.run_cypher(
            f"MERGE (n:{label} {{name: $name}}) SET {props_str}",
            props,
        )

    async def upsert_relation(self, from_label: str, from_name: str,
                               rel_type: str, to_label: str, to_name: str):
        """Create or update a relationship between entities."""
        await self.run_cypher(
            f"""MERGE (a:{from_label} {{name: $from_name}})
                MERGE (b:{to_label} {{name: $to_name}})
                MERGE (a)-[:{rel_type}]->(b)""",
            {"from_name": from_name, "to_name": to_name},
        )

    async def search_related(self, keyword: str, max_hops: int = 2, limit: int = 20) -> list[dict]:
        """Search for entities and relationships related to the keywords."""
        return await self.run_cypher(
            f"""MATCH (n)
                WHERE n.name CONTAINS $keyword
                OPTIONAL MATCH path=(n)-[*1..{max_hops}]-(related)
                RETURN n.name AS entity, labels(n) AS labels,
                       related.name AS related_entity, labels(related) AS related_labels
                LIMIT $limit""",
            {"keyword": keyword, "limit": limit},
        )


neo4j_manager = Neo4jManager()
