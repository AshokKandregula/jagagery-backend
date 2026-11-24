# Backend Learning Log — Jagagery (from scratch)

> A complete, beginner-friendly record of building the backend, written for Ashok
> (new to Python and backend). **Every command we run is here, in order, explained.**
> Read it top-to-bottom to revise. Nothing is assumed — jargon is defined the first time it appears.

---

## How to use this file
- Read top-to-bottom to revise the whole journey, or jump to a numbered Part.
- Commands shown assume Windows + PowerShell, and this project's venv at `.venv`.
- Format of every step: **What · Why · line-by-line breakdown**.

---

## Part 0 — Words you'll keep hearing (plain-English glossary)

- **Backend** — the part of an app the user never sees: it stores data (in a database),
  enforces rules, and answers requests from the website/app. Ours is written in Python using Django.
- **Python** — the programming language we write the backend in.
- **PostgreSQL (Postgres)** — the *database*: a program that stores our data (products, orders…) safely on disk.
- **Django** — a *framework*: a big toolkit of ready-made Python code so we don't build a web backend from zero.
- **Framework vs library** — a *library* is a tool you call; a *framework* is a structure you fill in.
- **Package / dependency** — reusable code written by others that we install and use (Django is a package).
- **PyPI** — "Python Package Index", the official online store of free Python packages that `pip` downloads from.
- **pip** — the tool that downloads and installs packages from PyPI.
- **Virtual environment (venv)** — a private, isolated copy of Python + its packages, *just for this project*.
- **Terminal / shell** — the text window where you type commands. On Windows we use **PowerShell**.
- **PATH** — a system setting listing folders where the terminal looks for programs (so typing `python` works).

---

## Part 0.5 — How a Django backend works (the big picture) ⭐

Read this whenever the pieces feel confusing. It's the core mental model.

### Everything is request → response
1. The user's **app/browser** sends a **request** ("give me the product list", "save this order").
2. The **backend** receives it, does work (read/save data), and sends back a **response**
   (the data, or "saved ✓").

### Django splits the work into 4 roles — "MVT" + URLs
Restaurant analogy 🍽️ — a customer (the app) wants food (data):

| Django piece | File | Restaurant role | What it does | In our project |
|--------------|------|-----------------|--------------|----------------|
| **URLs** | `urls.py` | Host at the door | Reads the request's *address* and routes it to the right view | `/api/products/` → the products view |
| **View** | `views.py` | Waiter / chef | The *logic*: takes the request, fetches/changes data, builds the response | "Get all published products, return them" |
| **Model** | `models.py` | Pantry + recipe cards | *Defines what data exists* and how to store/fetch it from the DB | `Product` = the shape of a product row |
| **Template** | `*.html` | Plating | How a result is *presented* as HTML | We mostly **skip this** — an API returns **JSON** |

> ⚠️ We're building an **API backend** (it feeds a React website + a Flutter app), so instead of
> HTML Templates our views return **JSON** (plain structured data). We'll add **Django REST
> Framework** for that later.

### The full cycle (asking for the product list)
```
  [Flutter/React app]
        │  1. GET /api/products/   (request to a URL)
        ▼
  urls.py ──2. matches URL──▶ views.py (View)
                                  │  3. asks the Model for data
                                  ▼
                             models.py (Product)
                                  │  4. runs SQL via the ORM
                                  ▼
                             PostgreSQL (catalog_product table)
                                  │  5. returns rows
                                  ▼
                             views.py turns rows into JSON
        ┌──────6. JSON response───┘
        ▼
  [Flutter/React app] shows the product list
```

### One-liners to remember
- **Model** = *what the data is* (a table + how to read/write it). ← we write these first.
- **View** = *what to do when a request arrives* (logic using models → a response).
- **URLs** = *the address book* (which URL goes to which view).
- **Template** = *the HTML page* (we mostly skip it; API returns JSON).

**Build order (why we go in this sequence):** define the *data* (Models) → manage it in the *Admin*
→ expose it via *Views/URLs* as an API for the apps.

---

## Part 1 — PowerShell commands we use (the terminal basics)

These are general Windows/PowerShell commands, not Python. You'll use them constantly.

| Command | What it does | Example |
|---------|--------------|---------|
| `cd <folder>` | **C**hange **D**irectory — move into a folder | `cd C:\src\jagagery-backend` |
| `dir` | List the files/folders in the current folder | `dir` |
| `type <file>` | Print a text file's contents to the screen | `type requirements.txt` |
| `Remove-Item <x>` | Delete a file or folder | `Remove-Item requirements.txt` |
| `Remove-Item -Recurse -Force <folder>` | Delete a folder **and everything inside it**, without prompting | `Remove-Item -Recurse -Force .venv` |

Notes:
- `-Recurse` = also delete everything *inside* the folder (needed because a venv has many files).
- `-Force` = don't ask "are you sure?" for each item.
- The terminal always has a **"current folder"** — most commands act on it. `cd` is how you change it.
- `.` means **the current folder**; `..` means **the parent folder** (one level up).

---

## Part 2 — Prerequisites (installed once, already done on this machine)

- **Python 3.12.8** — the language. Check it's installed and on your PATH:
  ```powershell
  python --version
  ```
  - **What:** asks Python to print its version.
  - **Expected:** `Python 3.12.8`. If you instead see *"not recognized"*, Python isn't on your PATH and must be (re)installed with the "Add to PATH" option ticked.

- **PostgreSQL 16.13** — the database. Check it's installed:
  ```powershell
  psql --version
  ```
  - **What:** `psql` is Postgres's command-line tool; `--version` prints its version.
  - **Expected:** `psql (PostgreSQL) 16.13`.

---

## Part 3 — Create the project's virtual environment

**Goal of this part:** an isolated Python sandbox inside the project folder.

### 3.1 Go into the project folder
```powershell
cd C:\src\jagagery-backend
```
- **What:** moves the terminal's current folder to the backend project folder.
- **Why:** every following command should act *here*, so our venv and code land in the right place.

### 3.2 (If rebuilding) delete any old venv
```powershell
Remove-Item -Recurse -Force .venv
Remove-Item requirements.txt
```
- **Why:** to start completely clean. Skip this the very first time (nothing to delete).
- If `requirements.txt` doesn't exist you'll get a harmless "not found" error — ignore it.

### 3.3 Create the virtual environment
```powershell
python -m venv .venv
```
- **What:** creates a new venv in a folder called `.venv`.
- **Line breakdown:**
  - `python` → run Python.
  - `-m venv` → run Python's built-in **venv** module (`-m` means "run this module").
  - `.venv` → the name/location of the folder to create. The leading dot is a convention for
    "tooling/hidden" folders.
- **Result:** a `.venv` folder appears. Prints nothing (silence = success).
- **Check:** `dir` should now show `.venv`.

### 3.4 Activate the virtual environment
```powershell
.\.venv\Scripts\Activate.ps1
```
- **What:** "switches on" the venv for this terminal session.
- **Why:** after activating, typing `python` or `pip` uses the **venv's** copies, so packages install
  into this project only and can't clash with other projects.
