import pytest

from app.gate import ConfirmationGate, MemoryAudit, MemoryStore
from app.tools import SessionContext, ToolBox

EMPLOYEES = {
    "E101": {
        "id": "E101",
        "name": "Shashikant Dev",
        "role": "manager",
        "approval_limit_inr": 200_000,
        "exception_ceiling_inr": 500_000,
    },
    "E201": {
        "id": "E201",
        "name": "Ravi Menon",
        "role": "director",
        "approval_limit_inr": 1_000_000,
        "exception_ceiling_inr": 1_500_000,
    },
}
KNOWN_VENDORS = {"Brightline Tools", "Kaveri Castings"}


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture(params=["memory", "docstore"])
def store(request):
    """Every gate test runs on both stores: the in-memory one and the Firestore-shaped one."""
    if request.param == "memory":
        return MemoryStore()
    from app.store.docstore import DocStore, MemoryDB

    return DocStore(MemoryDB())


@pytest.fixture
def audit():
    return MemoryAudit()


@pytest.fixture
def gate(store, audit, clock):
    return ConfirmationGate(
        store,
        audit,
        get_employee=EMPLOYEES.get,
        known_names=lambda n: n in KNOWN_VENDORS,
        ttl_seconds=60,
        clock=clock,
    )


@pytest.fixture
def toolbox(gate):
    return ToolBox(gate=gate, search=lambda q: [], lookup_employee=EMPLOYEES.get)


@pytest.fixture
def ctx():
    return SessionContext(session_id="S1", employee_id="E101")


SPEND = {
    "vendor": "Brightline Tools",
    "amount_inr": 420_000,
    "category": "tooling",
    "justification": "Die set needed for the Chennai line restart",
    "clause_id": "PRC-4.2",
}
TICKET = {
    "category": "data_sharing",
    "summary": "Drawing pack shared with the wrong client",
    "severity": "high",
    "clause_id": "DSH-3.1",
}
APPROVAL = {
    "approver_id": "E201",
    "subject": "Spend above exception ceiling",
    "summary": "Kaveri Castings order of 9 lakh for Pune plant",
    "amount_inr": 900_000,
    "clause_id": "PRC-5.1",
}
