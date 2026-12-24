"""Backup and restore: what they refuse and what they leave behind. PostgreSQL's tools are faked.

The real tools run in staff/backup_restore_tests.py.
"""

import subprocess
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

from . import postgres_tools

LIVE = {
    'ENGINE': 'django.db.backends.postgresql', 'NAME': 'shop', 'USER': 'shop_user',
    'PASSWORD': 'not-a-real-password', 'HOST': 'db.example', 'PORT': '5432',
    'OPTIONS': {'sslmode': 'require'},
}


class FakeTools:
    """Stands in for subprocess.run and remembers every call."""

    def __init__(self, fails=()):
        self.fails = fails
        self.calls = []
        self.prints = b''

    def __call__(self, command, **options):
        self.calls.append((command, options))
        if command[0] in self.fails:
            return subprocess.CompletedProcess(command, 1, b'', b'the server said no')
        for part in command:
            if part.startswith('--file=') and part != '--file=-':
                Path(part.removeprefix('--file=')).write_bytes(b'dump')
        return subprocess.CompletedProcess(command, 0, self.prints, b'')


class BackupTestCase(SimpleTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.tools = FakeTools()
        connection = SimpleNamespace(vendor='postgresql', settings_dict=LIVE)
        self.enterContext(patch.object(postgres_tools, 'connection', connection))
        self.enterContext(patch.object(postgres_tools.subprocess, 'run', self.tools))

    def files(self):
        return sorted(path.name for path in self.folder.iterdir())


class BackupDatabaseTests(BackupTestCase):
    def back_up(self, **options):
        out = StringIO()
        call_command('backup_database', to=str(self.folder), stdout=out, **options)
        return out.getvalue()

    def test_a_backup_is_one_file_that_only_its_owner_reads(self):
        output = self.back_up()
        [name] = self.files()
        self.assertRegex(name, r'^shop-\d{8}T\d{6}Z\.dump$')
        self.assertIn(name, output)
        self.assertEqual((self.folder / name).stat().st_mode & 0o077, 0)

    def test_the_password_and_the_encryption_go_through_the_environment(self):
        self.back_up()
        command, options = self.tools.calls[0]
        self.assertNotIn(LIVE['PASSWORD'], ' '.join(command))
        self.assertEqual(options['env']['PGPASSWORD'], LIVE['PASSWORD'])
        self.assertEqual(options['env']['PGSSLMODE'], 'require')

    def test_a_failed_or_unreadable_backup_leaves_no_file_and_is_logged(self):
        for tool in ('pg_dump', 'pg_restore'):
            self.tools.fails = (tool,)
            with self.subTest(tool), self.assertLogs('staff', 'ERROR'):
                with self.assertRaisesMessage(CommandError, 'the server said no'):
                    self.back_up()
            self.assertEqual(self.files(), [])

    def test_only_old_backups_of_this_database_are_removed(self):
        kept = ['notes.txt', 'other-20200101T000000Z.dump', 'shop-20260302T000000Z.dump']
        gone = ['shop-20260228T000000Z.dump', 'shop-20260227T000000Z.partial']
        for name in [*kept, *gone]:
            (self.folder / name).touch()
        now = datetime(2026, 3, 15, tzinfo=timezone.utc)
        with patch('staff.management.commands.backup_database.timezone.now', return_value=now):
            self.back_up(keep_days=14)
        self.assertEqual(self.files(), sorted([*kept, 'shop-20260315T000000Z.dump']))

    def test_keeping_backups_for_less_than_a_day_is_refused(self):
        (self.folder / 'shop-20200101T000000Z.dump').touch()
        for days in (0, -1):
            with self.assertLogs('staff', 'ERROR'), self.assertRaises(CommandError):
                self.back_up(keep_days=days)
        self.assertEqual(self.files(), ['shop-20200101T000000Z.dump'])

    def test_old_backups_stay_when_the_new_one_fails(self):
        (self.folder / 'shop-20200101T000000Z.dump').touch()
        self.tools.fails = ('pg_dump',)
        with self.assertLogs('staff', 'ERROR'), self.assertRaises(CommandError):
            self.back_up()
        self.assertEqual(self.files(), ['shop-20200101T000000Z.dump'])

    def test_a_missing_folder_or_a_full_disk_is_logged_too(self):
        with self.assertLogs('staff', 'ERROR'):
            with self.assertRaisesMessage(CommandError, 'does not exist'):
                call_command('backup_database', to=str(self.folder / 'nowhere'))
        with patch.object(Path, 'touch', side_effect=OSError('No space left on device')):
            with self.assertLogs('staff', 'ERROR'):
                with self.assertRaisesMessage(CommandError, 'No space left'):
                    self.back_up()


class RestoreDatabaseTests(BackupTestCase):
    def setUp(self):
        super().setUp()
        self.backup = self.folder / 'shop-20200101T000000Z.dump'
        self.backup.touch()

    def restore(self, into, tables=0):
        out = StringIO()
        with patch('staff.management.commands.restore_database.count_tables', return_value=tables):
            call_command('restore_database', str(self.backup), into=into, stdout=out)
        return out.getvalue()

    def test_a_backup_is_restored_all_or_nothing_into_the_named_database(self):
        self.assertIn('Restored into shop_copy', self.restore('shop_copy'))
        command, _ = self.tools.calls[-1]
        self.assertEqual(command[0], 'psql')
        self.assertLessEqual(
            {'--dbname=shop_copy', '--single-transaction', '--set=ON_ERROR_STOP=1'}, set(command),
        )

    def test_newer_tools_can_restore_into_an_older_server(self):
        line = b'SET transaction_timeout = 0;\n'
        self.tools.prints = b'SET lock_timeout = 0;\n' + line + b'a customer wrote:\n' + line
        self.restore('shop_copy')
        _, options = self.tools.calls[-1]
        self.assertEqual(
            options['input'], b'SET lock_timeout = 0;\na customer wrote:\n' + line,
        )

    def test_nothing_is_written_when_the_backup_cannot_be_read(self):
        self.tools.fails = ('pg_restore',)
        with self.assertRaises(CommandError):
            self.restore('shop_copy')
        self.assertEqual([command[0] for command, _ in self.tools.calls], ['pg_restore'])

    def test_the_live_database_is_never_restored_into(self):
        # pg_restore reads a name with "=" as a whole connection string.
        for name in ('shop', 'dbname=shop', 'postgresql://db.example/shop', ''):
            with self.subTest(name), self.assertRaises(CommandError):
                self.restore(name)
        self.assertEqual(self.tools.calls, [])

    def test_a_database_with_tables_is_refused(self):
        with self.assertRaisesMessage(CommandError, 'not empty'):
            self.restore('shop_copy', tables=3)
        self.assertEqual(self.tools.calls, [])

    def test_a_failed_restore_fails(self):
        self.tools.fails = ('psql',)
        with self.assertRaisesMessage(CommandError, 'the server said no'):
            self.restore('shop_copy')