- **Line breakdown:**
  - `.\` → "in the current folder" (PowerShell requires this prefix to run a local script).
  - `.venv\Scripts\Activate.ps1` → the activation script. On Windows, a venv keeps its programs in
    `Scripts\` (on Mac/Linux it's `bin/`).
- **Success looks like:** your prompt now starts with `(.venv)`.
- **Possible snag — script blocked:** if you see *"running scripts is disabled on this system"*,
  fix it **once**:
  ```powershell
  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  ```
  Press `Y` then Enter, then re-run the activate command.
  - `RemoteSigned` = "allow scripts I wrote locally; only require a signature for downloaded ones."
  - `-Scope CurrentUser` = applies only to your user account (safe, no admin needed).
- **To deactivate later:** type `deactivate`.

---

## Part 4 — Install the packages

**Goal:** put Django and helpers into the active venv.
> ⚠️ Make sure your prompt shows `(.venv)` before installing, so packages go into the sandbox.

### 4.1 Upgrade pip first
```powershell
python -m pip install --upgrade pip
```
- **What:** updates `pip` itself to the latest version.
- **Why:** a brand-new venv ships with an older pip; upgrading avoids warnings/bugs.

### 4.2 The packages we need (and what each is for)
| Package | Plain-English role |
|---------|--------------------|
| **Django** | The web framework: the *ORM* (database tables as Python classes), an *admin* site, URL routing, *migrations*. |
| **psycopg[binary]** | The *driver* that lets Python/Django talk to PostgreSQL. `[binary]` = precompiled, no C compiler needed on Windows. |
| **python-dotenv** | Reads secret settings from a `.env` file so they never go into git. |

New terms:
- **ORM** (Object-Relational Mapper) — write Python classes; Django turns them into tables + SQL.
- **Migration** — a versioned change to the database structure (e.g. "add a Product table").
- **Driver** — small library that knows how to speak a specific database's language.

### 4.3 Two ways to install — we use the file-based way
**Way A — by name (one-off):**
```powershell
pip install "Django" "psycopg[binary]" "python-dotenv"
```
- Quotes are needed because `psycopg[binary]` contains `[]`, which PowerShell would misread.

**Way B — from a requirements file (what we use):**
```powershell
pip install -r requirements.txt
```
- `-r requirements.txt` → "read this file and install everything listed in it." The professional default.

### 4.4 The requirements.txt file
A plain text file listing the packages (and exact versions) the project needs. Ours:
```
Django==6.0.6            # Web framework
psycopg[binary]==3.3.4   # PostgreSQL driver
python-dotenv==1.2.2     # Loads secrets from .env
```
- `==6.0.6` means **exactly** version 6.0.6 ("pinning"), so every machine installs the same build.
- We only list packages **we** chose; pip auto-installs *their* sub-dependencies
  (asgiref, sqlparse, tzdata, typing-extensions).
- **Auto-generate it** from what's installed: `pip freeze > requirements.txt`.

**Two styles of requirements.txt:**
| Style | Contents | When |
|-------|----------|------|
| `pip freeze` dump | *Every* package incl. sub-dependencies | Maximum exact reproducibility |
| **Curated** (what we use) | Only the packages *we* chose, pinned + commented | Readable; pip pulls sub-deps automatically |

### 4.5 Check what's installed
```powershell
pip list
```
- **What:** lists every package in the active venv with its version.

---

## ✅ Where we are after Part 4
- A working venv at `.venv` (activated).
- Django + psycopg + python-dotenv installed inside it.
- A `requirements.txt` recording our dependencies.

---

## Part 5 — Create the Django project

**Goal:** generate the runnable skeleton of a Django project. Run this **once** per project.

### 5.1 Generate the skeleton
```powershell
django-admin startproject config .
```
- **What:** creates the starter files for a Django project.
- **Line breakdown:**
  - `django-admin` → Django's command-line tool (works because the venv is active).
  - `startproject` → subcommand that scaffolds a new project.
  - `config` → name of the **settings package** (folder of project-wide configuration).
    Convention: calling it `config` makes imports read as `config.settings`.
  - `.` (dot) → the **destination folder** = "put it **here**, in the current folder."
- **Result:** prints nothing (silence = success). Run `dir` to see the new files.

#### Understanding the `.` (important)
In any terminal, **`.` means "the current folder"** and **`..` means "the parent folder"** (one up).
`startproject` takes two things: a **name** (`config`) and a **destination** (`.`).

- **WITHOUT the dot** (`django-admin startproject config`): Django makes an *extra wrapper folder*,
  giving confusing double nesting `config\config\` and burying `manage.py`:
  ```
  jagagery-backend\
  └── config\            ← extra wrapper
      ├── manage.py
      └── config\        ← settings package
  ```
- **WITH the dot** (`django-admin startproject config .`): files go straight into the current folder,
  so `manage.py` sits at the repo root (the clean, standard layout):
  ```
  jagagery-backend\      ← "." = this folder
  ├── manage.py
  └── config\            ← settings package
  ```
That's why we always add the dot.

### 5.2 What got created (memorize this layout)
```
jagagery-backend\
├── .venv\              the virtual environment (from Part 3)
├── requirements.txt    our dependency list (from Part 4)
├── manage.py           ← command-line entry point for THIS project
└── config\             the settings package
    ├── __init__.py     marks this folder as a Python "package" (importable)
    ├── settings.py     ALL project configuration lives here
    ├── urls.py         the master URL → code routing table
    ├── asgi.py         entry point for async web servers (used in production)
    └── wsgi.py         entry point for classic web servers (used in production)
```

**What each file is, in plain English:**
- **`manage.py`** — your everyday command runner. `python manage.py <something>` runs the dev server,
  creates database tables, makes a superuser, etc. A thin wrapper that loads your settings then hands to Django.
- **`config/__init__.py`** — an (empty) file whose presence tells Python "this folder is a *package*".
- **`config/settings.py`** — the control panel: database, installed apps, secret key, language/timezone.
- **`config/urls.py`** — maps web addresses (URLs) to the code that handles them.
- **`config/asgi.py` / `config/wsgi.py`** — entry points production web servers use (ASGI = async, WSGI = classic).

New term:
- **Package (Python)** — a folder of Python code containing an `__init__.py`, so it can be `import`ed.

### 5.3 Run the development server (prove it works)
```powershell
python manage.py runserver
```
- **What:** starts Django's built-in **development** web server on your machine.
- **Line breakdown:** `python manage.py` = run this project's command tool; `runserver` = boot a local
  web server (default `http://127.0.0.1:8000/`).
- **Expected:** logs ending in `Starting development server at http://127.0.0.1:8000/`. A warning about
  "unapplied migrations" is normal until we set up the database.
- **See it:** open `http://127.0.0.1:8000/` → Django's green "The install worked successfully!" page.
- **Stop the server:** press `Ctrl + C`.
- `127.0.0.1` = "localhost" = your own computer. `:8000` = the port (door number) it listens on.

---

## Part 6 — Configure PostgreSQL (the database)

**Goal:** make Django store its data in PostgreSQL instead of the default SQLite file.

### Concepts
- **PostgreSQL is a server** running in the background; it can hold **many databases**.
- A **database** = one named container for tables (we make one called `jagagery`).
- A **role / user** = a login (name + password) with permissions. Best practice: a *dedicated* app user.
- **`postgres`** = the default superuser created at install time. We use it only to set things up.
- **`psql`** = Postgres's command-line client; you type SQL into it.
- **SQLite** (Django's default) = a single-file database. We replace it with Postgres for a real product.

### 6.1 Connect to Postgres as admin
```powershell
psql -U postgres
```
- `-U postgres` → connect as the user `postgres` (admin). Prompts for the password set at install time
  (typing is invisible — normal). Success → prompt becomes `postgres=#`.
- ⚠️ Spelling matters: `postgres` (single `s` at the end). `postgress` → "role does not exist".

### 6.2 Create the database + dedicated user (SQL — note the semicolons)
```sql
CREATE USER jagagery_user WITH PASSWORD 'hello1234';
CREATE DATABASE jagagery OWNER jagagery_user;
GRANT ALL PRIVILEGES ON DATABASE jagagery TO jagagery_user;
```
- `CREATE USER ... WITH PASSWORD` → our app login. (If it says *"already exists"*, use
  `ALTER USER jagagery_user WITH PASSWORD '...';` instead to set the password.)
- `CREATE DATABASE jagagery OWNER jagagery_user` → the database, **owned** by our user (owner can
  create tables → needed for migrations).
- `GRANT ALL PRIVILEGES` → full access, explicitly.

### 6.3 Django-recommended role settings
```sql
ALTER ROLE jagagery_user SET client_encoding TO 'utf8';
ALTER ROLE jagagery_user SET default_transaction_isolation TO 'read committed';
ALTER ROLE jagagery_user SET timezone TO 'UTC';
```
- UTF-8 text encoding, standard transaction behavior, UTC time. Each prints `ALTER ROLE`.

### 6.4 Verify and quit
```sql
\l      -- list databases; confirm "jagagery" owned by jagagery_user (press q to exit the list)
\q      -- quit psql, back to PowerShell
```
- Commands starting with `\` are **psql shortcuts** (not SQL) → no semicolon. Handy ones:
  `\l` list databases · `\du` list users · `\c <db>` connect to a database · `\dt` list tables · `\q` quit.

### 6.4b (Only if you forgot the `postgres` password) reset it
1. Edit `C:\Program Files\PostgreSQL\16\data\pg_hba.conf` (needs admin). On the two localhost lines,
   temporarily change the method `scram-sha-256` → `trust` (means "no password needed"):
   ```
   host    all   all   127.0.0.1/32   trust
   host    all   all   ::1/128        trust
   ```
2. Restart the service: `services.msc` → `postgresql-x64-16` → Restart (or admin PowerShell
   `Restart-Service postgresql-x64-16`).
3. Connect with no password: `psql -U postgres`, then `ALTER USER postgres PASSWORD 'NewPass';`, then `\q`.
4. **Change both lines back to `scram-sha-256`** and restart the service again (re-secures it).
- `pg_hba.conf` = Postgres's "who can connect and how they authenticate" rule file.
- `trust` = allow without a password (safe only briefly, localhost only). `scram-sha-256` = require password.

### 6.5 Store secrets in a `.env` file (and ignore it in git)

**What is `.env`?** A file of `KEY=value` lines holding secrets/per-machine settings
(DB password, secret key). Code reads them at startup via the `python-dotenv` package.
**It is never committed to git**, so secrets don't leak.

Our `.env` (at the repo root):
```
SECRET_KEY=django-insecure-...        # Django's cryptographic key
DEBUG=True                            # detailed error pages ON for local dev
DB_NAME=jagagery
DB_USER=jagagery_user
DB_PASSWORD=hello1234                 # the Password we set in Postgres
DB_HOST=localhost
DB_PORT=5432
```
- ⚠️ Avoid `#` in values — in `.env`, `#` starts a comment.
- `5432` is Postgres's default network **port** (the "door number" it listens on).

**What is `.gitignore`?** A list of files git should never track. Ours ignores `.env` (secrets),
`.venv/` (rebuildable from requirements.txt), Python cache (`__pycache__`, `*.pyc`), and `db.sqlite3`.

### 6.6 Point Django at PostgreSQL (`config/settings.py`)

Three edits:
1. **Load the .env** near the top:
   ```python
   import os
   from dotenv import load_dotenv
   load_dotenv(BASE_DIR / '.env')   # read .env into the environment
   ```
   - `os.environ.get('NAME')` then fetches a value that came from `.env`.
2. **Read secret key + debug from env** (instead of hard-coding):
   ```python
   SECRET_KEY = os.environ.get('SECRET_KEY')
   DEBUG = os.environ.get('DEBUG', 'False') == 'True'
   ```
   - `.get('DEBUG', 'False')` = use 'False' if missing. Env values are **strings**, so we compare to
     the text `'True'` to get a real boolean.
3. **Switch DATABASES from SQLite to PostgreSQL**:
   ```python
   DATABASES = {
       'default': {
           'ENGINE': 'django.db.backends.postgresql',
           'NAME': os.environ.get('DB_NAME'),
           'USER': os.environ.get('DB_USER'),
           'PASSWORD': os.environ.get('DB_PASSWORD'),
           'HOST': os.environ.get('DB_HOST', 'localhost'),
           'PORT': os.environ.get('DB_PORT', '5432'),
       }
   }
   ```
   - `ENGINE` selects the database type; `postgresql` routes through the `psycopg` driver from Part 4.

### 6.7 Create the tables — run migrations
```powershell
python manage.py migrate
```
- **What:** runs all pending migrations, creating Django's built-in tables (admin, auth, sessions,
  contenttypes…) **in the PostgreSQL `jagagery` database**.
