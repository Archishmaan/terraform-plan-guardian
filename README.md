# Terraform Plan Guardian

Reviews a Terraform plan before `apply`. Plain Python rules decide the verdict (`pass`, `needs_approval` or
`block`). An agent built with Google's Agent Development Kit (ADK) explains it to the engineer. It runs as a
private service on Cloud Run.

```mermaid
flowchart LR
  plan[terraform show -json] --> api[FastAPI<br/>on Cloud Run]
  api --> rules[Rules in Python<br/>decide the verdict]
  rules --> state[ADK session state<br/>no attribute values]
  state --> agent[ADK agent + 2 tools<br/>Gemini explains]
  agent --> check{Explanation<br/>checked}
  check -- ok --> out[Verdict + explanation]
  check -- made up or incomplete --> fb[Rule text instead] --> out
```

## What it checks

| Rule | Result |
|---|---|
| A database, bucket or disk would be destroyed or replaced | block |
| Ingress open to `0.0.0.0/0` or `::/0` | block |
| IAM access for `allUsers` or `allAuthenticatedUsers` | block |
| Any other resource is destroyed or replaced | needs approval |
| An owner or editor role is granted | needs approval |
| The source range is only known after apply | needs approval |

It covers common Google Cloud and AWS resource types, listed in [guardian/checks.py](guardian/checks.py).

## Run the tests

They use a scripted model, so they need no API key.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

## Run it locally with Ollama

Free, with no key and no cloud account. The model must support tools.

```bash
bash run_local.sh
```

It finds or downloads a model, installs the packages, runs the tests, then runs `try_agent.py`.
To choose the model: `bash run_local.sh llama3.1`.

`try_agent.py` prints each tool call, what the model wrote, and whether it passed the check. Small models may fail
the check at times; the service then returns the rule text.

## Run it locally with Gemini

```bash
export GOOGLE_API_KEY=your-key
uvicorn main:app --port 8080
```

```bash
curl -s localhost:8080/review -H 'Content-Type: application/json' -d @examples/risky_plan.json
```

## Deploy to Cloud Run

You need a Google Cloud project with billing, and `gcloud auth login`.

```bash
PROJECT_ID=your-project ./deploy.sh
```

The script creates a service account that can only call models, deploys a private service, and sends the risky
example as a smoke test. Look for `"explained_by":"agent"`: `"rules"` means the model call failed. If the source build fails on permissions, grant `roles/run.builder` to the build
service account. To remove the service: `gcloud run services delete terraform-plan-guardian`.

## Review your own plan

```bash
terraform plan -out tfplan && terraform show -json tfplan > plan.json
```

Then post `plan.json` to `/review`. Plan files can contain secrets, so do not commit them.

## Design decisions

| Decision | Why | Cost |
|---|---|---|
| Code decides, the model explains | A model can be talked round, and its answers vary | New risks need new rules |
| The model gets attribute names, never values | Plans can hold passwords in plain text | It cannot comment on a specific value |
| Each explanation is checked against the plan | Stops made-up resources, missed blockers, wrong verdicts and rambling | Some usable explanations are thrown away |
| The rules supply each safer option | A small model left them out when asked to think of them | The advice is general |
| If the model fails, the verdict is still returned | A CI gate should not depend on a model | The text is plainer |
| Sessions in memory, deleted after each review | Reviews are independent, so any instance can serve any request | No follow-up questions |

## Limits

- It sees one plan, not the live cloud or code outside it.
- It is a small rule set, not a replacement for OPA, Checkov or a human reviewer.
- It checks which resources the explanation names, not whether every sentence is right.
