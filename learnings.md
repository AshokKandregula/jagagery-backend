# learnings.md — jagagery-backend (Slop Meter)

Every time **the founder corrects an agent**, or **a task or check fails for a
reason that had to be diagnosed**, add one row below before finishing the task.
The goal is that each row ends as an automatic check, so it never happens again.

- **Type:** `correction` (the founder had to correct, redo or reject work) or
  `failure` (a task, check or run failed and needed a diagnosis).
- **Status:** `check` = an automatic check now catches it · `rule` = written in
  `CLAUDE.md` or `impossible.md`, not checked automatically yet · `open` =
  nothing prevents it yet.
- Newest last. Never delete a row; update its status when a check lands.
- Something that cannot or must not be done goes in [`impossible.md`](impossible.md).

## Slop Meter

| Week (from Monday) | Corrections | Failures | Now `check` |
|--------------------|-------------|----------|-------------|
| 2026-11-30 | 0 | 1 | 1 |
| 2026-12-07 | 0 | 3 | 1 |
| 2026-12-21 | 0 | 6 | 2 |

## Log

| Date | Type | What happened | Root cause | Prevention | Status | Ref |
|------|------|---------------|------------|------------|--------|-----|
| 2026-12-06 | failure | CI red on the first scaffolding PR: ruff reported unrelated rules and pytest could not import `config` | Wider ruff defaults than intended; tests run locally with `python -m pytest`, which adds the repo to the path | `ruff.toml` rule selection, `pythonpath = .` in `pytest.ini`; CI runs the same commands | check | [backend#1](https://github.com/AshokKandregula/jagagery-backend/pull/1) |
| 2026-12-09 | failure | `manage.py flush` deleted the staff sign-up gate row; first-admin sign-up would have been refused | The row is created by a migration, and flush does not re-run migrations | `impossible.md`: after flush, run `migrate staff 0001` then `migrate` | rule | — |
| 2026-12-10 | failure | Tests with fixed 2027 expiry dates would have turned `main` red on 2027-01-02 | Hard-coded future dates in fixtures | Dates built from `timezone.localdate()` (rule in `CLAUDE.md`); found by running the suite with the clock moved to 2027 | rule | [backend#10](https://github.com/AshokKandregula/jagagery-backend/pull/10) |
| 2026-12-10 | failure | The new contract CI check failed: the schema came out different on Windows and Linux | drf-spectacular guessed the URL prefix with `os.path.commonpath`, which differs by OS | `SCHEMA_PATH_PREFIX` pinned; CI fails on a stale contract | check | [backend#9](https://github.com/AshokKandregula/jagagery-backend/pull/9) |
| 2026-12-22 | failure | Running the suite on PostgreSQL showed that changing a stock row in the staff API fails there: "FOR UPDATE cannot be applied to the nullable side of an outer join" (`StaffInventoryViewSet.update`), on `main` too | SQLite ignores `select_for_update()`, so no test in CI could see a lock query PostgreSQL refuses | `tests/test_stock_on_postgres.py` runs the staff stock tests on PostgreSQL in CI. The rest of the suite still runs on SQLite only (backend standard P8) | check | [backend#20](https://github.com/AshokKandregula/jagagery-backend/pull/20) |
| 2026-12-23 | failure | CI red on a one-line docstring change: "API contract (openapi-schema.yml) is up to date" failed | drf-spectacular publishes a view method's docstring as the endpoint's description | Put notes for developers in a `#` comment, not in a view docstring; the contract check in CI catches it | check | [backend#20](https://github.com/AshokKandregula/jagagery-backend/pull/20) |
| 2026-12-24 | failure | The app could not load the shop while a lot was open: the server sent lot weights and moisture as numbers, the contract says text | A dict of raw `Decimal` values was returned; `CurrentLotSerializer` only described it. The tests read `response.data`, where a `Decimal` still looks right | The `current_lot` tests compare `response.json()`, what a client receives. BE-54 is the rule; nothing checks it for other answers yet: the certificate and the staff lot record still send numbers | rule | [backend#24](https://github.com/AshokKandregula/jagagery-backend/pull/24) |
| 2026-12-24 | failure | `makemigrations` asked the same question for ever | A rename together with another change to the field is not seen as a rename, and `yes` answers the next question wrongly | Rename first, change the field in a second migration | rule | [backend#28](https://github.com/AshokKandregula/jagagery-backend/pull/28) |
| 2026-12-24 | failure | A filter that checkout locks was refused by PostgreSQL | `select_for_update()` must not join a row that may be missing; SQLite does not notice | Use a subquery for the filter, and run it on PostgreSQL | rule | [backend#30](https://github.com/AshokKandregula/jagagery-backend/pull/30) |
| 2026-12-24 | failure | A lock test failed for every deliberate break and looked as if it caught them | It read `pg_stat_activity` inside a transaction and saw the same picture for ever | Run the unbroken code through the mutation script first | rule | [backend#32](https://github.com/AshokKandregula/jagagery-backend/pull/32) |
