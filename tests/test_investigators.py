import json
from types import SimpleNamespace as NS

import pytest

from relapse.investigators import LLMInvestigator, ScriptedInvestigator, from_env
from relapse.tools import TOOLS, openai_tools

PAST = {"symptom_text": "calls time out", "cause": "bank_degraded", "service": "payments", "explanation": "Slow bank.", "fix_text": "Use the backup",
        "checks": [{"tool": "bank_check", "args": {}}], "similarity": 1.0, "id": "secret-internal-id"}
STATE = {"symptom": {"statuses": {"504": 12}, "p95_ms": 900}, "evidence": [], "recalled": [], "attempts": []}


class Client:
    def __init__(self, name="service_logs", arguments='{"service": "orders", "why": "See errors"}', calls=True):
        self.sent = None
        call = NS(function=NS(name=name, arguments=arguments))
        self.reply = NS(usage=NS(prompt_tokens=1000, completion_tokens=100), choices=[NS(message=NS(tool_calls=[call] if calls else None))])
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kwargs):
        self.sent = kwargs
        return self.reply


def test_model_reply_becomes_a_move_with_its_cost(monkeypatch):
    monkeypatch.setenv("LLM_PRICE_IN_PER_M", "2")
    monkeypatch.setenv("LLM_PRICE_OUT_PER_M", "10")
    move = LLMInvestigator("m", "k", client=Client()).next_move(STATE)
    assert (move.tool, move.args, move.why) == ("service_logs", {"service": "orders"}, "See errors")
    assert move.usage["cost_usd"] == pytest.approx(0.003)


@pytest.mark.parametrize("client", [Client(arguments="{not json"), Client(arguments="[]"), Client(calls=False)])
def test_a_garbled_reply_still_counts_its_tokens(client):
    move = LLMInvestigator("m", "k", client=client).next_move(STATE)
    assert move.tool not in TOOLS and move.usage["tokens_in"] == 1000


def test_conversation_is_rebuilt_from_evidence():
    evidence = [{"id": "E1", "tool": "bank_check", "args": {}, "why": "Is it slow?", "result": {"primary": {"ms": 1900}}}]
    client = Client()
    LLMInvestigator("m", "k", client=client).next_move({**STATE, "evidence": evidence, "recalled": [PAST]})
    system, brief, call, result = client.sent["messages"]
    assert json.loads(brief["content"])["similar_past_incidents"][0]["cause"] == "bank_degraded"
    assert "secret-internal-id" not in brief["content"]
    assert call["tool_calls"][0]["id"] == result["tool_call_id"]
    assert json.loads(result["content"]) == {"id": "E1", "result": {"primary": {"ms": 1900}}}


def test_every_tool_offered_to_the_model_only_reads():
    names = {t["function"]["name"] for t in openai_tools()}
    assert names == {*TOOLS, "submit_diagnosis"}


def test_scripted_investigator_tries_what_settled_a_similar_incident_first():
    move = ScriptedInvestigator().next_move({**STATE, "recalled": [PAST]})
    assert move.tool == "bank_check"
    assert ScriptedInvestigator().next_move(STATE).tool == "service_health"


def test_model_is_used_only_when_configured(monkeypatch):
    for name in ("LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert from_env().name == "scripted"
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    assert from_env().name == "scripted"
    monkeypatch.setenv("LLM_MODEL", "some-model")
    assert from_env().name == "some-model"
