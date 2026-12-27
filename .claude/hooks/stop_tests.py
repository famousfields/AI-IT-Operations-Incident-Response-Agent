"""Stop: when backend Python files have uncommitted changes, run the (fast, LLM-mocked) tests.
Exit 2 makes Claude keep working and fix the failure."""

import json
import os
import subprocess
import sys

ROOT = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
BACKEND = os.path.join(ROOT, "backend")


def git(*args):
    result = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return result.stdout.splitlines()


def main():
    event = json.load(sys.stdin)
    if event.get("stop_hook_active"):
        return
    changed = git("diff", "--name-only", "HEAD") + git("ls-files", "--others", "--exclude-standard")
    if not any(f.startswith("backend/") and f.endswith(".py") for f in changed):
        return

    python = os.path.join(BACKEND, ".venv", "Scripts", "python.exe")
    if not os.path.exists(python):
        python = os.path.join(BACKEND, ".venv", "bin", "python")
    if not os.path.exists(python):
        return
    result = subprocess.run(
        [python, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        tail = "\n".join((result.stdout + result.stderr).splitlines()[-40:])
        print(f"Backend tests are failing; fix them before finishing:\n{tail}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
