"""Runs PostgreSQL's own programs against the database in the settings."""

import logging
import os
import subprocess

from django.core.management import CommandError
from django.db import connection

logger = logging.getLogger(__name__)


def live_database() -> dict:
    """The connection settings of the shop's database."""
    if connection.vendor != 'postgresql':
        raise CommandError('Only a PostgreSQL database can be backed up or restored.')
    return connection.settings_dict


def server_options(database: dict) -> list[str]:
    options = {'host': database['HOST'], 'port': database['PORT'], 'username': database['USER']}
    return ['--no-password', *(f'--{name}={value}' for name, value in options.items() if value)]


def run_tool(command: list[str], database: dict) -> None:
    """Run one program; the password travels in the environment, where other users cannot see it."""
    environment = {**os.environ, 'PGPASSWORD': database['PASSWORD'] or ''}
    sslmode = database['OPTIONS'].get('sslmode')
    if sslmode:
        environment['PGSSLMODE'] = sslmode
    try:
        done = subprocess.run(command, env=environment, capture_output=True, text=True)
    except FileNotFoundError as exc:
        logger.error('%s is not installed on this server.', command[0])
        raise CommandError(
            f"{command[0]} was not found. Install PostgreSQL's client programs.") from exc
    if done.returncode != 0:
        logger.error('%s failed. Run the command by hand to see why.', command[0])
        raise CommandError(f'{command[0]} failed: {done.stderr.strip()}')
