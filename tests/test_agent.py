"""The workflow rules: nothing is fixed without approval, nothing is remembered without recovery."""

import pytest
from conftest import FakeLab
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from relapse.agent import MAX_CHECKS, build_graph, check_diagnosis
from relapse.investigators import Move
from relapse.memory import LocalMemory
from relapse.tools import BadRequest

SYMPTOM = {"statuses": {"502": 12}, "p95_ms": 90, "success_rate": 0.0, "healthy": False}
RESTART = ("restart_service", "payments", None)


def diagnosis(action="restart_service", cause="service_crashed", evidence=("E1",)):
    return Move("submit_diagnosis", {"cause": cause, "service": "payments", "explanation": "It is down.", "evidence": list(evidence),
                                     "fix": {"action": action, "service": "payments"}})


class Plays:
    """An investigator that makes the given moves in order."""

    name = "plays"

    def __init__(self, *moves):
        self.moves, self.seen = list(moves), []

    def next_move(self, state):
        self.seen.append(state)
        return self.moves.pop(0)


HEALTH = Move("service_health", {}, "Is anything down?", {"calls": 1, "tokens_in": 100, "tokens_out": 10, "cost_usd": 0.001})


def begin(lab, investigator, memory=None):
    graph = build_graph(lab, investigator, memory, InMemorySaver())
    config = {"recursion_limit": 80, "configurable": {"thread_id": "t"}}
    return graph, config, graph.invoke({"id": "i1", "symptom": SYMPTOM}, config)


def answer(graph, config, **decision):
    return graph.invoke(Command(resume={"by": "test", **decision}), config)


def test_waits_for_a_person_before_touching_anything():
    lab = FakeLab(RESTART)
    _, _, out = begin(lab, Plays(HEALTH, diagnosis()))
    assert out["__interrupt__"] and out["status"] == "awaiting_approval"
    assert lab.applied == []


def test_approved_fix_is_applied_verified_and_remembered():
    lab, memory = FakeLab(RESTART), LocalMemory()
    graph, config, _ = begin(lab, Plays(HEALTH, diagnosis()), memory)
    out = answer(graph, config, approved=True)
    assert out["status"] == "resolved" and lab.applied == [RESTART]
    [case] = memory.all()
    assert case["cause"] == "service_crashed" and case["checks"] == [{"tool": "service_health", "args": {}}]
    assert case["tokens"] == 110


@pytest.mark.parametrize("decision", [{"approved": False}, {"approved": "true"}, {"approved": 1}, {}])
def test_only_an_explicit_yes_counts(decision):
    lab = FakeLab(RESTART)
    graph, config, _ = begin(lab, Plays(HEALTH, diagnosis(), diagnosis()))
    out = answer(graph, config, **decision)
    assert lab.applied == [] and out["__interrupt__"]  # it went back to work and asked again


def test_a_rejection_reaches_the_investigator_with_its_reason():
    brain = Plays(HEALTH, diagnosis(), diagnosis())
    graph, config, _ = begin(FakeLab(RESTART), brain)
    answer(graph, config, approved=False, reason="Payments was stopped on purpose")
    assert brain.seen[-1]["evidence"][-1]["result"] == {"rejected_by_person": "Payments was stopped on purpose"}


def test_a_fix_that_fails_is_not_remembered_and_a_second_one_needs_new_approval():
    lab, memory = FakeLab(RESTART), LocalMemory()
    graph, config, _ = begin(lab, Plays(HEALTH, diagnosis("failover_bank", "bank_degraded"), diagnosis()), memory)
    out = answer(graph, config, approved=True)
    assert out["__interrupt__"] and memory.all() == []
    out = answer(graph, config, approved=True)
    assert out["status"] == "resolved" and [c["cause"] for c in memory.all()] == ["service_crashed"]


def test_stops_after_two_failed_fixes():
    graph, config, _ = begin(FakeLab(None), Plays(HEALTH, diagnosis("failover_bank", "bank_degraded"), diagnosis()))
    answer(graph, config, approved=True)
    assert answer(graph, config, approved=True)["status"] == "unresolved"


def test_stops_at_the_check_limit():
    _, _, out = begin(FakeLab(), Plays(*[HEALTH] * (MAX_CHECKS + 5)))
    assert out["status"] == "unresolved" and len(out["evidence"]) == MAX_CHECKS


def test_a_bad_request_is_answered_not_raised():
    brain = Plays(Move("delete_database", {}), Move("service_logs", {"service": "../etc"}), diagnosis(evidence=["E9"]), HEALTH, diagnosis(evidence=["E4"]))
    _, _, out = begin(FakeLab(RESTART), brain)
    assert ["error" in e["result"] for e in out["evidence"]] == [True, True, True, False, False]
    assert out["status"] == "awaiting_approval"


@pytest.mark.parametrize("change", [{"cause": "gremlins"}, {"service": "bank"}, {"evidence": []}, {"evidence": ["E2"]}, {"fix": None},
                                    {"fix": {"action": "drop_table", "service": "orders"}}, {"fix": {"action": "restore_config", "service": "orders"}}])
def test_malformed_diagnoses_are_refused(change):
    good = diagnosis().args
    ran = [{"id": "E1", "tool": "service_health", "result": {}}, {"id": "E2", "tool": "service_logs", "result": {"error": "no"}}]
    assert check_diagnosis(good, ran)["cause"] == "service_crashed"
    with pytest.raises(BadRequest):
        check_diagnosis({**good, **change}, ran)
