"""Write the whole database to one file, and remove backups that are too old.

Schedule it once a day and copy the file to another place: a backup on the same server
is lost with the server. It holds customers' names and addresses, so keep it private.
"""

import re
from datetime import datetime, timedelta, timezone as datetime_timezone
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from staff.postgres_tools import live_database, run_tool, server_options

STAMP = '%Y%m%dT%H%M%SZ'


class Command(BaseCommand):
    help = 'Back up the database to a file.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--to', required=True, metavar='FOLDER')
        parser.add_argument(
            '--keep-days', type=int, metavar='DAYS',
            help='After a good backup, remove backups of this database older than this.',
        )

    def handle(self, *args, to, keep_days=None, **options):
        folder = Path(to)
        if not folder.is_dir():
            raise CommandError(f'The folder {folder} does not exist.')
        if keep_days is not None and keep_days < 1:
            raise CommandError('--keep-days must be 1 or more.')
        database = live_database()
        now = timezone.now()
        backup = folder / f'{database["NAME"]}-{now.strftime(STAMP)}.dump'
        self._write(backup, database)
        self.stdout.write(f'Backup written: {backup}')
        if keep_days is not None:
            self._remove_older_than(now - timedelta(days=keep_days), folder, database['NAME'])

    def _write(self, backup, database):
        # Under another name until it is known to be readable, so half a file never looks done.
        unfinished = backup.with_suffix('.partial')
        try:
            unfinished.touch(mode=0o600)
            run_tool([
                'pg_dump', *server_options(database), '--format=custom', '--no-owner',
                '--no-privileges', f'--file={unfinished}', f'--dbname={database["NAME"]}',
            ], database)
            run_tool(['pg_restore', '--list', str(unfinished)], database)
            unfinished.replace(backup)
        finally:
            unfinished.unlink(missing_ok=True)

    def _remove_older_than(self, oldest, folder, name):
        for path in folder.iterdir():
            found = re.fullmatch(rf'{re.escape(name)}-(\d{{8}}T\d{{6}}Z)\.dump', path.name)
            if not found:
                continue
            written = datetime.strptime(found[1], STAMP).replace(tzinfo=datetime_timezone.utc)
            if written < oldest:
                path.unlink()
                self.stdout.write(f'Old backup removed: {path}')
