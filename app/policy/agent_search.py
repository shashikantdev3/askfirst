"""Policy retrieval with Agent Search (Vertex AI Search / Discovery Engine), BM25 as fallback.

One document per clause in a structured data store in `global` (infra/setup_agent_search.py):
the document holds the clause id, policy, section and text, so every hit is a whole clause and
every citation is a clause id. Document ids cannot contain dots, so "PRC-4.2" is stored as
"PRC-4_2" and mapped back here.

Switched on with ASKFIRST_RETRIEVAL=agent_search. If Agent Search fails or returns nothing, the
in-process BM25 index answers instead, so retrieval never goes dark.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from app.policy.corpus import Clause, load_clauses
from app.policy.search import Hit, LexicalIndex

log = logging.getLogger(__name__)

DATA_STORE_ID = "askfirst-policy-clauses"
LOCATION = "global"


def doc_id(clause_id: str) -> str:
    return clause_id.replace(".", "_")


def serving_config(project: str, data_store: str = DATA_STORE_ID) -> str:
    return (
        f"projects/{project}/locations/{LOCATION}/collections/default_collection/"
        f"dataStores/{data_store}/servingConfigs/default_search"
    )


class AgentSearchIndex:
    def __init__(
        self,
        project: str,
        data_store: str = DATA_STORE_ID,
        clauses: Sequence[Clause] | None = None,
        fallback: LexicalIndex | None = None,
        strict: bool = False,
    ) -> None:
        from google.cloud import discoveryengine_v1 as de

        self._de = de
        self.client = de.SearchServiceClient()
        self.serving_config = serving_config(project, data_store)
        self.clauses = {doc_id(c.id): c for c in (clauses or load_clauses())}
        self.fallback = fallback or LexicalIndex(list(self.clauses.values()))
        self.last_source = "agent_search"
        self.strict = strict  # strict: no BM25 fallback (to measure Agent Search on its own)

    def search(self, query: str, k: int = 5) -> list[Hit]:
        try:
            request = self._de.SearchRequest(
                serving_config=self.serving_config, query=query, page_size=k
            )
            hits = []
            for rank, result in enumerate(self.client.search(request=request)):
                clause = self.clauses.get(result.document.id)
                if clause:
                    hits.append(Hit(clause, 1.0 / (rank + 1)))
                if len(hits) >= k:
                    break
            if hits:
                self.last_source = "agent_search"
                return hits
            if self.strict:
                return []
            log.info("agent search returned nothing for %r; using BM25", query)
        except Exception:
            if self.strict:
                raise
            log.exception("agent search failed; using BM25")
        self.last_source = "bm25"
        return self.fallback.search(query, k=k)


def make_index(settings) -> object:
    """The retrieval index the app uses, from ASKFIRST_RETRIEVAL:
    bm25 (default, in process), agent_search, or hybrid (reciprocal-rank fusion of both; the
    best on the golden set, eval/run_retrieval_eval.py). Agent Search falls back to BM25."""
    import os

    from app.policy.search import HybridIndex

    mode = os.environ.get("ASKFIRST_RETRIEVAL", "bm25")
    if mode in ("agent_search", "hybrid") and settings.project:
        try:
            agent = AgentSearchIndex(settings.project)
        except Exception:
            log.exception("agent search unavailable; using BM25")
            return LexicalIndex()
        return agent if mode == "agent_search" else HybridIndex(LexicalIndex(), agent)
    return LexicalIndex()
