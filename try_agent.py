"""Watch the agent work: python try_agent.py [plan.json]

Prints each tool call, the model's own words, and whether they passed the check."""
import asyncio
import json
import os
import sys

from google.adk.agents.run_config import RunConfig
from google.adk.runners import InMemoryRunner
from google.genai import types

from guardian.agent import ASK, build_agent
from guardian.checks import review
from guardian.service import fallback, problem_with


async def main(path):
    with open(path) as f:
        r = review(json.load(f))
    print(f"Model:   {os.getenv('MODEL', 'gemini-3.5-flash')}\nVerdict: {r['verdict']} (decided by the rules)\n")
    runner = InMemoryRunner(agent=build_agent(), app_name="try")
    s = await runner.session_service.create_session(app_name="try", user_id="me", state={"review": r})
    ask = types.Content(role="user", parts=[types.Part(text=ASK)])
    text, tools = "", 0
    async for e in runner.run_async(user_id="me", session_id=s.id, new_message=ask,
                                    run_config=RunConfig(max_llm_calls=6)):
        for call in e.get_function_calls():
            tools += 1
            print(f"[agent calls tool] {call.name}({dict(call.args or {})})")
        for res in e.get_function_responses():
            print(f"[tool returns]     {json.dumps(res.response)[:160]}")
        if e.is_final_response() and e.content and e.content.parts:
            text = "".join(p.text or "" for p in e.content.parts if not p.thought)
    print(f"\n[agent says]\n{text}\n")
    problem = problem_with(text, r)
    if problem:
        print(f"CHECK FAILED: {problem}. \nThe service would show this instead:\n\n{fallback(r)}")
    elif not tools:
        print("CHECK FAILED: the agent never called a tool.")
    else:
        print("AGENT WORKS: it used its tools, and its explanation passed every check.")
    return 1 if problem or not tools else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "examples/risky_plan.json")))
