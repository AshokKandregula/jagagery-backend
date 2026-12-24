"""Backup and restore: what they refuse and what they leave behind. PostgreSQL's tools are faked.

The real tools run in staff/backup_restore_tests.py.
"""

import subprocess
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase

from . import postgres_tools

LIVE = {
    'ENGINE': 'django.db.backends.postgresql', 'NAME': 'shop', 'USER': 'shop_user',
    'PASSWORD': 'not-a-real-password', 'HOST': 'db.example', 'PORT': '5432', 'OPTIONS': {},
}


class FakeTools:
    """Stands in for subprocess.run and remembers every call."""

    def __init__(self, fails=()):
        self.fails = fails
        self.calls = []

    def __call__(self, command, **options):
        self.calls.append((command, options))
        if command[0] in self.fails:
            return subprocess.CompletedProcess(command, 1, '', 'the server said no')
        for part in command:
            if part.startswith('--file='):
                Path(part.removeprefix('--file=')).write_bytes(b'dump')
        return subprocess.CompletedProcess(command, 0, '', '')


class BackupTestCase(SimpleTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.tools = FakeTools()
        self.use(patch.object(postgres_tools, 'live_database', return_value=LIVE))
        self.use(patch.object(postgres_tools.subprocess, 'run', self.tools))

    def use(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def test_the_password_is_not_on_the_command_line(self):
        self.back_up()
        command, options = self.tools.calls[0]
        self.assertNotIn(LIVE['PASSWORD'], ' '.join(command))
        self.assertEqual(options['env']['PGPASSWORD'], LIVE['PASSWORD'])

    def test_a_failed_or_unreadable_backup_leaves_no_file_and_is_logged(self):
        for tool in ('pg_dump', 'pg_restore'):
            self.tools.fails = (tool,)
            with self.subTest(tool), self.assertLogs('staff', 'ERROR'):
                with self.assertRaisesMessage(CommandError, 'the server said no'):
                    self.back_up()
            self.assertEqual(self.files(), [])

    def test_only_old_backups_of_this_database_are_removed(self):
        kept = ['notes.txt', 'other-20200101T000000Z.dump', 'shop-29990101T000000Z.dump']
        for name in [*kept, 'shop-20200101T000000Z.dump']:
            (self.folder / name).touch()
        self.back_up(keep_days=14)
        left = self.files()
        self.assertNotIn('shop-20200101T000000Z.dump', left)
        self.assertEqual(len(left), 4)
        self.assertLessEqual(set(kept), set(left))

    def test_old_backups_stay_when_the_new_one_fails(self):
        (self.folder / 'shop-20200101T000000Z.dump').touch()
        self.tools.fails = ('pg_dump',)
        with self.assertLogs('staff', 'ERROR'), self.assertRaises(CommandError):
            self.back_up()
        self.assertEqual(self.files(), ['shop-20200101T000000Z.dump'])

    def test_a_missing_folder_is_refused(self):
        with self.assertRaisesMessage(CommandError, 'does not exist'):
            call_command('backup_database', to=str(self.folder / 'nowhere'))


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
        [(command, _)] = self.tools.calls
        self.assertEqual(command[0], 'pg_restore')
        self.assertIn('--dbname=shop_copy', command)
        self.assertIn('--single-transaction', command)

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
        self.tools.fails = ('pg_restore',)
        with self.assertLogs('staff', 'ERROR'):
            with self.assertRaisesMessage(CommandError, 'the server said no'):
                self.restore('shop_copy')
