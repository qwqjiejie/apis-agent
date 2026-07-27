"""GraphRAG retrieval enhanced by a document knowledge graph.

Supplements vector retrieval with related entities and relationships from the
Neo4j knowledge graph to improve answer completeness and accuracy.

Falls back to a no-op when Neo4j is unavailable.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("apis")


class GraphRAGService:
    """Knowledge-graph-enhanced retrieval service."""

    def __init__(self, neo4j_manager=None):
        self._neo4j = neo4j_manager

    @property
    def available(self) -> bool:
        return self._neo4j is not None and self._neo4j.available

    async def extract_keywords(self, query: str, context: str = "",
                                max_keywords: int = 5) -> list[str]:
        """Extract graph search keywords from the query and context.

        Delegate extraction to the LLM with a heuristic fallback.
        """
        # Heuristic: take contiguous 2-5 character segments from the query.
        keywords = []
        # Simple tokenization
        import re
        words = re.findall(r'[一-鿿\w]{2,6}', query)
        keywords = list(set(words))[:max_keywords]

        if not keywords and context:
            words = re.findall(r'[一-鿿\w]{2,6}', context[:500])
            keywords = list(set(words))[:max_keywords]

        # LLM extraction when precision is needed
        if not keywords:
            return [query[:10]]

        return keywords

    async def graph_rag(self, keywords: list[str], question: str = "",
                        max_entities: int = 15, max_relations: int = 30,
                        max_hops: int = 2) -> GraphContext | None:
        """Execute graph-enhanced retrieval.

        Args:
            keywords: Search keyword list.
            question: Original user question used for relevance filtering.
            max_entities: Maximum entity count.
            max_relations: Maximum relationship count.
            max_hops: Maximum hop count.

        Returns:
            GraphContext, or None when the graph is unavailable.
        """
        if not self.available:
            return None

        all_results = []
        for kw in keywords[:3]:
            results = await self._neo4j.search_related(kw, max_hops=max_hops)
            all_results.extend(results)

        if not all_results:
            return None

        # Deduplicate and limit results.
        seen = set()
        entities: list[dict] = []
        relations: list[dict] = []
        for r in all_results[:max_entities]:
            entity = str(r.get("entity", ""))
            if entity and entity not in seen:
                seen.add(entity)
                labels = r.get("labels", [])
                entities.append({"name": entity, "labels": labels})

                related = r.get("related_entity")
                if related and str(related) not in seen:
                    relations.append({
                        "from": entity,
                        "to": str(related),
                    })

        context = GraphContext(
            entities=entities[:max_entities],
            relations=relations[:max_relations],
        )

        if context.is_empty():
            return None

        logger.info(f"[GraphRAG] 检索到 {len(context.entities)} 实体, {len(context.relations)} 关系")
        return context

    def format_context(self, ctx) -> str:
        """Format GraphContext as LLM-readable text."""
        if ctx is None or ctx.is_empty():
            return ""

        lines = ["## 知识图谱上下文", ""]
        lines.append("### 相关实体")
        for e in ctx.entities[:10]:
            labels = ", ".join(e.get("labels", []))
            lines.append(f"- {e['name']} ({labels})")

        if ctx.relations:
            lines.append("")
            lines.append("### 实体关系")
            for r in ctx.relations[:15]:
                lines.append(f"- {r['from']} → {r['to']}")

        return "\n".join(lines)


class GraphContext:
    """Graph retrieval context."""

    def __init__(self, entities: list[dict] | None = None,
                 relations: list[dict] | None = None):
        self.entities = entities or []
        self.relations = relations or []

    def is_empty(self) -> bool:
        return len(self.entities) == 0


graph_rag_service = GraphRAGService()