- **Why now:** earlier the "18 unapplied migrations" warning appeared because no tables existed yet.
- **Expected:** a list of `Applying ... OK` lines. A connection/auth error means the `.env` DB
  credentials don't match Postgres — fix `.env` and re-run.
- **Verify in psql:** `psql -U jagagery_user -d jagagery` then `\dt` lists the created tables
  (`auth_user`, `django_migrations`, etc.).

### 6.8 The full picture — how Django connects to PostgreSQL

This ties together every file we touched. It's the exact sequence that happens **every time** you run
`python manage.py <anything>`.

```
   you run:  python manage.py migrate   (or runserver)
                       │
                       ▼
   ┌──────────────────────────────────────────────────────────────┐
   │ manage.py                                                      │
   │   points Django at the settings module "config.settings"      │
   └──────────────────────────────────────────────────────────────┘
                       │  loads
                       ▼
   ┌──────────────────────────────────────────────────────────────┐
   │ config/settings.py                                            │
   │   1) load_dotenv(BASE_DIR / '.env')   ── reads the .env file  │
   │   2) os.environ.get('DB_USER')  etc.  ── pulls those values   │
   │   3) builds the DATABASES dict with ENGINE = postgresql       │
   └──────────────────────────────────────────────────────────────┘
              │ reads from                       │ uses values to connect
              ▼                                  ▼
   ┌──────────────────────┐        ┌──────────────────────────────────────┐
   │ .env                 │        │ psycopg driver                       │
   │   SECRET_KEY=...      │        │   opens a network connection to      │
   │   DB_NAME=jagagery    │ ─────▶ │   HOST:PORT (localhost:5432) and     │
   │   DB_USER=jagagery_…  │        │   logs in as DB_USER / DB_PASSWORD   │
   │   DB_PASSWORD=...     │        └──────────────────────────────────────┘
   │   DB_HOST=localhost   │                       │
   │   DB_PORT=5432        │                       ▼
   └──────────────────────┘        ┌──────────────────────────────────────┐
                                    │ PostgreSQL server                    │
                                    │   checks pg_hba.conf (scram-sha-256) │
                                    │   to authenticate the login, then    │
                                    │   opens the "jagagery" database and  │
                                    │   runs the SQL Django sends.         │
                                    └──────────────────────────────────────┘
```

**Each file's job in the connection:**

| File | Role in the database connection |
|------|----------------------------------|
| **`manage.py`** | Entry point. Tells Django which settings to load, then runs your command. |
| **`.env`** | Stores the *actual secret values* (DB name/user/password, host, port, secret key). Not in git. |
| **`config/settings.py`** | The bridge: `load_dotenv()` reads `.env`; `os.environ.get(...)` fetches values; `DATABASES` assembles them; `ENGINE='...postgresql'` selects the psycopg driver. |
| **`psycopg`** (package) | The driver. Uses those values to open a real network connection to PostgreSQL. |
| **`pg_hba.conf`** | On the Postgres side: rule file that allows the login and requires a password (`scram-sha-256`). |
| **PostgreSQL server** | Authenticates, opens the `jagagery` database, executes the SQL (e.g. `migrate` creating tables). |

**Why split values into `.env` instead of writing them in `settings.py`?**
- 🔒 **Security** — secrets stay out of source code / git.
- 🔁 **Portability** — each machine has its own `.env`; the code is identical everywhere.
- ✅ **One source of truth** — change a value in one place (`.env`), not scattered in code.

**The startup sequence in one sentence:** `manage.py` → loads `settings.py` → `settings.py` reads
`.env` → builds `DATABASES` → `psycopg` connects to PostgreSQL → Postgres checks `pg_hba.conf`,
opens the `jagagery` DB, and runs your SQL.

---

## Part 7 — Apps & Models

**Goal:** create a feature module (`catalog`) and define our first database table (`Product`).

### Concepts
- **Project vs App:** the *project* (`config`) is the whole backend; an *app* is a self-contained
  feature module (`catalog`, later `orders`, `accounts`). Split the backend into focused apps.
- **Model:** a Python class that describes **one database table**. Each attribute = a column.
  Django's ORM turns the class into SQL tables, so you write Python, not SQL.

### 7.1 Create the app
```powershell
python manage.py startapp catalog
```
- Generates `catalog\` with: `models.py` (tables), `admin.py` (admin screens), `views.py`
  (request handlers), `apps.py` (app config), `migrations\` (generated change files), `tests.py`.
- Prints nothing on success. Check with `dir catalog`.

### 7.2 Register the app (`config/settings.py`)
Add `'catalog'` to `INSTALLED_APPS`:
```python
INSTALLED_APPS = [
    ...django built-ins...,
    'catalog',          # our own app
]
```
- Django only "sees" apps listed here (for models, migrations, admin, etc.).

### 7.3 Write the first model (`catalog/models.py`)
```python
from django.db import models

class Product(models.Model):
    class JaggeryType(models.TextChoices):     # fixed set of allowed values
        SUGARCANE = 'SUGARCANE', 'Sugarcane'   # stored value, human label
        PALM = 'PALM', 'Palm'
        COCONUT = 'COCONUT', 'Coconut'

    name = models.CharField(max_length=200)               # short text (max_length required)
    jaggery_type = models.CharField(max_length=20,
        choices=JaggeryType.choices, default=JaggeryType.SUGARCANE)  # dropdown of allowed values
    description = models.TextField(blank=True)            # long text; blank=True = optional
    is_published = models.BooleanField(default=False)     # true/false
    created_at = models.DateTimeField(auto_now_add=True)  # set once at creation
    updated_at = models.DateTimeField(auto_now=True)      # re-set on every save

    class Meta:
        ordering = ['name']      # default sort order

    def __str__(self):
        return self.name         # how one record is displayed (admin/shell)
```

**Key rules to remember:**
- `class X(models.Model)` → makes a table named `catalog_product` (app + model, lowercased).
- Django **auto-adds an `id` primary-key column** — you never write it.
- **Field types:** `CharField` (short text, needs `max_length`) · `TextField` (long text) ·
  `BooleanField` (true/false) · `DateTimeField` (date+time) · many more (`IntegerField`,
  `DecimalField`, `EmailField`, …).
- **Common field options:** `default=` · `blank=True` (optional in forms) · `null=True`
  (allows empty in DB) · `choices=` (restrict values).
- `auto_now_add=True` = set once at creation; `auto_now=True` = updated on every save.
- `Meta` = table-level options (ordering, table name, constraints…).
- `__str__` = human-readable display; without it you see `Product object (1)`.

### 7.4 Create the table — the two-step migration flow
```powershell
python manage.py makemigrations catalog
python manage.py migrate
```
- **`makemigrations`** = *write the plan*. Inspects your models, generates a migration file
  (`catalog/migrations/0001_initial.py`) describing the change. Does **not** touch the DB yet.
  This file is kept in git, so the DB's history is reproducible.
- **`migrate`** = *apply the plan*. Runs pending migrations against PostgreSQL — actually creating
  the `catalog_product` table.
- **Why two steps?** Plan first (a reviewable, versioned file), execute second.
- **The cycle you'll repeat forever:** edit `models.py` → `makemigrations` → `migrate`.
- **Verify:** `psql -U jagagery_user -d jagagery` then `\dt` → you should see `catalog_product`.

### 7.5 Relationships — linking tables with `ForeignKey`

**Why multiple tables?** Real data isn't flat. One Product is sold in several pack sizes
(Variants), each with its own price. Splitting into linked tables avoids repeating data.

**One-to-many:** one Product has many Variants. The link tool is a **`ForeignKey`**, and it goes on
the **"many"** side (the variant points to its product).

```
Product "Organic Sugarcane Jaggery"
   ├── Variant 250g  ₹60
   ├── Variant 500g  ₹110     ← many variants belong to ONE product
   └── Variant 1kg   ₹200
