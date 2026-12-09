#!/usr/bin/env python3
"""Isolated lifecycle tests; never use real credentials or Codex processes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / 'mycodex.zsh'
FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
home = Path(os.environ['CODEX_HOME'])
record = {'args': sys.argv[1:], 'home': str(home), 'cwd': os.getcwd(),
          'sqlite': os.environ.get('CODEX_SQLITE_HOME'),
          'ordinary': os.environ.get('MYCODEX_TEST_ORDINARY'),
          'auth_env': [os.environ.get(k) for k in ('OPENAI_API_KEY', 'CODEX_API_KEY', 'CODEX_ACCESS_TOKEN')]}
Path(os.environ['MYCODEX_TEST_CALL']).write_text(json.dumps(record))
code = int(os.environ.get('MYCODEX_TEST_EXIT', '0'))
if code:
    sys.exit(code)
args = sys.argv[4:]
if args and args[0] in ('login', 'refresh'):
    temp = home / 'test-auth.tmp'
    temp.write_text('fixture credential')
    temp.chmod(0o600)
    temp.replace(home / 'auth.json')
elif args and args[0] == 'logout':
    (home / 'auth.json').unlink(missing_ok=True)
'''

class MycodexLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mycodex-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / 'home'
        self.shared = self.home / '.codex'
        self.store = self.home / '.config/codex'
        self.bin = self.root / 'bin'
        self.shared.mkdir(parents=True)
        self.store.mkdir(parents=True)
        self.bin.mkdir()
        (self.shared / 'config.toml').write_text('cli_auth_credentials_store = "file"\n')
        (self.shared / '.env').write_text('DO_NOT_EXECUTE=$(touch unexpected)\n')
        self.call = self.root / 'call.json'
        self.restarts = self.root / 'restarts'
        (self.bin / 'codex').write_text(FAKE_CODEX)
        (self.bin / 'codex').chmod(0o755)
        (self.bin / 'pkill').write_text('#!/bin/sh\nprintf "restart\\n" >> "$MYCODEX_TEST_RESTARTS"\n')
        (self.bin / 'pkill').chmod(0o755)
        self.env = dict(os.environ)
        for key in ('CODEX_HOME', 'CODEX_SQLITE_HOME', 'OPENAI_API_KEY', 'CODEX_API_KEY', 'CODEX_ACCESS_TOKEN'):
            self.env.pop(key, None)
        self.env.update(HOME=str(self.home), PATH=f'{self.bin}:{os.environ["PATH"]}',
                        MYCODEX_TEST_CALL=str(self.call), MYCODEX_TEST_RESTARTS=str(self.restarts))

    def run_cli(self, *args, code=0, answer='', env=None):
        result = subprocess.run(['zsh', '-f', '-c', 'source "$1"; shift; mycodex "$@"',
                                 'test', str(PLUGIN), *args], cwd=self.root,
                                env=self.env | (env or {}), input=answer, text=True,
                                capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result

    def credential(self, account):
        return self.store / account / 'auth.json'

    def assert_default_untouched(self):
        self.assertFalse((self.shared / 'auth.json').is_symlink())
        self.assertFalse((self.shared / 'auth.json').exists())
        self.assertFalse(self.restarts.exists())

    def test_native_auth_lock_stays_local(self):
        self.run_cli('new', 'alice')
        shared_lock = self.shared / 'auth.lock'
        local_lock = self.credential('alice').parent / 'auth.lock'
        shared_lock.write_text('shared lock')
        local_lock.write_text('local lock')
        self.run_cli('codex', '-auth', 'alice')
        self.assertFalse(local_lock.is_symlink())
        self.assertEqual(local_lock.read_text(), 'local lock')

    def test_new_logs_in_to_real_account_file_without_switch(self):
        self.run_cli('new', 'alice')
        auth = self.credential('alice')
        self.assertTrue(auth.is_file())
        self.assertFalse(auth.is_symlink())
        record = json.loads(self.call.read_text())
        self.assertEqual(record['args'], ['--no-daemon', '-c', 'cli_auth_credentials_store="file"', 'login'])
        self.assertEqual(record['home'], str(auth.parent))
        self.assertEqual((auth.parent / 'config.toml').resolve(), self.shared / 'config.toml')
        self.assertFalse((self.root / 'unexpected').exists())
        self.assert_default_untouched()

    def test_new_failure_can_retry(self):
        self.run_cli('new', 'alice', code=17, env={'MYCODEX_TEST_EXIT': '17'})
        self.assertFalse(self.credential('alice').exists())
        self.run_cli('new', 'alice')
        self.assertTrue(self.credential('alice').is_file())
        self.assert_default_untouched()

    def test_new_rejects_existing_credentials(self):
        self.run_cli('new', 'alice')
        self.credential('alice').write_text('keep fixture')
        self.run_cli('new', 'alice', code=1)
        self.assertEqual(self.credential('alice').read_text(), 'keep fixture')

    def test_set_switches_default_and_same_set_does_not_restart_again(self):
        self.run_cli('new', 'alice')
        self.run_cli('set', 'alice', answer='y\n')
        self.assertEqual((self.shared / 'auth.json').readlink(), self.credential('alice'))
        backups = list(self.shared.glob('auth.json.backup.*'))
        self.assertEqual(backups, [])
        self.run_cli('set', 'alice')
        self.assertEqual(self.restarts.read_text(), 'restart\n')

    def test_atomic_refresh_keeps_default_pointing_at_account(self):
        self.run_cli('new', 'alice')
        self.run_cli('set', 'alice', answer='y\n')
        self.run_cli('codex', 'refresh', '-auth', 'alice')
        self.assertEqual((self.shared / 'auth.json').resolve(), self.credential('alice'))
        self.assertFalse(self.credential('alice').is_symlink())

    def test_delete_inactive_account_does_not_switch_default(self):
        self.run_cli('new', 'alice')
        self.run_cli('delete', 'alice')
        self.assert_default_untouched()
        self.assertTrue(self.credential('alice').parent.is_dir())

    def test_unmanaged_account_directory_is_preserved(self):
        directory = self.store / 'alice'
        directory.mkdir()
        (directory / 'notes').write_text('keep')
        self.run_cli('new', 'alice', code=1)
        self.assertEqual(list(directory.iterdir()), [directory / 'notes'])

    def test_forwarding_environment_and_exit_status(self):
        self.run_cli('new', 'alice')
        self.run_cli('codex', 'exec', '-auth', 'alice', '-p', 'work', '--', '-auth', 'literal',
                     code=23, env={'MYCODEX_TEST_EXIT': '23', 'OPENAI_API_KEY': 'fixture',
                                   'CODEX_API_KEY': 'fixture', 'CODEX_ACCESS_TOKEN': 'fixture',
                                   'MYCODEX_TEST_ORDINARY': 'preserve', 'CODEX_SQLITE_HOME': '/tmp/custom-db'})
        record = json.loads(self.call.read_text())
        self.assertEqual(record['args'][3:], ['exec', '-p', 'work', '--', '-auth', 'literal'])
        self.assertEqual(record['auth_env'], ['', '', ''])
        self.assertEqual(record['ordinary'], 'preserve')
        self.assertEqual(record['sqlite'], '/tmp/custom-db')
        self.assertEqual(record['cwd'], str(self.root))
        self.assert_default_untouched()

    def test_duplicate_auth_and_auth_after_separator_are_rejected(self):
        self.run_cli('codex', '-auth', 'alice', '-auth', 'bob', code=2)
        self.run_cli('codex', '--', '-auth', 'alice', code=2)
        self.assertFalse(self.call.exists())

    def test_account_b_login_does_not_change_selected_account_a(self):
        self.run_cli('new', 'alice')
        self.run_cli('set', 'alice', answer='y\n')
        self.run_cli('new', 'bob')
        self.run_cli('codex', 'logout', '-auth', 'bob')
        self.assertEqual((self.shared / 'auth.json').resolve(), self.credential('alice'))
        self.assertTrue(self.credential('alice').is_file())
        self.assertFalse(self.credential('bob').exists())
        self.assertEqual(self.restarts.read_text(), 'restart\n')

    def test_custom_home_and_database_fallback(self):
        custom = self.home / 'custom-codex'
        self.shared.rename(custom)
        self.shared = custom
        self.run_cli('new', 'alice', env={'CODEX_HOME': str(custom)})
        record = json.loads(self.call.read_text())
        self.assertEqual(record['sqlite'], str(custom))
        self.assertEqual((self.credential('alice').parent / 'config.toml').resolve(), custom / 'config.toml')

    def test_info_lists_only_account_homes_without_writes(self):
        self.run_cli('new', 'alice')
        self.run_cli('codex', 'logout', '-auth', 'alice')
        self.run_cli('new', 'bob')
        (self.store / 'unrelated').mkdir()
        (self.store / 'old.auth.json').write_text('unused fixture')
        self.call.unlink()
        result = self.run_cli('info')
        self.assertEqual(result.stdout,
                         f'Codex home 授权: {self.shared / "auth.json"}（文件缺失或异常）\n'
                         f'CLI Codex home (alice): {self.store / "alice"}\n'
                         f'CLI Codex home (bob): {self.store / "bob"}\n')
        self.assertFalse(self.call.exists())
        self.assertFalse(self.credential('alice').exists())
        self.assertFalse((self.store / 'old').exists())

    def test_info_shows_resolved_default_auth_path_without_changes(self):
        self.run_cli('new', 'alice')
        self.run_cli('new', 'bob')
        self.run_cli('set', 'bob')
        self.call.unlink()
        default = self.shared / 'auth.json'
        inode = default.lstat().st_ino
        result = self.run_cli('info')
        self.assertEqual(result.stdout,
                         f'Codex home 授权: {self.credential("bob")}\n'
                         f'CLI Codex home (alice): {self.store / "alice"}\n'
                         f'CLI Codex home (bob): {self.store / "bob"}\n')
        self.assertEqual(default.lstat().st_ino, inode)
        self.assertEqual(default.readlink(), self.credential('bob'))
        self.assertEqual(self.restarts.read_text(), 'restart\n')
        self.assertFalse(self.call.exists())

    def test_info_labels_missing_selected_credentials(self):
        self.run_cli('new', 'alice')
        self.run_cli('set', 'alice')
        self.run_cli('codex', 'logout', '-auth', 'alice')
        result = self.run_cli('info')
        self.assertEqual(result.stdout.splitlines()[0],
                         f'Codex home 授权: {self.credential("alice")}（文件缺失或异常）')
        self.assertTrue((self.shared / 'auth.json').is_symlink())
        self.assertFalse(self.credential('alice').exists())

    def test_info_shows_plain_default_file_path_without_reading_contents(self):
        default = self.shared / 'auth.json'
        default.write_text('private fixture must not appear')
        result = self.run_cli('info')
        self.assertEqual(result.stdout, f'Codex home 授权: {default}\n')
        self.assertEqual(default.read_text(), 'private fixture must not appear')

    def test_lifecycle_never_creates_flat_credentials_or_compatibility_links(self):
        self.run_cli('new', 'alice')
        self.run_cli('new', 'bob')
        self.run_cli('set', 'alice')
        self.run_cli('codex', '-auth', 'bob')
        self.run_cli('codex', 'logout', '-auth', 'bob')
        self.run_cli('codex', 'login', '-auth', 'bob')
        self.run_cli('set', 'bob')
        self.assertEqual((self.shared / 'auth.json').readlink(), self.credential('bob'))
        self.assertFalse(self.credential('alice').is_symlink())
        self.assertFalse(self.credential('bob').is_symlink())
        self.run_cli('delete', 'alice')
        self.assertEqual(list(self.store.glob('*.auth.json*')), [])
        self.assertEqual(list(self.shared.glob('*.auth.json*')), [])
        self.assertEqual(list(self.shared.glob('auth.json.*')), [])

    def test_delete_active_account_keeps_records(self):
        self.run_cli('new', 'alice')
        self.run_cli('set', 'alice')
        marker = self.credential('alice').parent / 'keep-record'
        marker.write_text('keep')
        self.run_cli('delete', 'alice')
        self.assertFalse((self.shared / 'auth.json').is_symlink())
        self.assertFalse(self.credential('alice').exists())
        self.assertEqual(marker.read_text(), 'keep')
        self.assertEqual(self.restarts.read_text(), 'restart\nrestart\n')

    def test_set_preserves_unmanaged_default_without_scattered_backups(self):
        self.run_cli('new', 'alice')
        default = self.shared / 'auth.json'
        default.write_text('unmanaged fixture')
        self.run_cli('set', 'alice', code=1)
        self.assertFalse(default.is_symlink())
        self.assertEqual(default.read_text(), 'unmanaged fixture')
        self.assertEqual(list(self.shared.glob('auth.json.*')), [])
        self.assertFalse(self.restarts.exists())

    def test_shared_credential_backups_are_not_linked_into_account_home(self):
        (self.shared / 'old.auth.json.before-login.bak').write_text('unused fixture')
        (self.shared / 'auth.json.backup.fixture').write_text('unused default fixture')
        self.run_cli('new', 'alice')
        account = self.credential('alice').parent
        self.assertFalse((account / 'old.auth.json.before-login.bak').exists())
        self.assertFalse((account / 'auth.json.backup.fixture').exists())

    def test_account_auth_symlink_is_refused(self):
        self.run_cli('new', 'alice')
        target = self.credential('alice')
        old = self.store / 'alice.auth.json'
        target.rename(old)
        target.symlink_to(old)
        self.call.unlink()
        self.run_cli('codex', '-auth', 'alice', code=1)
        self.assertEqual(target.readlink(), old)
        self.assertTrue(old.is_file())
        self.assertFalse(self.call.exists())

    def test_legacy_credentials_are_not_automatically_imported(self):
        old = self.shared / 'alice.auth.json'
        old.write_text('old fixture')
        self.run_cli('codex', '-auth', 'alice', code=1)
        self.assertEqual(old.read_text(), 'old fixture')
        self.assertFalse(self.credential('alice').parent.exists())
        self.assertFalse(self.call.exists())

    def test_conflicting_shared_config_is_preserved(self):
        self.run_cli('new', 'alice')
        config = self.credential('alice').parent / 'config.toml'
        config.unlink()
        config.write_text('local config')
        self.call.unlink()
        self.run_cli('codex', '-auth', 'alice', code=1)
        self.assertEqual(config.read_text(), 'local config')
        self.assertFalse(self.call.exists())

    def test_failed_default_link_creation_restores_previous_selection(self):
        self.run_cli('new', 'alice')
        self.run_cli('new', 'bob')
        self.run_cli('set', 'alice')
        (self.bin / 'ln').write_text(
            '#!/bin/sh\ncase "$3" in */bob/auth.json) exit 1;; esac\nexec /bin/ln "$@"\n')
        (self.bin / 'ln').chmod(0o755)
        self.run_cli('set', 'bob', code=1)
        self.assertEqual((self.shared / 'auth.json').readlink(), self.credential('alice'))
        self.assertEqual(self.restarts.read_text(), 'restart\n')

if __name__ == '__main__':
    unittest.main(verbosity=2)
