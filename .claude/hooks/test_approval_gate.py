import json
import subprocess
import sys
from pathlib import Path

import approval_gate
import pytest

HOOK = Path(approval_gate.__file__)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 3 --squash",
        "gh api -X PUT repos/me/app/pulls/3/merge",
        "git push origin main",
        "git push origin HEAD:main",
        "git push origin +feature:refs/heads/main",
        "git -C . push --force origin feature",
        "npm test && git push origin main",
        "bash -c 'git push origin main'",
        "uv run alembic upgrade head",
        "psql -c 'DROP TABLE labels'",
        "docker compose exec postgres psql -c 'drop table labels'",
        "make migrate-undo",
        "make load-full",
        "make deploy",
        "docker compose down -v",
        "cloudflared tunnel run",
        "git push origin 'unclosed",
    ],
)
def test_asks_before_risky_commands(command: str) -> None:
    decision = approval_gate.check(command, branch="feature")

    assert decision is not None
    assert decision[0] == "ask"


@pytest.mark.parametrize("command", ["git push", "git push -u origin HEAD", "git merge feature"])
def test_asks_on_main_only(command: str) -> None:
    on_main = approval_gate.check(command, branch="main")

    assert on_main is not None
    assert on_main[0] == "ask"
    assert approval_gate.check(command, branch="feature") is None


@pytest.mark.parametrize(
    "command",
    [
        "cat .env",
        "cat ./backend/.env.local",
        "source .env",
        "wc -l < .env",
        "cp .env.example .env",
        "echo KEY=1 >> .env",
        "docker compose --env-file=.env up",
        "sh -c 'cat .env'",
        "git push origin main; cat .env",
        "cat .env*",
        "git show HEAD:.env",
    ],
)
def test_blocks_env_files(command: str) -> None:
    decision = approval_gate.check(command, branch="feature")

    assert decision is not None
    assert decision[0] == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "git push -u origin phase-1-data",
        "git commit -m 'Merge docs, push to main later, ignore .env'",
        "git merge-base main HEAD",
        "cat .env.example",
        "node -e 'console.log(process.env.HOME)'",
        "docker compose up -d",
        "docker compose down",
        "alembic history",
        "make check",
        "npm test 2>&1 | tail -5",
    ],
)
def test_stays_out_of_the_way_otherwise(command: str) -> None:
    assert approval_gate.check(command, branch="feature") is None


def run_hook(stdin: str) -> str:
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, check=True
    )
    return result.stdout


def test_hook_prints_the_decision_claude_code_expects() -> None:
    call = {"tool_name": "Bash", "tool_input": {"command": "make deploy"}}

    output = json.loads(run_hook(json.dumps(call)))["hookSpecificOutput"]

    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "ask"
    assert output["permissionDecisionReason"]


def test_hook_is_silent_for_safe_commands() -> None:
    assert run_hook(json.dumps({"tool_input": {"command": "ls"}})) == ""


def test_hook_asks_when_its_input_is_broken() -> None:
    output = json.loads(run_hook("not json"))["hookSpecificOutput"]

    assert output["permissionDecision"] == "ask"
