"""Runs the checks, asks the agent to explain them, then checks the explanation."""
import asyncio
import logging
import os
import re

from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from .agent import ASK
from .checks import review

log = logging.getLogger("guardian")
APP = "guardian"
MAX_WORDS = 220  # the prompt asks for 150
TIMEOUT_S = float(os.getenv("AGENT_TIMEOUT_S", "45"))
ADDRESS = re.compile(r"\b(?:module\.[\w-]+(?:\[[^\]\s]+\])?\.)*(?:google|aws|azurerm|oci)_\w+\.[\w-]+(?:\[[^\]\s]+\])?")


def fallback(r: dict) -> str:
    if not r["findings"]:
        return f"Verdict: {r['verdict']}. {len(r['changes'])} change(s), no rule broken."
    return f"Verdict: {r['verdict']}.\n" + "\n".join(
        f"- {f['address']}: {f['detail']}. Safer option: {f['fix']}" for f in r["findings"])


def problem_with(text: str, r: dict) -> str | None:
    """An explanation is used only if it leads with the right verdict, stays short, is about
    this plan and covers every blocker."""
    if not text.strip():
        return "empty"
    if not re.match(rf"\W*verdict\W+{r['verdict'].replace('_', '[ _]')}\b", text, re.I):
        return "does not start with the verdict"
    if len(text.split()) > MAX_WORDS:
        return f"too long: {len(text.split())} words"
    invented = set(ADDRESS.findall(text)) - {c["address"] for c in r["changes"]}
    if invented:
        return f"unknown resources: {sorted(invented)}"
    missed = [f["address"] for f in r["findings"] if f["severity"] == "block" and f["address"] not in text]
    return f"blockers not mentioned: {missed}" if missed else None


class Reviewer:
    def __init__(self, agent):
        self.sessions = InMemorySessionService()
        self.runner = Runner(app_name=APP, agent=agent, session_service=self.sessions)

    async def review(self, plan: dict) -> dict:
        r = review(plan)
        try:
            text = await asyncio.wait_for(self._explain(r), TIMEOUT_S)
            problem = problem_with(text, r)
        except Exception as e:  # the verdict must survive any model or network error
            text, problem = "", type(e).__name__
        if problem:
            log.warning("explanation rejected: %s", problem)
        return {**r, "explanation": fallback(r) if problem else text,
                "explained_by": "rules" if problem else "agent"}

    async def _explain(self, r: dict) -> str:
        s = await self.sessions.create_session(app_name=APP, user_id="ci", state={"review": r})
        try:
            text = ""
            ask = types.Content(role="user", parts=[types.Part(text=ASK)])
            async for event in self.runner.run_async(user_id="ci", session_id=s.id, new_message=ask,
                                                     run_config=RunConfig(max_llm_calls=6)):
                if event.is_final_response() and event.content and event.content.parts:
                    text = "".join(p.text or "" for p in event.content.parts if not p.thought)
            return text
        finally:
            await self.sessions.delete_session(app_name=APP, user_id="ci", session_id=s.id)
