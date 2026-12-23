# impossible.md — jagagery-backend

Things an agent **cannot do** here, or **must never attempt**. Read this before
starting a task. When you hit a new one, add it here and log the event in
[`learnings.md`](learnings.md).

## Accounts and data

- Do not create staff or admin accounts from the shell: the permission check blocks it. The founder signs up in the admin console or runs `createsuperuser`.
- `python manage.py flush` alone breaks first-admin sign-up (the gate row comes from a migration). After a flush run `python manage.py migrate staff 0001` and then `python manage.py migrate`. Confirm any flush with the founder first.
- Never print or read out `.env` values.

## Database and money

- The Django suite cannot run on the local Postgres: the dev user cannot create databases. `manage.py test` switches to in-memory SQLite because `test` is in the command line. A test that needs real PostgreSQL (row locks) goes in `tests/`: it always runs where `CI` is set (GitHub, the local CI) and is skipped in a plain `pytest` on a PC (founder's decision, 2026-12-23). See `tests/test_stock_on_postgres.py`.
- Never convert existing money fields or add a money field without the founder's decision.
- Never edit a migration that has been merged.

## Contract

- Do not let drf-spectacular guess the URL prefix: `SCHEMA_PATH_PREFIX` stays pinned, or the schema differs between Windows and Linux.

## Windows shell traps

- In Git Bash call `npm.cmd` / `npx.cmd`; plain `npm` is not found.
- `npx` with a quoted argument (`-t "two words"`) breaks in Git Bash: run it from PowerShell.
- `grep -P` is not supported here; use `grep -E` or the search tool.

## Protected code

- Never add the `protected-code-ok` label to a pull request, and never take a path out of `.github/protected-paths`: only the founder approves protected code. CI (`.github/protected_paths.py`) fails a PR that changes protected code or anything in `.github/` until the founder adds that label.
