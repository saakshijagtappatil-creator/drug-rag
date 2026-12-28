"""Claude Code hook: asks a person before risky commands and blocks access to .env files.

It reads the tool call as JSON on stdin and prints a decision, or nothing when the normal
permission rules are enough. It catches mistakes, not a determined attacker: a script can still
do anything its user can. GitHub branch protection is the real guard for main.

It must run on the Python that ships with macOS, so keep it to the standard library and 3.9 syntax.
"""

import json
import shlex
import subprocess
import sys
from typing import List, Optional, Tuple

Decision = Tuple[str, str]  # ("ask" or "deny", reason)

SEPARATORS = set(";|&()<>\n")
WRAPPERS = {"sudo", "env", "command", "time", "nohup", "exec", "uv", "run", "uvx", "npx"}
SHELLS = {"bash", "sh", "zsh"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree"}
RISKY_MAKE_TARGETS = {
    "migrate": "This changes the database schema.",
    "migrate-undo": "This removes database tables and the data in them.",
    "load-full": "This starts the full data load.",
    "deploy": "This deploys the app.",
}
SCHEMA_WORDS = ("drop ", "alter ", "truncate ", "delete from", "create table")


def current_branch() -> str:
    result = subprocess.run(  # noqa: S603
        ["git", "branch", "--show-current"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return result.stdout.strip()


def is_env_file(token: str) -> bool:
    name = token.rsplit("/", 1)[-1].rsplit("=", 1)[-1].rsplit(":", 1)[-1]
    return name != ".env.example" and (name in (".env", ".env*") or name.startswith(".env."))


def split_commands(command: str) -> List[List[str]]:
    """Splits a shell line into simple commands, each a list of words."""
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    commands: List[List[str]] = [[]]
    for token in lexer:
        if token and set(token) <= SEPARATORS:
            # A redirect stays in the same command; its target is still checked as a word.
            if not set(token) <= set("<>&") or token in ("&", "&&"):
                commands.append([])
        else:
            commands[-1].append(token)
    return [words for words in commands if words]


def strip_wrappers(words: List[str]) -> List[str]:
    while words and (words[0] in WRAPPERS or ("=" in words[0] and words[0][0] != "-")):
        words = words[1:]
    return words


def check_git(args: List[str], branch: Optional[str]) -> Optional[Decision]:
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in GIT_OPTIONS_WITH_VALUE else args[1:]
    if not args or args[0] not in ("push", "merge"):
        return None
    on_main = (current_branch() if branch is None else branch) == "main"
    if args[0] == "merge":
        return ("ask", "This merges into main.") if on_main else None

    options = [arg for arg in args[1:] if arg.startswith("-")]
    refs = [arg for arg in args[1:] if not arg.startswith("-")][1:]
    if any(opt.startswith("--force") or opt in ("-f", "--mirror", "--all") for opt in options):
        return ("ask", "This push can overwrite or publish more than one branch.")
    targets = [ref.lstrip("+").rsplit(":", 1)[-1] for ref in refs]
    if any(target in ("main", "refs/heads/main") for target in targets):
        return ("ask", "This pushes to main.")
    if on_main and (not refs or "HEAD" in targets):
        return ("ask", "You are on main, so this pushes to main.")
    return None


def check_words(words: List[str], branch: Optional[str]) -> Optional[Decision]:
    if any(is_env_file(word) for word in words):
        return ("deny", ".env files hold secrets. Ask the person to make this change themselves.")

    words = strip_wrappers(words)
    if not words:
        return None
    program, args = words[0].rsplit("/", 1)[-1], words[1:]
    text = " ".join(args).lower()

    if program in SHELLS:
        for index, arg in enumerate(args[:-1]):
            if arg.startswith("-") and arg.endswith("c"):
                return check(args[index + 1], branch)
    if program == "git":
        return check_git(args, branch)
    if program == "gh" and (args[:2] == ["pr", "merge"] or "/merge" in text):
        return ("ask", "This merges a pull request.")
    if program == "alembic" and any(word in args for word in ("upgrade", "downgrade", "stamp")):
        return ("ask", "This changes the database schema.")
    if program == "psql" and any(word in text for word in SCHEMA_WORDS):
        return ("ask", "This changes the database schema or deletes data.")
    if program == "make":
        for arg in args:
            if arg in RISKY_MAKE_TARGETS:
                return ("ask", RISKY_MAKE_TARGETS[arg])
    if program in ("docker", "docker-compose"):
        removes_volumes = "down" in args and any(arg in ("-v", "--volumes") for arg in args)
        if removes_volumes or "volume rm" in text or "volume prune" in text:
            return ("ask", "This deletes the stored data.")
        if "psql" in args:
            return check_words(args[args.index("psql") :], branch)
    if program == "cloudflared":
        return ("ask", "This can make the app public.")
    return None


def check(command: str, branch: Optional[str] = None) -> Optional[Decision]:
    """Returns the strictest decision for a shell line, or None when nothing is risky."""
    try:
        commands = split_commands(command)
    except ValueError:
        # Not readable as shell words. Ask only if it names something this hook guards.
        guarded = (".env", "push", "merge", "alembic", "deploy", "cloudflared")
        if any(word in command for word in guarded):
            return ("ask", "This command could not be checked automatically.")
        return None
    decisions = [found for words in commands if (found := check_words(words, branch))]
    return min(decisions, key=lambda found: found[0] != "deny", default=None)


def main() -> None:
    try:
        decision = check(json.load(sys.stdin)["tool_input"]["command"])
    except Exception as error:  # If the check itself breaks, a person decides.
        decision = ("ask", f"The approval check failed ({type(error).__name__}).")
    if decision:
        output = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision[0],
            "permissionDecisionReason": decision[1],
        }
        print(json.dumps({"hookSpecificOutput": output}))


if __name__ == "__main__":
    main()