```

```python
class ProductVariant(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,    # delete a product → its variants go too
        related_name='variants',     # enables product.variants.all()
    )
    form = models.CharField(max_length=20, choices=Form.choices, default=Form.POWDER)
    pack_size_grams = models.PositiveIntegerField(help_text='Net weight in grams')
    price = models.DecimalField(max_digits=8, decimal_places=2)   # money → Decimal, NEVER Float
    mrp = models.DecimalField(max_digits=8, decimal_places=2)
    ...
```

**Key points:**
- `ForeignKey(OtherModel, ...)` → creates a `<name>_id` column linking to that model's row.
- `on_delete=` is **required**. Options: `CASCADE` (delete children too) · `PROTECT` (block delete) ·
  `SET_NULL` (clear the link, needs `null=True`).
- `related_name='variants'` → the **reverse** accessor: `product.variants.all()`.
  Forward accessor is automatic: `variant.product`.
- **`DecimalField` for money**, never `FloatField` (floats have rounding errors).
- `PositiveIntegerField` = whole number ≥ 0. `help_text=` shows a hint in the admin.
- `get_<field>_display()` → for any `choices` field, returns the human label ("Powder") not code ("POWDER").
- **f-strings:** `f'{self.product.name} — {self.pack_size_grams}g'` inserts values into text.

**The migration cycle is the same every time:** edit `models.py` → `makemigrations` → `migrate`.
Migration files are numbered (`0001_`, `0002_`, …) and build on each other — keep them all in git.

### 7.6 More models — `Batch` & `InventoryItem` (new field tricks)

**`Batch`** = a produced lot of a Product (mfg date, expiry, purity proof). Underpins the trust promise.
```python
class Batch(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='batches')
    batch_code = models.CharField(max_length=50, unique=True)   # no duplicate codes
    manufactured_on = models.DateField()                        # date only (no time)
    expires_on = models.DateField()
    purity_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-manufactured_on']     # '-' = descending → newest first

    @property
    def is_expired(self):
        return self.expires_on < timezone.localdate()
```
- **`DateField`** = a calendar date (no time); `DateTimeField` = date + time.
- **`unique=True`** = the DB forbids duplicate values in that one column.
- **`ordering = ['-field']`** = sort descending (the `-`). Ascending without it.
- **`@property`** = a decorator that makes a method usable like an attribute (no parentheses):
  `batch.is_expired`. It's **computed live, not stored** in the DB.
- **`timezone.localdate()`** = today's date (needs `from django.utils import timezone`).

**`InventoryItem`** = stock of a Variant within a Batch.
```python
class InventoryItem(models.Model):
    variant = models.ForeignKey(ProductVariant, on_delete=models.CASCADE, related_name='inventory_items')
    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name='inventory_items')
    quantity = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['variant', 'batch'], name='unique_variant_per_batch')
        ]
```
- **Multiple ForeignKeys** on one model are fine — it links to several tables at once.
- **`UniqueConstraint(fields=[...])`** = no duplicates for a *combination* of columns
  (vs `unique=True`, which guards a single column).

**The catalog data model so far:**
```
Product ──┬──< ProductVariant ──< InventoryItem >── Batch >── Product
          └──< Batch
   ( ──< means "one-to-many"; the ForeignKey sits on the "many" side )
```

## Part 8 — The Django Admin

**Goal:** get a free, auto-generated web UI to manage your data at `/admin/`.

### Concept
Django builds admin pages for you — you just **register** your models. Two things needed:
a **superuser** (admin login) and the **registrations**.

### 8.1 Register models (`catalog/admin.py`)
```python
from django.contrib import admin
from .models import Product, ProductVariant, Batch, InventoryItem   # '.' = this app

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ['name', 'jaggery_type', 'is_published', 'updated_at']
    list_filter = ['jaggery_type', 'is_published']
    search_fields = ['name']
# ... ProductVariant, Batch, InventoryItem registered the same way
```
- **`@admin.register(Model)`** = decorator that registers a model with its config class.
  (Old style: `admin.site.register(Model, ModelAdmin)`.)
- **`class XAdmin(admin.ModelAdmin)`** = how the model looks in admin:
  - `list_display` = columns in the list (can include model fields, methods, **and `@property`** like `is_expired`).
  - `list_filter` = filter sidebar.
  - `search_fields` = search box. `'product__name'` uses `__` to follow a ForeignKey into the related table.

### 8.2 Create the admin login (superuser)
```powershell
python manage.py createsuperuser
```
- **Interactive** — prompts for username, email (optional), password (twice, invisible).
- Ends with `Superuser created successfully.`

### 8.3 Run and log in
```powershell
python manage.py runserver
```
- Open **http://127.0.0.1:8000/admin/**, log in, and you'll see the **CATALOG** section with all
  four models. Add a Product → add Variants/Batches → set InventoryItem stock — all through the UI.

### Key reminders
- New model? → register it in `admin.py` or it won't appear in the admin.
- `__` (double underscore) "reaches through" a relationship (e.g. `product__name`).
- The admin reads your models live — no extra migration needed just to register.

---

## Part 9 — Building a REST API with Django REST Framework (DRF)

**Goal:** expose your data as JSON URLs so the React site and Flutter app can use it.
(Recall Part 0.5: app → URL → View → JSON.)

### Concept — what DRF adds on top of Django
| Piece | Job |
|-------|-----|
| **Serializer** | Converts models ↔ JSON, and validates incoming data |
| **ViewSet** | Bundles list/create/read/update/delete logic for a model |
| **Router** | Auto-generates the URLs for a ViewSet |
| **Browsable API** | A web page to explore/test the API in your browser |

### 9.1 Install & register
```powershell
pip install djangorestframework
```
- Then add to `INSTALLED_APPS` in `config/settings.py`:
  ```python
  INSTALLED_APPS = [
      ...,
      'rest_framework',   # third-party
      'catalog',
  ]
  ```
- Pin it in `requirements.txt`: `djangorestframework==3.17.1`.
- Registering it adds no URL yet — endpoints come from serializers + viewsets + a router (next).

### 9.2 Serializers (`catalog/serializers.py`)

**What:** a serializer translates between **model objects** and **JSON**:
```
Product object  ──serialize──▶  JSON              (response going out)
JSON from app   ──deserialize─▶ validated data    (request coming in)
```
DRF's **`ModelSerializer`** auto-builds the fields from a model — you mostly list which to expose.

```python
from rest_framework import serializers
from .models import Product, ProductVariant, Batch

class ProductVariantSerializer(serializers.ModelSerializer):
    form_display = serializers.CharField(source='get_form_display', read_only=True)
    class Meta:
        model = ProductVariant
        fields = ['id', 'form', 'form_display', 'pack_size_grams', 'price', 'mrp', 'is_sample']

class ProductSerializer(serializers.ModelSerializer):
    jaggery_type_display = serializers.CharField(source='get_jaggery_type_display', read_only=True)
    variants = ProductVariantSerializer(many=True, read_only=True)   # nested!
    class Meta:
        model = Product
        fields = ['id', 'name', 'jaggery_type', 'jaggery_type_display',
                  'description', 'is_published', 'variants']
```

**Key points:**
- `class XSerializer(serializers.ModelSerializer)` + `Meta.model` + `Meta.fields` = auto JSON for a model.
- **Extra field:** `serializers.CharField(source='get_form_display', read_only=True)` surfaces a
  method/label that isn't a plain column. `read_only=True` = output only.
- **Nesting:** `variants = ChildSerializer(many=True, read_only=True)` embeds related rows inside the
  parent JSON. `many=True` for one-to-many. The name must match the FK's **`related_name`**.
- Serializers can also expose model **`@property`** values (e.g. `is_expired = BooleanField(read_only=True)`).

Resulting JSON = a product with its `variants` list embedded — exactly what the React/Flutter apps consume.

### 9.3 ViewSets (`catalog/views.py`)
The logic that runs for a request. DRF's `ViewSet` bundles list/detail/etc.
```python
from rest_framework import viewsets
from .models import Product
from .serializers import ProductSerializer

