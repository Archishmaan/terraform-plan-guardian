from fastapi import FastAPI, HTTPException

from guardian.agent import root_agent
from guardian.service import Reviewer

app = FastAPI(title="Terraform Plan Guardian")
reviewer = Reviewer(root_agent)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/review")
async def review(plan: dict):
    """Body: the output of `terraform show -json tfplan`."""
    try:
        return await reviewer.review(plan)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise HTTPException(422, f"Not a readable Terraform plan: {e}")
