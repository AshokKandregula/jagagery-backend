# Running the backend on a public server

What the backend needs from any host. An empty setting means its default.

## Settings

| Name | What it is | Default |
|---|---|---|
| `SECRET_KEY` | Long and random, different on every server. `python -c "import secrets; print(secrets.token_urlsafe(60))"` | none, the server does not start |
| `DEBUG` | Must be `False` on a server: with `True`, anyone can sign in with any six digits | `False` |
| `ALLOWED_HOSTS` | The addresses it answers to, with commas: `shop.example.com,mill.example.com` | none, every request is refused |
| `DB_NAME` `DB_USER` `DB_PASSWORD` `DB_HOST` `DB_PORT` | The PostgreSQL database | host `localhost`, port `5432` |
| `DB_SSLMODE` | `require` when the database is on another machine | `prefer` |
| `HTTPS_ONLY` | Sends HTTP to HTTPS, and keeps cookies on HTTPS | `True`, or `False` while `DEBUG` is on |
| `TRUST_PROXY_HTTPS` | `True` when a web server or the host's proxy in front ends HTTPS and always sets `X-Forwarded-Proto` itself | `False` |
| `HSTS_SECONDS` | How long browsers refuse plain HTTP | `3600` |
| `CSRF_TRUSTED_ORIGINS` | Only if signing in at `/admin/` fails with a CSRF error: `https://mill.example.com` | none |
| `STATIC_ROOT` | Where `collectstatic` puts the files of `/admin/` | `staticfiles/` |
| `ALERT_EMAILS` | Who gets error emails, with commas | none, errors are only in the log. Needs `EMAIL_HOST` |
| `ALERT_FROM_EMAIL` | The sender your mail service allows | `webmaster@localhost` |
| `EMAIL_HOST` `EMAIL_PORT` `EMAIL_HOST_USER` `EMAIL_HOST_PASSWORD` `EMAIL_USE_TLS` | The mail service | port `587`, TLS on |
| `RAZORPAY_*` | See `docs/AGENT-GUIDE.md`, Online payments | online payment is off |

- A page that redirects to itself for ever means `TRUST_PROXY_HTTPS` is missing.
- A host that asks a health address by an internal number (`http://10.0.0.5/...`) gets 400: let it send one of your
  addresses as the `Host`, or add that number to `ALLOWED_HOSTS`. Never use `*`.
- Raise `HSTS_SECONDS` to `2592000` (30 days) after a few good weeks. It covers every subdomain and cannot be taken
  back, so stay below a year.
- Connect to PostgreSQL directly, not through a pooler in transaction mode: the payment check needs its own connection.

## Start

```bash
pip install -r requirements.txt -r requirements-server.txt
python manage.py check --deploy          # must say: no issues
python manage.py migrate
python manage.py collectstatic --noinput
gunicorn config.wsgi --bind 127.0.0.1:8000 --workers 2
python manage.py sendtestemail you@example.com   # do error emails arrive?
```

The store and the console call `/api/` on their own address, so one web server serves their built files and passes
`/api/` on. No other website may call the API. An example that does this: `deploy/Caddyfile.example`.

## Health addresses

| Address | 200 means | Who asks |
|---|---|---|
| `/api/health/` | the process is up | the host |
| `/api/health/ready/` | it can reach its database | the host |
| `/api/health/jobs/` | a payment check finished in the last 20 minutes | a monitor **outside** the server, every 5 minutes |

A server that is down cannot send its own alert. Point an uptime monitor at `/api/health/jobs/`: it goes 503, or stops
answering, when the server, the database or the payment check has stopped.

## The payment check

`python manage.py reconcile_payments` gives back the stock of orders nobody paid for and finds payments whose message
was lost. Pick one way to run it. Two at once are harmless: the second does nothing.

| Host | How |
|---|---|
| Linux with cron | `*/5 * * * * cd /srv/jagagery/backend && .venv/bin/python manage.py reconcile_payments` |
| A host with cron jobs | the same command, every 5 minutes |
| No scheduler | keep `python manage.py reconcile_payments --every 5` running as a second process |

## Razorpay

`python manage.py check_razorpay` says whether the keys are test or live, whether Razorpay accepts them, which webhook
address to give Razorpay and when a webhook was last accepted. It fails if something must be fixed, and prints no key.

## Backup and restore

They use PostgreSQL's own programs `pg_dump`, `pg_restore` and `psql`, of the database's version or newer. On Windows
they are in `C:\Program Files\PostgreSQL\16\bin`, which must be on the `PATH`.

```bash
python manage.py backup_database --to /srv/jagagery/backups --keep-days 14   # once a day
```

- Copy each file to another place: a backup on the same server is lost with it.
- It holds customers' names, phones and addresses. Keep it private, and encrypt the copy.

Restore into a new, empty database. The live one is refused, and a failed restore leaves nothing behind.

```bash
createdb shop_restored
python manage.py restore_database /srv/jagagery/backups/<file> --into shop_restored
```

To use it, set `DB_NAME=shop_restored` and restart. Try this once before opening the shop, and every few months.

## Error emails

An email names the kind of error, the address asked for and the lines of code. It leaves out the error's own message,
because that can quote a customer's row. In ten minutes each server process mails the same error
once, and five errors at most. A payment check started by cron is a new process, so it mails again each time until the
cause is gone.
