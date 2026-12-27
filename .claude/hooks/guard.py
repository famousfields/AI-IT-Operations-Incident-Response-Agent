"""PreToolUse guard: block touching secrets/databases and destructive git. Exit 2 = block."""

import json
import re
import sys

ENV_FILE = re.compile(r"(?<![\w])\.env(?!\.example)(?![\w-])")
DESTRUCTIVE = [
    (re.compile(r"\bgit\s+push\b.*\s(--force(-with-lease)?|-f)\b"), "force-push"),
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "git reset --hard"),
    (re.compile(r"\bgit\s+clean\s+-\w*f"), "git clean -f"),
]


def block(reason):
    print(f"Blocked by .claude/hooks/guard.py: {reason}", file=sys.stderr)
    sys.exit(2)


def main():
    event = json.load(sys.stdin)
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}

    path = (tool_input.get("file_path") or tool_input.get("notebook_path") or "").replace("\\", "/")
    if path:
        name = path.rsplit("/", 1)[-1]
        if ENV_FILE.search("/" + name):
            block(f"{name} holds secrets; ask the user to change it instead.")
        if tool != "Read" and name.endswith(".db"):
            block("database files are not edited directly; delete them to reset the schema.")

    command = tool_input.get("command") or ""
    if command:
        if ENV_FILE.search(command):
            block("shell commands must not read or write .env files (secrets).")
        for pattern, label in DESTRUCTIVE:
            if pattern.search(command):
                block(f"{label} is not allowed from Claude; run it yourself if you really mean it.")


if __name__ == "__main__":
    main()
