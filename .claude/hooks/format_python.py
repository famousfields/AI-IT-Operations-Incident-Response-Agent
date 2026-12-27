"""PostToolUse: ruff format + fix the edited backend Python file; report what ruff can't fix."""

import json
import os
import shutil
import subprocess
import sys

BACKEND = os.path.join(os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd()), "backend")


def find_ruff():
    for candidate in (
        os.path.join(BACKEND, ".venv", "Scripts", "ruff.exe"),
        os.path.join(BACKEND, ".venv", "bin", "ruff"),
    ):
        if os.path.exists(candidate):
            return candidate
    return shutil.which("ruff")


def main():
    event = json.load(sys.stdin)
    path = (event.get("tool_input") or {}).get("file_path") or ""
    if not path.endswith(".py"):
        return
    path = os.path.abspath(path)
    if not path.startswith(os.path.abspath(BACKEND) + os.sep):
        return
    ruff = find_ruff()
    if not ruff:
        return

    # argv lists, no shell: the repo path contains '&' and spaces.
    subprocess.run([ruff, "format", "--quiet", path], cwd=BACKEND, check=False)
    check = subprocess.run(
        [ruff, "check", "--fix", "--quiet", path],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode != 0:
        print(f"ruff found issues it could not fix:\n{check.stdout}{check.stderr}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
