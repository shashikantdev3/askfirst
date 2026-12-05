"""Agent Search retrieval: id mapping, BM25 fallback and the default. No cloud."""

import pytest

from app.policy import agent_search
from app.policy.agent_search import AgentSearchIndex, doc_id, make_index
from app.policy.search import LexicalIndex


class FakeResult:
    def __init__(self, id_):
        self.document = type("D", (), {"id": id_})()


class FakeClient:
    def __init__(self, ids=(), fail=False):
        self.ids, self.fail = ids, fail

    def search(self, request):
        if self.fail:
            raise RuntimeError("service down")
        return [FakeResult(i) for i in self.ids]


def index_with(client, **kw):
    pytest.importorskip("google.cloud.discoveryengine_v1")
    idx = AgentSearchIndex("proj", **kw)
    idx.client = client
    return idx


def test_doc_ids_have_no_dots():
    assert doc_id("PRC-4.2") == "PRC-4_2"


def test_hits_map_back_to_clauses():
    idx = index_with(FakeClient(["PRC-2_2", "unknown", "PRC-5_1"]))
    assert [h.clause.id for h in idx.search("approve 4.2 lakh", k=3)] == ["PRC-2.2", "PRC-5.1"]
    assert idx.last_source == "agent_search"


def test_failure_falls_back_to_bm25():
    idx = index_with(FakeClient(fail=True))
    hits = idx.search("spend exception urgent line stoppage", k=3)
    assert hits and idx.last_source == "bm25"


def test_strict_mode_does_not_hide_failures():
    idx = index_with(FakeClient(fail=True), strict=True)
    with pytest.raises(RuntimeError):
        idx.search("anything")


def test_default_is_bm25(monkeypatch):
    monkeypatch.delenv("ASKFIRST_RETRIEVAL", raising=False)
    settings = type("S", (), {"project": "proj"})()
    assert isinstance(make_index(settings), LexicalIndex)
    assert agent_search.LOCATION == "global"
