import pytest

from relapse.memory import LocalMemory, similarity, symptom_text


def symptom(statuses, p95=100):
    return {"statuses": statuses, "p95_ms": p95, "success_rate": 0.0}


TIMEOUT, REFUSED, SLOW = symptom({"504": 10, "503": 2}, 900), symptom({"502": 12}), symptom({"200": 12}, 1500)


def incident(i, cause, s, at=1.0):
    return {"id": i, "cause": cause, "explanation": "", "service": "payments", "symptom": s, "fix_text": f"Fix {cause}",
            "checks": [], "steps": 3, "seconds": 1, "tokens": 0, "at": at}


@pytest.fixture(params=["local", pytest.param("cognee", marks=pytest.mark.cognee)])
def memory(request, tmp_path_factory):
    if request.param == "local":
        return LocalMemory(tmp_path_factory.mktemp("m") / "memory.sqlite")
    pytest.importorskip("cognee")
    return cognee_store(tmp_path_factory).scoped(request.node.name)


_store = None


def cognee_store(factory):
    global _store
    if _store is None:
        from relapse.cognee_memory import CogneeMemory
        _store = CogneeMemory(factory.mktemp("cognee"))
    return _store


def test_symptoms_read_as_plain_words():
    assert symptom_text(TIMEOUT) == "calls time out with 504; a service says it is busy, 503; checkout is very slow"
    assert symptom_text(symptom({"200": 5}, None)) == "checkout is unhealthy"


def test_similarity_is_symmetric_and_bounded():
    assert similarity(TIMEOUT, TIMEOUT) == 1 and similarity(TIMEOUT, REFUSED) == 0
    assert similarity(TIMEOUT, SLOW) == similarity(SLOW, TIMEOUT)


def test_recalls_the_matching_incident_and_not_the_others(memory):
    memory.remember(incident("a", "service_crashed", REFUSED))
    memory.remember(incident("b", "bank_degraded", TIMEOUT))
    assert [(r["cause"], r["fix_text"]) for r in memory.recall(symptom({"504": 12}, 880))] == [("bank_degraded", "Fix bank_degraded")]
    assert [r["cause"] for r in memory.recall(REFUSED)] == ["service_crashed"]


def test_lookalikes_both_come_back_once_each(memory):
    for i, cause in enumerate(["bank_degraded", "timeout_too_short", "bank_degraded"]):
        memory.remember(incident(str(i), cause, TIMEOUT, at=i))
    assert sorted(r["cause"] for r in memory.recall(TIMEOUT)) == ["bank_degraded", "timeout_too_short"]
    assert [i["id"] for i in memory.all()] == ["2", "1", "0"]


def test_forgetting_is_complete(memory):
    memory.remember(incident("a", "service_crashed", REFUSED))
    memory.clear()
    assert memory.all() == [] and memory.recall(REFUSED) == []


@pytest.mark.cognee
def test_histories_do_not_leak_into_each_other(tmp_path_factory):
    pytest.importorskip("cognee")
    store = cognee_store(tmp_path_factory)
    store.scoped("one").remember(incident("a", "service_crashed", REFUSED))
    assert store.scoped("two").recall(REFUSED) == [] and store.scoped("two").all() == []


def test_local_memory_survives_a_restart(tmp_path):
    LocalMemory(tmp_path / "m.sqlite").remember(incident("a", "service_crashed", REFUSED))
    assert LocalMemory(tmp_path / "m.sqlite").all()[0]["cause"] == "service_crashed"