class ProductViewSet(viewsets.ReadOnlyModelViewSet):  # gives list + detail (read-only)
    serializer_class = ProductSerializer
    def get_queryset(self):
        return (Product.objects
                .filter(is_published=True)        # FR-1: only published
                .prefetch_related('variants')     # avoids N+1 queries on nested variants
                .order_by('name'))
```
- `ReadOnlyModelViewSet` = list + retrieve only. (`ModelViewSet` also adds create/update/delete.)
- `serializer_class` = which serializer converts the objects to JSON.
- `get_queryset()` = which rows to expose (filter/order here).
- **N+1 problem:** without `prefetch_related`, nesting variants would run 1 query per product.
  `prefetch_related('variants')` fetches them all in one go.

### 9.4 Router + URLs
```python
# catalog/urls.py
from rest_framework.routers import DefaultRouter
from .views import ProductViewSet
router = DefaultRouter()
router.register('products', ProductViewSet, basename='product')  # auto-makes /products/ + /products/{id}/
urlpatterns = router.urls
```
```python
# config/urls.py
from django.urls import path, include
urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('catalog.urls')),   # include = pull in another app's URLs
]
```
- **Router** auto-generates a ViewSet's URLs (no hand-writing).
- **`include('catalog.urls')`** mounts catalog's routes under a prefix → `api/` + `products/` = `/api/products/`.
- **Browsable API:** visit `/api/products/` in a browser → DRF shows a styled, clickable page (great for testing).
- Endpoints now live:
  - `GET /api/products/` → list of published products (with nested `variants`)
  - `GET /api/products/{id}/` → one product

### The full API request flow
```
browser/app → GET /api/products/
   → config/urls.py (api/) → catalog/urls.py (router) → ProductViewSet
   → get_queryset() fetches published Products (+prefetched variants)
   → ProductSerializer turns them into JSON → response
```

---

## Part 10 — Automated Testing (locking in our rules) ⭐

### Concept — what a test is and why we write them
- A **test** is a small function that (1) sets up some data, (2) runs our code or hits an
  API endpoint, and (3) **asserts** the result equals what we expect. One command runs
  them all and reports pass/fail.
- **Why:** clicking the browser to check things doesn't scale and you forget what to check.
  A test is *executable documentation* of a rule (e.g. "catalog shows only published
  products" = FR-1) that the computer re-checks forever. It's our safety net: when we add
  Orders/Auth later and break the catalog, tests fail instantly.
- **Red → green → refactor:** write a failing test (red), write code to pass it (green),
  clean up (refactor). For code that already exists, the first tests are *characterization
  tests* — they pin down current behavior and should pass immediately.

### The magic: a throwaway test database
When you run the test command, Django **creates a brand-new empty database** named
`test_<yourdbname>`, runs every test against it, then **deletes it**. Your real data is
never touched. Each test starts clean (Django rolls back the DB between tests).

> ⚠️ **Postgres gotcha:** creating that test DB needs the `CREATEDB` privilege on our DB
> user. If the test command errors with *"permission denied to create database"*, grant it
> once in psql (as the `postgres` admin):
> ```sql
> ALTER ROLE jagagery_user CREATEDB;
> ```

### 10.1 Two base classes we inherit from
- `django.test.TestCase` — for **model / logic** tests (no HTTP). Wraps each test in a
  transaction it rolls back after.
- `rest_framework.test.APITestCase` — for **API** tests. Gives `self.client` to make fake
  `GET`/`POST` requests and read `response.status_code` and `response.data` (the JSON),
  all without starting a live server.

### 10.2 Anatomy of a test file (`catalog/tests.py`)
- `class XxxTests(TestCase):` groups related tests.
- `def setUp(self):` runs **before each** test method — create shared sample rows here.
- `def test_something(self):` — each is ONE test (name **must** start with `test_`).
- Assertions: `assertEqual(a, b)`, `assertTrue(x)`, `assertFalse(x)`,
  `assertIn(item, collection)`, `assertNotIn(...)`.

### 10.3 Run the tests
```powershell
python manage.py test catalog        # run only the catalog app's tests
python manage.py test                # run EVERY app's tests
python manage.py test catalog -v 2   # -v 2 = verbose: list each test as it runs
```
Read the output bottom-up: `OK` = all passed; `FAILED (failures=N)` lists exactly which
assertion failed and why. A dot `.` = one passing test.

### Key reminders
- Test names describe the rule, not the mechanics (`test_list_shows_only_published_products`).
- One behavior per test — when it fails you instantly know what broke.
- Tests are cheap insurance; run them before and after every change from now on.

---

## Part 11 — Listing filters & SKU codes (query params + related-field lookups)

### 11.1 Adding a field to an existing model (`sku`)
```python
sku = models.CharField(max_length=30, unique=True, null=True, blank=True)
```
- `unique=True` → the DB rejects two variants with the same code.
- `null=True, blank=True` → the code is optional. This let us add the column to a table
  that may already hold rows **without** Django stopping to ask for a one-off default.
- After changing a model you ALWAYS regenerate + (eventually) apply migrations:
  ```powershell
  python manage.py makemigrations catalog   # writes catalog/migrations/0004_...py
  python manage.py migrate                   # applies it to the real Postgres DB
  ```
  (`makemigrations` only writes a file; `migrate` changes the database.)

### 11.2 Filtering a list by URL query parameters
A URL can carry options after a `?`:  `/api/products/?form=BLOCK&pack_size=500`.
Inside a ViewSet we read them from `self.request.query_params` and narrow the queryset:
```python
form = self.request.query_params.get('form')          # None if not supplied
if form:
    queryset = queryset.filter(variants__form=form.upper()).distinct()
```
- **`variants__form`** = "reach across the ForeignKey": filter Products by a field on their
  related ProductVariant rows. The `__` (double underscore) is Django's way to hop
  relationships in a query.
- **`.distinct()`** removes duplicate products when more than one variant matches.
- We only filter when the param is present, so `/api/products/` (no params) still returns
  everything published. Each of these rules has a test in `catalog/tests.py`.

### Where we are
Catalog API now: 13 passing tests · SKU on every variant · filter by `form` and
`pack_size`. This is the first fully test-covered slice. Next epics: auth (phone OTP +
DPDP consent), then cart/checkout/orders.

---

## Part 12 — Phone-OTP authentication & DPDP consent (the `accounts` app) ⭐

### The idea (design 3d/3j)
No passwords. You prove you own a phone number by typing a 6-digit code we text you.
On success we hand back an **auth token** (a long random string) that the client sends
on every later request to say "this is me".

### 12.1 A second app
```powershell
python manage.py startapp accounts        # makes the accounts/ folder
```
Then register it in `config/settings.py` → `INSTALLED_APPS = [ ... 'accounts' ]`.
**Why a separate app?** Each app is one focused area (catalog = products, accounts =
identity). Keeps code tidy and reusable.

### 12.2 Four small models (`accounts/models.py`)
- **Customer** — identified by `phone` (unique). No username/password. (We add an
  `is_authenticated = True` property so DRF's permission check accepts a Customer.)
- **OtpCode** — `phone`, `code`, `expires_at`, `is_used`. `is_valid()` = not used AND not
  expired. A code is *burned* (`is_used=True`) the moment it's redeemed → can't be reused.
- **ConsentRecord** — one timestamped row per purpose (`FULFILMENT` / `MARKETING`).
  DPDP wants purpose-specific, evidenced consent — never one "agree to all" flag.
- **AuthToken** — a random `key` linked to a Customer. One customer can have many
  (one per device).

### 12.3 The three endpoints (`accounts/views.py`, `APIView`)
`APIView` = write the HTTP method by hand (`def post`, `def get`) — more control than a
ViewSet, right when the request doesn't map to a single model row.
- `POST /api/auth/otp/request/` — make a random code (`secrets.randbelow`), store it with
  a 5-minute expiry. *(TODO: actually SMS it in the fulfilment epic.)*
- `POST /api/auth/otp/verify/` — check the code; **reject unless `consent_fulfilment` is
  true** (DPDP); create/find the Customer; save both consent rows; return a token.
  Marketing defaults to **off** unless explicitly opted in.
- `GET /api/auth/me/` — protected; returns the logged-in customer.

### 12.4 Custom authentication (`accounts/authentication.py`)
DRF asks each authenticator to look at the request. Ours reads the
`Authorization: Token <key>` header, finds the matching `AuthToken`, and returns its
`customer` (which DRF puts on `request.user`). `authenticate_header()` makes failures
answer **401 Unauthorized** (not a bare 403). `permission_classes = [IsAuthenticated]`
on the view enforces "must be logged in".

### 12.5 Serializers: `Serializer` vs `ModelSerializer`
- `ModelSerializer` (used before) auto-builds fields from a model.
- Plain `Serializer` (OTP request/verify) validates a request body that ISN'T one model —
  e.g. phone + code + two boolean consent flags. `is_valid(raise_exception=True)` returns
  a 400 automatically when something's missing/wrong.

### Where we are
`accounts` app live with **12 passing tests** (25 total across the project). Endpoints:
`/api/auth/otp/request/`, `/api/auth/otp/verify/`, `/api/auth/me/`. Next epic:
cart → address → order → coupons.

---

## Part 13 — The rest of the backend + the three frontends (session 2026-08-22) ⭐

Built autonomously as thin, tested slices. Final state: **6 backend apps · 53 passing tests**
plus three scaffolded frontends.

### 13.1 `orders` — checkout backbone
- Models: `Address`, `Coupon`, `Order` (code `AND-#####`, status, address snapshot,
  money fields), `OrderItem` (price snapshot).
