#!/usr/bin/env python3
"""Isolated tests for zsh-plugin/agy.zsh using temporary homes and a fake agy."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ZSH = shutil.which('zsh') or '/bin/zsh'
PLUGIN = Path(__file__).resolve().parents[1] / 'agy.zsh'
FAKE_AGY = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

record = {
    'args': sys.argv[1:],
    'cwd': os.getcwd(),
    'env': dict(os.environ),
}
Path(os.environ['AGY_TEST_CALL']).write_text(json.dumps(record))
sys.exit(int(os.environ.get('AGY_TEST_EXIT', '0')))
'''


class AgyWrapperTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agy-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / 'home'
        self.workdir = self.root / 'work'
        self.bin = self.root / 'bin'
        self.home.mkdir(parents=True)
        self.workdir.mkdir()
        self.bin.mkdir()
        self.call = self.root / 'call.json'
        fake = self.bin / 'agy'
        fake.write_text(FAKE_AGY)
        fake.chmod(0o755)
        self.env = dict(os.environ)
        self.env.update(
            HOME=str(self.home),
            PATH=f'{self.bin}:{os.environ["PATH"]}',
            AGY_TEST_CALL=str(self.call),
        )

    def run_agy(self, *args, code=0, env=None, prelude='', postlude=''):
        script = f'{prelude}\nsource "$1"; shift; agy "$@"\nrc=$?\n{postlude}\nexit $rc\n'
        result = subprocess.run(
            [ZSH, '-f', '-c', script, 'test', str(PLUGIN), *args],
            cwd=self.workdir,
            env=self.env | (env or {}),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result

    def test_loads_gemini_dotenv_only_for_child_without_executing(self):
        gemini_dir = self.home / '.gemini'
        gemini_dir.mkdir()
        dotenv = gemini_dir / '.env'
        dotenv.write_bytes(
            b'# Leading comment\r\n'
            b'\n'
            b'PLAIN = value # trailing comment\r\n'
            b'EMPTY=\n'
            b'DOUBLE="a#b\\nc\\rd" # inline comment\n'
            b"SINGLE='a#b\\nc $HOME $(touch pwned)' # comment\n"
            b'LITERAL_CMD=$(touch pwned_cmd)\n'
            b'LITERAL_VAR=$HOME/sub\n'
            b'export IGNORED_EXPORT=nope\n'
            b'123INVALID=nope\n'
            b'UNCLOSED="broken\n'
            b'OVERRIDE=from_dotenv\n'
            b'LAST_NO_NEWLINE=done'
        )

        result = self.run_agy(
            '--help',
            '-v',
            '--',
            '',
            'arg with spaces',
            env={'INHERITED': 'keep', 'OVERRIDE': 'from_parent'},
            prelude='setopt BASH_REMATCH',
            postlude='printf "PARENT_PLAIN=%s|PARENT_OVERRIDE=%s\\n" "${PLAIN-UNSET}" "${OVERRIDE-UNSET}"',
        )

        record = json.loads(self.call.read_text())
        self.assertEqual(record['args'], ['--help', '-v', '--', '', 'arg with spaces'])
        self.assertEqual(record['cwd'], str(self.workdir))
        child_env = record['env']
        self.assertEqual(child_env['PLAIN'], 'value')
        self.assertEqual(child_env['EMPTY'], '')
        self.assertEqual(child_env['DOUBLE'], 'a#b\nc\rd')
        self.assertEqual(child_env['SINGLE'], 'a#b\\nc $HOME $(touch pwned)')
        self.assertEqual(child_env['LITERAL_CMD'], '$(touch pwned_cmd)')
        self.assertEqual(child_env['LITERAL_VAR'], '$HOME/sub')
        self.assertEqual(child_env['OVERRIDE'], 'from_dotenv')
        self.assertEqual(child_env['INHERITED'], 'keep')
        self.assertEqual(child_env['LAST_NO_NEWLINE'], 'done')
        self.assertNotIn('IGNORED_EXPORT', child_env)
        self.assertNotIn('123INVALID', child_env)
        self.assertNotIn('UNCLOSED', child_env)
        self.assertFalse((self.workdir / 'pwned').exists())
        self.assertFalse((self.workdir / 'pwned_cmd').exists())
        self.assertEqual(result.stdout.strip(), 'PARENT_PLAIN=UNSET|PARENT_OVERRIDE=from_parent')

    def test_missing_dotenv_still_runs_agy_and_propagates_exit_code(self):
        self.run_agy('run', code=23, env={'AGY_TEST_EXIT': '23'})
        record = json.loads(self.call.read_text())
        self.assertEqual(record['args'], ['run'])
        self.assertEqual(record['cwd'], str(self.workdir))

    def test_directory_at_dotenv_path_is_skipped(self):
        (self.home / '.gemini' / '.env').mkdir(parents=True)
        self.run_agy('--version')
        record = json.loads(self.call.read_text())
        self.assertEqual(record['args'], ['--version'])

    def test_missing_agy_binary_returns_127(self):
        self.run_agy('--version', code=127, env={'PATH': '/nonexistent'})


if __name__ == '__main__':
    unittest.main()
