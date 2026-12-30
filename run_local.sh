#!/usr/bin/env bash
# One command to try the agent on a local Ollama model. No key, no cloud account.
# Usage: bash run_local.sh [model]
set -euo pipefail
cd "$(dirname "$0")"
export OLLAMA_API_BASE="${OLLAMA_API_BASE:-http://127.0.0.1:11434}"
export LITELLM_LOCAL_MODEL_COST_MAP=True  # do not fetch a price list; local models are free
say() { printf '\n==> %s\n' "$*"; }
up() { curl -fsS -m 3 "$OLLAMA_API_BASE/api/tags" >/dev/null 2>&1; }

PY=""
for p in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then PY="$p"; break; fi
done
[ -n "$PY" ] || { echo "Python 3.10 or newer is needed: brew install python@3.13"; exit 1; }
command -v ollama >/dev/null || { echo "Ollama is not installed: get it from https://ollama.com/download"; exit 1; }

if ! up; then
  say "Starting Ollama (log: ollama.log)"
  nohup ollama serve >ollama.log 2>&1 &
  for _ in $(seq 30); do up && break; sleep 1; done
  up || { echo "Ollama did not start. See ollama.log"; exit 1; }
fi

MODEL_NAME="${1:-}"
if [ -z "$MODEL_NAME" ]; then
  # Use a model that is already here if it can call tools. Coder models are poor at it.
  for m in $(ollama list | awk 'NR>1 {print $1}' | grep -v coder || true); do
    if ollama show "$m" 2>/dev/null | grep -qw tools; then MODEL_NAME="$m"; break; fi
  done
fi
MODEL_NAME="${MODEL_NAME:-llama3.1}"
if ! ollama show "$MODEL_NAME" >/dev/null 2>&1; then
  say "Downloading $MODEL_NAME (several GB, once only)"
  ollama pull "$MODEL_NAME"
fi

say "Installing Python packages"
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/python -m pip install -q -r requirements-local.txt

say "Running the tests"
.venv/bin/python -m pytest -q

say "Running the agent with $MODEL_NAME (the first run can take a few minutes)"
MODEL="ollama_chat/$MODEL_NAME" .venv/bin/python try_agent.py