- **Golden rule: never trust the client's prices.** The checkout serializer recomputes
  every line total from the DB, applies the coupon, adds shipping (free ≥ ₹799), and
  freezes the numbers onto the order. Endpoints: `/api/orders/`, `/api/addresses/`.
- Concept — **snapshotting**: we copy price + address onto the order so later catalogue
  or profile edits don't rewrite order history.

### 13.2 `payments` — mock Razorpay + COD
- `Payment` is `OneToOne` with an order (stops double-charging). COD adds a ₹25 handling
  fee; card/UPI go through a mock "Razorpay". `/api/payments/` + `{id}/confirm/`.
- It's a SIMULATION — same shape a real gateway needs, so we can swap the SDK in later.

### 13.3 `fulfilment` — the parcel + its journey
- `Shipment` (courier, AWB) + `TrackingEvent` timeline. Customer endpoint
  `/api/orders/<id>/tracking/`. Ops add shipments/events via Django admin (no staff API yet).

### 13.4 `compliance` — trust, enforced by code
- `LabReport` (sulphur/moisture/FSSAI, `is_cleared`), `LotOrigin` (mill + farms),
  `ProductionStep` (the cane→block log).
- **Publish-gate**: `Product.clean()` refuses to publish unless a batch has a *cleared*
  lab report. Concept — `clean()` runs during form/admin/DRF validation, NOT on
  `objects.create()`, so it guards the human-facing paths without breaking data scripts.
- Public `/api/batches/<code>/certificate/` = the Certificate of Origin.

### 13.5 OpenAPI — the contract (`drf-spectacular`)
- One command writes `openapi-schema.yml`; Swagger UI at `/api/docs/`. This is the single
  source of truth every frontend builds against. Custom token auth + plain APIViews are
  annotated (`@extend_schema`, an auth extension) so the schema is accurate.

### 13.6 The three frontends (foundations)
- **Web** (`jagagery-web`, React+Vite): design tokens + typed API client; Home + Listing
  render live catalog data; `?form=` filter wired. Builds clean.
- **Admin** (`jagagery-admin`, React+Vite): mill Overview shell with live product table.
- **Mobile** (`jagagery-mobile`, Flutter): ONE codebase, **platform-adaptive** — Cupertino
  on iOS, Material 3 on Android — Home wired to the API. `flutter analyze` clean.

### Concept — the shape of a full-stack feature
Every slice repeated the same rhythm: **model → migration → serializer → view → url →
test → run green**. Learn that loop once and every future feature is the same moves.








---

## 14. `staff` app — mill-operator auth + the orders queue (2026-08-23)

**Slice built:** the first *staff-scoped* backend, so the admin console has real endpoints
to build against (before this, only customer/public APIs existed). Test-first: 13 new
tests, RED → GREEN, full suite 53 → **66 passing**.

### 14.1 Two kinds of login in one system — and why
- **Customers** log in by *phone + OTP* (`accounts`). **Staff** log in by
  *username + password*, so we reuse **Django's built-in `auth.User`** — it already hashes
  passwords and powers `/admin`. Rule of thumb: don't hand-roll password handling when the
  framework already does it safely.
- **What** `authenticate(request, username, password)` does (`django.contrib.auth`): checks
  the password hash and returns the `User`, or `None` for a bad password / unknown / inactive
  user. **Why** one function for all three: the caller shouldn't leak *which* part failed.

### 14.2 Token auth, mirrored
- `StaffToken` mirrors `accounts.AuthToken` but points at `auth.User`. After one password
  check we mint a random secret (`secrets.token_hex(20)`); the client then sends
  `Authorization: Token <key>` and never resends the password.
- `StaffTokenAuthentication` mirrors `CustomerTokenAuthentication`. Both use the keyword
  "Token"; each returns `None` ("not my key") when the key isn't in *its* table — so a
  customer key and a staff key never collide.

### 14.3 401 vs 403 — the distinction DRF makes for you
- **401 Unauthorized** = "I don't know who you are" (no valid credentials).
- **403 Forbidden** = "I know who you are, but you may not do this."
- Trick: the staff orders view lists BOTH authenticators. A *customer* token authenticates
  successfully (so DRF knows who you are) but fails the `IsStaff` permission → **403**. An
  anonymous request has no successful authenticator → **401**. DRF's `permission_denied()`
  picks the code automatically based on whether authentication succeeded.

### 14.4 A scoped vs an unscoped queryset — same model, opposite intent
- Customer `OrderViewSet`: `Order.objects.filter(customer=request.user)` — you see only
  YOUR orders. Staff `StaffOrderViewSet`: `Order.objects.all()` — the mill sees EVERY
  order. The permission class is what makes the unscoped version safe.

### 14.5 A status state-machine, guarded in the view
- Orders move PENDING → PACKED → SHIPPED → DELIVERED (+ CANCELLED from the early states).
  `ALLOWED_TRANSITIONS` is a dict of {from: {allowed to…}}. A `ChoiceField` rejects an
  unknown status (400) *before* the transition check; the map rejects a legal-but-wrong
  jump (e.g. DELIVERED → PENDING, also 400). Terminal states map to an empty set.

### 14.6 Reminder — apply the migration to Postgres
- Tests auto-migrate the throwaway SQLite DB. The dev/prod **Postgres** DB does NOT update
  until you run `python manage.py migrate` (adds the `staff_stafftoken` table).
- To actually sign in you also need a staff user:
  `python manage.py createsuperuser`  (a superuser has `is_staff=True`).

---

## 15. Admin app — the Orders queue (`jagagery-admin`, 2026-08-23)

**Slice built:** turned the static admin shell into a working, signed-in **Orders queue**
against the new `/api/staff/` endpoints. Added a test framework (there were none) — **16
passing tests** (`npm run test`); `npm run build` clean.

### 15.1 A token auth gate in React
- **What:** sign in once (`/api/staff/auth/login/`) → store the token in `localStorage`
  (`staffApi.ts`) → send `Authorization: Token <key>` on every later call. **Why localStorage:**
  it survives a page refresh, so staff stay signed in. `App.tsx` shows `<Login>` when there's
  no token, the console when there is.
- **401 vs 403, felt on the client:** `fetchOrders` throws a custom `AuthError` on 401/403 so
  the page can bounce the user back to sign-in, versus a plain `Error` for "couldn't load" that
  it shows inline. Same distinction we built on the backend, now consumed by the UI.

### 15.2 Routing with react-router
- `<BrowserRouter>` + `<Routes>`/`<Route>` map URLs to pages. A parent `<Route element={<Layout/>}>`
  with child routes gives every page the same sidebar; `<Outlet/>` is where the child renders.
  `<NavLink>` auto-adds an `active` class for the current URL. Nav items with no screen yet are
  rendered as disabled `<span class="soon">` — honest about what works.

### 15.3 Mirroring the backend state-machine (and why it's safe)
- `transitions.ts` copies the allowed PENDING→PACKED→SHIPPED→DELIVERED (+CANCELLED) map so the
  queue only shows buttons for LEGAL next moves. The backend still enforces the same rule, so
  the copy is a *convenience*, never the source of truth — they can't drift into an unsafe state.

### 15.4 Testing a React app — vitest + Testing Library
- **vitest** = the test runner (Vite-native, Jest-like API). **jsdom** = a fake browser DOM so
  components render without a real browser. **Testing Library** = renders a component and lets you
  query it the way a *user* sees it (`getByRole('button', { name: 'Packed' })`), not by internal
  detail. **user-event** simulates real clicks/typing.
- **Two testing shapes we used:**
  1. *Pure logic* (`transitions.test.ts`) — call a function, assert the return. Fast, no DOM.
  2. *Component* (`Orders.test.tsx`, `Login.test.tsx`) — `vi.mock('../staffApi')` replaces the
     network calls with fakes, then we render and assert what the user sees / that the right API
     call fired. `importOriginal` keeps the real `AuthError` class so `instanceof` still works.

---

## 16. Staff API, completed — the whole admin surface (2026-08-23)

Extended the `staff` app from "auth + orders" to the FULL set of endpoints the admin
console needs. Backend total **53 → 86 passing tests**.

