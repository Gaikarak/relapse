"""Every planted failure really breaks the shop, its fix really heals it, and its lookalike's fix does not."""

import contextlib
import sqlite3

import pytest

from relapse.agent import VERIFY_ORDERS
from relapse.investigators import ScriptedInvestigator
from relapse.shop.lab import CAUSES, FAULTS, Fix

pytestmark = pytest.mark.shop


def check(shop, healthy: bool, orders: int = 12) -> None:
    seen = shop.probe(orders)
    assert seen["healthy"] is healthy, seen


@pytest.mark.parametrize("fault_id", FAULTS)
def test_failure_is_real_and_only_the_right_fix_heals_it(shop, fault_id):
    shop.reset()
    check(shop, healthy=True)
    fault = shop.inject(fault_id, seed=7)
    shop.wait_until_broken()
    if fault.lookalike:
        with contextlib.suppress(ValueError):  # being refused outright is fine too
            shop.apply(FAULTS[fault.lookalike].fix)
        shop.probe(4)
        check(shop, healthy=False)
    shop.apply(fault.fix)
    shop.probe(4)
    check(shop, healthy=True)


def test_lookalikes_come_in_pairs_with_the_same_symptom():
    for f in FAULTS.values():
        if f.lookalike:
            twin = FAULTS[f.lookalike]
            assert twin.lookalike == f.id and twin.symptom == f.symptom and twin.cause != f.cause
    assert len({f.cause for f in FAULTS.values()}) == len(FAULTS) == len(CAUSES)


def test_checks_never_give_away_the_answer(shop):
    shop.reset()
    fault = shop.inject("bad-key", seed=3)
    shop.wait_until_broken()
    everything = str([shop.service_health(), shop.recent_changes(), shop.database_check(), *[shop.service_logs(s) for s in ("orders", "payments")],
                      shop.service_config("payments")])
    assert fault.cause not in everything and fault.id not in everything
    assert "live-7f3a" not in everything  # the bank key itself is hidden


def test_verification_is_long_enough_to_expose_a_restart_that_only_hides_a_leak(shop):
    shop.reset()
    shop.inject("slot-leak", seed=5)
    shop.wait_until_broken()
    shop.apply(Fix("restart_service", "payments"))
    check(shop, healthy=False, orders=VERIFY_ORDERS)


def test_unknown_fixes_are_refused(shop):
    for fix in (Fix("format_disk", "orders"), Fix("restore_config", "orders", "no_such_setting"), Fix("stop_job", "inventory")):
        with pytest.raises(ValueError):
            shop.apply(fix)


def test_a_fix_blocked_by_a_lock_is_refused_instead_of_crashing(shop):
    shop.reset()
    holder = sqlite3.connect(shop.runtime / "inventory.sqlite", isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(ValueError, match="locked"):
            shop.apply(Fix("rebuild_index", "inventory"))
    finally:
        holder.close()


def test_scripted_investigator_has_a_rule_for_every_cause():
    import inspect

    source = inspect.getsource(ScriptedInvestigator._decide)
    assert all(cause in source for cause in CAUSES)
