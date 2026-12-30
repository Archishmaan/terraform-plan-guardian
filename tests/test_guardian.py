import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

import main
from guardian.agent import build_agent
from guardian.checks import review
from guardian.service import Reviewer

EX = Path(__file__).parent.parent / "examples"
RISKY, SAFE = (json.loads((EX / f"{n}_plan.json").read_text()) for n in ("risky", "safe"))
GOOD = ("Verdict: block. google_sql_database_instance.orders would be destroyed. "
        "google_compute_firewall.ssh is open to the internet.")


class ScriptedLlm(BaseLlm):
    """Stands in for Gemini: calls get_findings, then says `answer`. Records what it was sent."""
    model: str = "scripted"
    answer: str = ""
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.seen.append(llm_request.model_dump_json())
        if self.answer == "ERROR":
            raise RuntimeError("model down")
        called = any(p.function_response for c in llm_request.contents for p in c.parts)
        part = types.Part(text=self.answer) if called else types.Part(
            function_call=types.FunctionCall(name="get_findings", args={}))
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def run(answer, plan=RISKY):
    llm = ScriptedLlm(answer=answer, seen=[])
    return asyncio.run(Reviewer(build_agent(llm)).review(plan)), llm


def change(kind, actions=("create",), after=None, unknown=None):
    return {"format_version": "1.2", "resource_changes": [{"address": f"{kind}.x", "type": kind, "change": {
        "actions": list(actions), "before": None, "after": after or {}, "after_unknown": unknown or {}}}]}


ALLOW = [{"protocol": "tcp"}]


@pytest.mark.parametrize("plan,expected", [
    (SAFE, "pass"),
    (RISKY, "block"),
    (change("google_sql_database_instance", ["delete"]), "block"),
    (change("google_compute_instance", ["delete"]), "needs_approval"),
    (change("google_compute_firewall", after={"allow": ALLOW, "source_ranges": ["10.0.0.0/8"]}), "pass"),
    (change("google_compute_firewall", after={"deny": ALLOW, "source_ranges": ["0.0.0.0/0"]}), "pass"),
    (change("google_compute_firewall", after={"allow": ALLOW}, unknown={"source_ranges": True}), "needs_approval"),
    (change("aws_security_group", after={"ingress": [{"cidr_blocks": ["0.0.0.0/0"]}]}), "block"),
    (change("aws_security_group_rule", after={"type": "egress", "cidr_blocks": ["0.0.0.0/0"]}), "pass"),
    (change("google_cloud_run_v2_service_iam_member", after={"member": "allUsers", "role": "roles/run.invoker"}), "block"),
    (change("google_project_iam_member", after={"member": "user:a@b.c", "role": "roles/editor"}), "needs_approval"),
    (change("google_sql_database_instance", ["no-op"]), "pass"),
])
def test_verdict(plan, expected):
    assert review(plan)["verdict"] == expected


def test_agent_explains_through_its_tool():
    r, llm = run(GOOD)
    assert (r["verdict"], r["explained_by"], r["explanation"]) == ("block", "agent", GOOD)
    assert len(llm.seen) == 2


def test_attribute_values_never_reach_the_model():
    _, llm = run(GOOD)
    assert "google_sql_database_instance.orders" in llm.seen[-1]
    assert "not-a-real-secret" not in "".join(llm.seen)


# Shortened from a real llama3.1 run: right addresses, but it describes the job instead of doing it.
RAMBLING = ("The review is performed by a tool called plan_guardian. The tool calls the get_findings function. "
            "In this case, the review includes google_sql_database_instance.orders and "
            "google_compute_firewall.ssh. The safer option is not provided.")


@pytest.mark.parametrize("answer", [
    RAMBLING,
    GOOD + " word" * 250,
    GOOD.replace("block", "pass"),
    GOOD + " Also check google_storage_bucket.invented.",  # made-up resource
    "Looks fine, verdict pass.",                           # hides the blockers
    "",
    "ERROR",
])
def test_bad_explanations_fall_back_to_the_rules(answer):
    r, _ = run(answer)
    assert (r["verdict"], r["explained_by"]) == ("block", "rules")
    assert "google_compute_firewall.ssh" in r["explanation"] and "Safer option" in r["explanation"]


def test_api(monkeypatch):
    monkeypatch.setattr(main, "reviewer", Reviewer(build_agent(ScriptedLlm(answer=GOOD, seen=[]))))
    c = TestClient(main.app)
    assert c.post("/review", json=RISKY).json()["verdict"] == "block"
    assert c.post("/review", json={"hello": 1}).status_code == 422
    assert c.get("/health").json() == {"status": "ok"}
