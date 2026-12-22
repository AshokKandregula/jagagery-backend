#!/usr/bin/env python3
"""Fail a pull request that changes protected code unless the founder approved it.

Protected code is touched only when the task names it (hub CLAUDE.md). Claude
Code's guard asks before an agent edits it; this check holds the same line on
GitHub, for any author and any tool. The paths are in .github/protected-paths:
this repo's "protected" list in the hub's .claude/hooks/rules.json (which
includes .github/*). The founder approves by adding the label protected-code-ok
after reviewing the pull request; agents never add it.

The protected-code workflow runs this file and its list as they are on main
(pull_request_target), so a pull request cannot loosen its own check, and it
only reads the pull request's file names: it never runs the pull request's code.

  protected_paths.py <base> <head> <labels-json>   compare head with its merge base
  protected_paths.py --self-test                   run this file's own tests
"""
import fnmatch
import json
import subprocess
import sys
import tempfile
from pathlib import Path

LABEL = "protected-code-ok"
LIST = Path(__file__).with_name("protected-paths")


def patterns(text):
    """The non-empty, non-comment lines of a protected-paths file."""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def protected(files, pats):
    """The files a pattern matches, as the hub's kit.matches does: case-insensitive,
    '*' crosses folders, and a pattern without a slash also matches the file name."""
    hits = []
    for path in files:
        rel = path.lower()
        name = rel.rsplit("/", 1)[-1]
        for pattern in pats:
            low = pattern.lower()
            if fnmatch.fnmatchcase(rel, low) or ("/" not in low and fnmatch.fnmatchcase(name, low)):
                hits.append(path)
                break
    return hits


def verdict(files, pats, labels):
    """(exit code, message) for a pull request changing these files with these labels."""
    if not isinstance(labels, list):
        raise ValueError(f"labels must be a JSON list of names, not {labels!r}")
    hits = protected(files, pats)
    listed = "\n  ".join(hits)
    if not hits:
        return 0, "No protected code changes."
    if LABEL in labels:
        return 0, (f"Protected code changes, approved with the '{LABEL}' label:\n  {listed}\n"
                   "The label approves what the founder reviewed: remove it when later pushes change these files.")
    return 1, (f"Protected code changes without the founder's approval:\n  {listed}\n"
               f"Only the founder adds the label '{LABEL}', after reviewing these files; the check then runs again.")


def changed(base, head, cwd=None):
    """Every path the pull request adds, changes or removes since its merge base. A rename counts as both
    names, and names come NUL-separated so git never quotes one (a quoted name would match no pattern)."""
    out = subprocess.run(["git", "diff", "-z", "--name-only", "--no-renames", f"{base}...{head}"],
                         check=True, capture_output=True, cwd=cwd).stdout
    return [name for name in out.decode("utf-8", "surrogateescape").split("\0") if name]


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _changed_case():
    """changed() on a throwaway repo: a rename, a delete, an edit and a name git would quote."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.email", "check@example.invalid")
        _git(repo, "config", "user.name", "Check")
        _git(repo, "config", "commit.gpgsign", "false")
        for name in ("payments/old.py", "payments/gone.py", "docs/a.md"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(name, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "base")
        _git(repo, "switch", "-qc", "pr")
        _git(repo, "mv", "payments/old.py", "docs/moved.py")
        _git(repo, "rm", "-q", "payments/gone.py")
        (repo / "docs/a.md").write_text("edited", encoding="utf-8")
        (repo / "payments").mkdir(exist_ok=True)  # git removed the folder with its last file
        (repo / "payments/caf\u00e9.py").write_text("new", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "pr")
        return sorted(changed("main", "pr", cwd=repo))


def self_test():
    pats = patterns("# comment\npayments/*\norders/views.py\n\nREADME.md\n")
    cases = [
        (["docs/notes.md"], [], 0),
        (["payments/stripe/client.py"], [], 1),
        (["Payments/Client.py"], [], 1),               # case-insensitive, like the hub's guard
        (["orders/views.py"], [], 1),
        (["orders/viewsets.py"], [], 0),
        (["sub/README.md"], [], 1),                    # a pattern without a slash matches the file name
        (["docs/a.md", "orders/views.py"], [], 1),      # one protected file is enough
        (["payments/client.py"], ["bug", LABEL], 0),
        (["payments/client.py"], [LABEL + "-not"], 1),  # only the exact label approves
    ]
    failures = [(files, labels, want, verdict(files, pats, labels)[0])
                for files, labels, want in cases if verdict(files, pats, labels)[0] != want]
    checks = len(cases) + 4
    try:
        verdict(["payments/client.py"], pats, "protected-code-ok-not")
        failures.append(("labels as a string", "must be refused, not substring-matched", "error", "accepted"))
    except ValueError:
        pass
    want = sorted(["docs/a.md", "docs/moved.py", "payments/caf\u00e9.py", "payments/gone.py", "payments/old.py"])
    got = _changed_case()
    if got != want:
        failures.append(("changed()", "rename, delete, edit, quoted name", want, got))
    real = patterns(LIST.read_text(encoding="utf-8"))
    if ".github/*" not in real:
        failures.append(("the real list", "must protect .github/*", True, False))
    if len(real) < 2:
        failures.append(("the real list", "names no protected code", True, False))
    for failure in failures:
        print("self-test failed:", failure)
    print(f"self-test: {checks - len(failures)} of {checks} pass")
    return 1 if failures else 0


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if len(argv) != 3:
        print(__doc__)
        return 2
    base, head, labels = argv
    code, message = verdict(changed(base, head), patterns(LIST.read_text(encoding="utf-8")), json.loads(labels))
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
