"""Restore a backup into a new, empty database. The live one is never touched.

To go back to a backup: restore it under a new name, look at it, then change DB_NAME.
"""

import re
from pathlib import Path

import psycopg
from django.core.management.base import BaseCommand, CommandError

from staff.postgres_tools import live_database, run_tool, server_options


def count_tables(name: str, database: dict) -> int:
    """How many tables of ours the named database holds."""
    try:
        with psycopg.connect(
            dbname=name, host=database['HOST'], port=database['PORT'], user=database['USER'],
            password=database['PASSWORD'], **database['OPTIONS'],
        ) as target:
            [count] = target.execute(
                'SELECT count(*) FROM information_schema.tables '
                "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')",
            ).fetchone()
    except psycopg.OperationalError as exc:
        raise CommandError(f'Cannot open the database {name}. Create it first: {exc}') from exc
    return count


class Command(BaseCommand):
    help = 'Restore a backup file into a new, empty database.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('backup', metavar='FILE')
        parser.add_argument('--into', required=True, metavar='DATABASE')

    def handle(self, *args, backup, into, **options):
        if not Path(backup).is_file():
            raise CommandError(f'There is no file {backup}.')
        database = live_database()
        # PostgreSQL's programs read a name with other characters as a connection of its own.
        if not re.fullmatch(r'\w+', into, re.ASCII):
            raise CommandError('Use only letters, digits and _ in the name of the new database.')
        if into == database['NAME']:
            raise CommandError(f'{into} is the live database. Restore into a new, empty one.')
        if count_tables(into, database):
            raise CommandError(f'{into} is not empty. Restore into a new, empty database.')
        run_tool([
            'pg_restore', *server_options(database), '--no-owner', '--no-privileges',
            '--single-transaction', f'--dbname={into}', backup,
        ], database)
        self.stdout.write(f'Restored into {into}. The live database was not changed.')