### 16.1 New endpoints (all under /api/staff/, all IsStaff-gated)
- **products/** — lists drafts too (public catalog hides them); `products/<id>/publish/` and
  `/unpublish/` custom actions. Publish calls `Product.clean()` for catalog completeness;
  operational stock and evidence do not control catalog visibility.
- **batches/**, **inventory/** — record product-neutral lots and allocate existing variants.
- **lab-reports/**, **lot-origins/**, **production-steps/** — the compliance/provenance data.
  **Superseded 2026-08-25:** report clearance now enables certificate publication only; it is
  temporarily neutral to commerce sellability.
- **coupons/** — full CRUD for discount codes.

### 16.2 Concepts introduced
- **Custom actions on a ViewSet** (`@action(detail=True, methods=['post'])`): endpoints beyond
  the standard list/retrieve/create/update/destroy. `publish`/`unpublish` are verbs, not CRUD,
  so an action reads better than a raw field PATCH and gives catalog validation one boundary.
- **Picking mixins deliberately:** a ViewSet composes only the mixins it should allow.
  Inventory gets Update (adjust stock) but products do NOT get Create/Destroy here — the
  endpoint's shape encodes what staff may do.
- **A shared mixin** (`StaffAuthMixin`) holds the auth + permission config once; every staff
  CRUD viewset inherits it. DRY, and one place to change the security posture.
- **The operations loop is intentionally independent:** create/publish catalog → create lot →
  allocate a variant → clear evidence. Each step is a real staff endpoint covered by tests.

---

## 17. Admin console — every screen wired (jagagery-admin, 2026-08-23)

Turned the admin app into a full console: Orders (+detail), Products, Batches, Inventory,
Compliance, Discounts. **admin tests 16 → 24**; `npm run build` clean.

### 17.1 Killing boilerplate with a shared client + hook
- **`request<T>(path, init)`** in staffApi.ts is a generic authed fetch: it attaches the
  token, turns 401/403 into `AuthError`, other failures into an `Error` with the server's
  message, and parses JSON (204 → undefined). Every endpoint function is then a one-liner.
- **`useResource(loader, onAuthLost)`** is a hook that owns the loading/error/auth-lost
  states every list screen repeats. Pages say WHAT to load; the hook handles the rest.
  Gotcha learned: the loader must be a STABLE function (module-level, or `useCallback`),
  else the effect reloads forever. `onAuthLost` is stored in a ref for the same reason.

### 17.2 Nested routes + a detail page
- `<Route path="orders/:id">` + `useParams()` reads the id from the URL; the Orders queue
  links each code to `/orders/:id`. A parent `<Route element={<Layout/>}>` shares the shell.

### 17.3 The stock-clearance loop, now clickable end-to-end
- **Superseded 2026-08-25:** Products still publish independently, but Compliance clearance now
  controls certificate publication rather than inventory sellability. Lab-report operations
  remain available to the mill lead.

### 17.4 Testing note
- Interactive tests (mock the client, click, assert the call + re-render) on Products,
  Discounts, Inventory, Compliance; render/smoke tests on Batches and OrderDetail. Router
  screens are wrapped in `<MemoryRouter>` in tests.

---

## 18. Customer web — the ordering flow (jagagery-web, 2026-08-23)

Built the storefront's whole purchase path on the EXISTING customer endpoints: product
detail → bag → phone-OTP sign-in → checkout → confirmation → tracking. Added vitest;
**13 tests**; `npm run build` clean.

### 18.1 A client-side cart (why no backend cart?)
- The backend has no cart endpoint — checkout posts the whole item list at once. So the bag
  lives in React state + `localStorage` (a `CartProvider` context). Concept: **React Context**
  shares state (the bag) across pages without threading props through every component.
- Cart MONEY is split into a pure module (`cartMath.ts`) — `subtotal`/`shipping`/`grandTotal`
  are plain functions, unit-tested with no DOM. The server still recomputes all money on
  checkout (never trust the client); the client numbers are only a preview.

### 18.2 Phone-OTP sign-in on the customer side
- Two-step form: request a code (`/api/auth/otp/request/`), then verify it with the two DPDP
  consents (`/api/auth/otp/verify/`) → token stored in localStorage. Checkout & tracking send
  `Authorization: Token <key>`. Same token idea as staff, different login (phone vs password).

### 18.3 Checkout = one POST, server-authoritative
- We send only `items` + `address` (+ optional coupon/payment). The backend prices every line
  from the DB, applies the coupon, adds shipping, and returns the frozen order. The confirmation
  page reads it back by id; tracking reads the journey timeline.

### 18.4 Testing shapes reused
- Pure logic (cartMath), hook behaviour via `renderHook` + `act` (CartProvider), client with a
  mocked `fetch` (asserting the auth header + payload), and a page interaction (seed the bag in
  localStorage, render `<Bag>`, click +, assert the recomputed total).

---

## ✅ Milestone (2026-08-23): admin console + customer web ordering flow COMPLETE
Backend **86 tests** · admin **24 tests** · web **13 tests**. All three build clean.
Remaining for MVP: Flutter mobile screens, real payment/logistics/SMS providers, Wholesale.

---

## 19. Flutter mobile — the ordering flow (jagagery-mobile, 2026-08-23)

Extended the adaptive Home into the full purchase path: detail → bag → OTP → checkout →
confirmation → tracking. Only dependency stays `http`. **13 tests**; `flutter analyze` +
`flutter test` clean.

### 19.1 State without extra packages
- The bag is a `CartModel extends ChangeNotifier` — a single shared instance (`cart`).
  Screens rebuild via the built-in **`ListenableBuilder`** (no `provider` package needed).
  `notifyListeners()` is the "something changed, repaint" signal.
- Cart MONEY is pure top-level functions (`subtotal`/`shippingFor`/`grandTotal`), unit-tested
  with no widgets — same split we used on web. The server still owns the real totals.
- The auth token is a static field on `Api` for the session (persist later with
  `shared_preferences`). `Api` adds `Authorization: Token …` when signed in.

### 19.2 One adaptive root, shared brand
- `main.dart` picks `CupertinoApp` on iOS vs `MaterialApp` on Android (design 3e–3j). The
  deeper flow screens are Material, pushed with `MaterialPageRoute` — which provides a Material
  ancestor, so they render under the Cupertino root too. Pragmatic: build the flow once.

### 19.3 Dart specifics learned
- **Named constructors from JSON** (`Order.fromJson(Map…) : field = j['x'] as T`) — Dart's way
  of parsing, with explicit casts. Null-safe reads use `(j['x'] ?? default) as T`.
- `firstOrNull` is NOT built-in on `Iterable` (it needs `package:collection`) — used a plain
  `for` loop instead to keep deps minimal.
- API drift: `DropdownButtonFormField` takes `value:`, not `initialValue:`, in Flutter 3.32 —
  caught by `flutter analyze` before any test ran.

### 19.4 Widget testing
- Seed the shared `cart`, `pumpWidget(MaterialApp(home: BagScreen()))`, find by text, tap by
  tooltip (`find.byTooltip('Increase …')`), `pump()`, assert the recomputed total. `setUp`
  clears the global cart so tests don't leak into each other.

---

## ✅ Milestone (2026-08-23): ALL THREE CLIENTS feature-complete for MVP flows
Backend **86** · admin **24** · web **13** · mobile **13** tests. Everything builds/analyzes clean.
Left for MVP: real payment/logistics/SMS providers, Wholesale epic, persistence polish.

---

## 20. Design-parity contracts and deterministic demo data (2026-08-23)

### What changed
- Added backward-compatible columns for storefront proof (`subtitle`, `use_cases`,
  `nutrition`, rating/review totals) and lot operations (`pressed_kg`, `remaining_kg`,
  open/closed status). Existing rows receive safe defaults, so the migration does not
  delete or invalidate old data.
- Bound new order lines to a nullable `Batch`. This is the lot reservation snapshot:
  even if the product's current lot changes later, the certificate/tracking screen can
  still say exactly which lot was packed. Nullable keeps older order rows valid.
- Added `WholesaleQuote`, staff dashboard/lot-record read models, richer shipment contact/map
  fields, and public product/tracking proof. Business mutations remain in the API.

### Why read models help
The overview dashboard combines orders, payments, inventory and batches. Asking a React
screen to reconstruct those rules would duplicate business logic and require many requests.
`GET /api/staff/dashboard/` is a read model: one server-owned response shaped for that job.
The database tables stay normalized; only the JSON view is task-shaped.

### How `seed_demo` stays safe
`python manage.py seed_demo` runs inside `transaction.atomic()`. If any row fails, Django
rolls the whole command back. Stable natural identifiers (`sku`, `batch_code`, `order code`,
username) feed `update_or_create`, so a second run updates the same demo rows instead of
adding copies. It never calls `flush` and never deletes unrelated records.

### API contract and cross-client verification
The generated OpenAPI file is the hand-off between Django, both React apps and Flutter.
Contract tests prove fields and endpoint shapes first; each client then models only that
documented JSON. A migration drift check (`makemigrations --check --dry-run`) proves model
code and migration files agree before another developer runs `migrate` on PostgreSQL.

---

## 21. Durable first-admin signup for the mill console (2026-08-24)

### 21.1 What we built

- `POST /api/staff/auth/signup/` accepts a name, work email, username, password and
  confirmation. It creates a normal Django `User` with `is_staff=True` and
  `is_superuser=False`, returns `{token, user}`, and the React app enters the console.
- Migration `staff/0002_staffsignupgate.py` creates one `StaffSignupGate` row. That row is
  permanent evidence that the one-time setup was used; deleting or demoting its staff user
  cannot reopen anonymous registration.
- On an existing installation, the migration marks the gate claimed when a staff user is
  already present. This makes upgrades safe instead of accidentally exposing signup.

### 21.2 Why `atomic()` is necessary but not sufficient

`transaction.atomic()` groups the gate claim, user insert and token insert: all three commit,
or all three roll back. It prevents a half-created setup such as a staff account without its
token. But a transaction alone does **not** decide which of two simultaneous requests wins.

The rejected first attempt used `select_for_update()` on staff users. On a fresh database the
query returns no row, so there is nothing to lock; two requests could both continue. The fixed
gate uses one conditional SQL operation equivalent to:

```sql
UPDATE staff_staffsignupgate
SET claimed_at = NOW()
WHERE id = 1 AND claimed_at IS NULL;
```

The database reports how many rows changed. `1` means this request won; `0` means another
request already claimed setup, so Django returns `403`. The claim participates in the same
transaction, so a later user/token failure rolls it back and permits a safe retry.

### 21.3 How the password stays safe

- `validate_password(...)` runs Django's configured similarity, minimum-length, common and
  numeric-only checks.
- `User.objects.create_user(...)` stores a salted one-way hash, never the original password.
- Password inputs are write-only and absent from `StaffUserSerializer`; tests prove the raw
  value is neither stored nor returned. Signup creates staff access, not superuser bypass.

### 21.4 Frontend error and pending-state handling

The API client prefers server `detail`, otherwise converts DRF field keys into clear messages
such as `Password: This password is too common.` Its parser is intentionally shallow and
bounded. The accessible alert shows that message. After failure the form keeps name, email and
username but clears both password fields; native `required` validation prevents an empty retry.
While login or signup is pending, navigation to the other auth flow is disabled so late network
responses cannot race screens.
Because this one-time operation can commit before the browser receives or stores the response,
ambiguous network and storage failures direct the operator back to sign in instead of retrying.

### 21.5 Applying the database change

After pulling these files into a PostgreSQL environment, run:

```powershell
python manage.py migrate
```

`migrate` applies `0002_staffsignupgate`, creates the singleton row, and initializes it from
existing staff safely. No manual SQL is required.

---

## 22. Nested, transactional product creation (2026-08-24)

### 22.1 What the endpoint accepts

`POST /api/staff/products/` now accepts product details plus a required `variants` list.
A dedicated write serializer validates that nested input, while the existing read serializer
returns the canonical product shape. Separating read and write serializers keeps output-only
facts such as `id`, display labels, current lot, and publication state out of client control.

### 22.2 Why the server owns validation and draft state

HTML input limits make the form pleasant, but requests can bypass the browser. Django therefore
also checks the jaggery/form choices, pack size and money positivity, `mrp >= price`, and every
provided SKU's uniqueness. A blank SKU is normalized to database `NULL`, allowing several
products to omit it without storing misleading empty-string identifiers. `is_published` is not
a writable creation field: every new product is forced to draft and must later pass catalog
validation by retaining at least one active variant. Operational stock rules control sellability;
lab evidence is currently recorded independently.

### 22.3 Why one transaction wraps the nested write

The product and all its initial variants form one usable catalog unit. `transaction.atomic()`
means Django commits every row together or rolls every row back when any insert fails. Tests
simulate a failure on the second variant and prove neither the product nor first variant remains.
This is stronger than only validating first: it also protects against database failures and
last-moment uniqueness races during the actual writes.

### 22.4 How the React form handles nested errors

The API client walks DRF's bounded nested error shape and turns an error such as the second
variant's `sku` into `Variant 2 SKU: ...`. The form keeps every controlled input after a 400 so
the operator fixes only the bad value. A 401 or 403 becomes `AuthError`, which signs the app out
instead of leaving an expired session on a write screen.

The OpenAPI contract separately models those indexed nested errors and declares the allowed
variant-count and numeric boundaries. While a save is pending, inputs and navigation are disabled
so the visible form cannot drift away from the exact payload being committed.

---

## 23. Product-neutral lots and allocation-owned stock (2026-08-24)

### 23.1 What changed in the data model

`Product` and `ProductVariant` are reusable catalog definitions. `Batch` now records only the
physical lot: code, dates, production mass, remaining mass, state, provenance and evidence.
`InventoryItem` is the single relationship that says a quantity of one existing variant was
packed from one existing lot. The migration removes only `Batch.product`; it does not delete lots
or manufacture stock rows for legacy lots whose packaging is unknown.

### 23.2 Why publication and sellability are separate

Publication answers “may customers see this catalog entry?” and only requires an active variant.
Sellability answers “may this exact packaged stock be bought now?” An allocation is sellable only
when its product is published, its variant is active, quantity is positive, its lot is open,
already manufactured, and unexpired. Lab-report state is currently neutral to commerce.
`InventoryItem.objects.sellable()` keeps that rule in one place so catalog and checkout cannot
drift into different interpretations.

### 23.3 How availability and provenance are resolved

The public API keeps published products visible even when no stock qualifies. Each variant exposes
`is_available`, `available_quantity`, and a nullable `current_lot`. Current lot is the newest
sellable allocation, and all lot facts come through that allocation rather than a hidden direct
Product-to-Batch link. Prefetching the vetted allocations avoids one database query per product.

### 23.4 Why checkout locks inventory rows

Checkout runs in `transaction.atomic()` and uses `select_for_update()` before decrementing stock.
On PostgreSQL, the row lock makes competing checkouts wait, so both cannot spend the same packs.
If any later cart line is unavailable, Django rolls back every earlier decrement and creates no
partial order. Requests may draw from several eligible lots; each resulting `OrderItem` snapshots
the exact lot and price for traceability.

### 23.5 Boundary validation

The staff lot serializer rejects negative mass, expiry before manufacture, and remaining mass
above produced mass. Inventory creation rejects inactive variants, closed or expired lots,
duplicates, negative packs, and packaged weight above the lot's production mass. Existing legacy
rows survive the migration unchanged; validation applies when operators create or edit records.

### 23.6 Why allocation writes also lock the lot

Checking total allocated kilograms and saving a row must be one serialized operation. Without a
lot lock, two requests could both read the same free capacity, both pass validation, and together
exceed `pressed_kg`. Staff create/update now locks the Batch inside `transaction.atomic()` before
DRF validates and saves. Reduction-only edits remain possible for legacy inactive, closed,
expired, or over-cap allocations so operators can repair bad stock without increasing exposure.

### 23.7 Why lab validation remains even when evidence is commerce-optional

The staff report serializer still refuses the contradictory state `sulphur_detected=True` plus
`is_cleared=True`. That validation protects the meaning of a cleared report and the Certificate of
Origin even though missing, pending, cleared, and sulphur-positive reports currently produce the
same sellability result. Commerce safety continues to reject future-manufactured lots.

### 23.8 Why OpenAPI needs named response serializers

A generic OpenAPI `object` says nothing about its fields, so React and Flutter would be guessing
the contract even when the runtime JSON is correct. `CurrentLot`, `StaffLotRecord`, and
`StaffDashboard` now have explicit serializers used for schema generation. Their required,
nullable, string-decimal, nested-list, and alert fields are therefore machine-readable and are
protected by schema regression tests.

---

## 24. Temporarily optional lab evidence for commerce (2026-08-25)

### 24.1 What changed

Lab reports remain a complete, independently managed compliance feature, but they no longer decide
whether an inventory allocation may be sold. The shared queryset and the instance property now use
the same six commerce checks: published Product, active Variant, positive quantity, open Batch,
manufacture date not in the future, and expiry date not passed. No database field or API shape
changed, so no migration was needed.

### 24.2 Why the rule belongs in one shared queryset

Catalog availability and checkout must agree. If each endpoint reimplemented the rule, one could
show a pack as available while the other rejected it. `InventoryItem.objects.sellable()` is the
database-level source used by both paths, while `InventoryItem.is_sellable` mirrors it for a single
staff row. Tests exercise missing, pending, cleared, and sulphur-positive reports and require both
implementations to return the same result.

### 24.3 How optional proof is serialized safely

A sellable lot may now have no `LabReport`. The current-lot payload therefore returns `null` for
nullable measurements such as sulphur and moisture, and an empty string for optional text such as
the laboratory name. React and Flutter render those facts only when present; they never invent a
lab verdict. The Certificate of Origin is deliberately different and still returns 404 until a
report is cleared.

### 24.4 Red → green evidence

Tests were changed first. The focused backend run failed seven assertions under the old lab gate,
covering the model/query, public availability/current lot, staff status, and checkout. After only
the shared predicates changed, all 31 focused tests passed. Client tests likewise failed on the
obsolete sale-clearance wording before the admin, web, and mobile copy was updated.
