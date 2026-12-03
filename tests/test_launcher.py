"""The ways the tool is started from outside the package keep working: the launcher in the repository folder, which
README commands, MCP settings and schedules name, and `fuck_data_brokers:main`, the entry point older packaging names."""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import fuck_data_brokers

from .support import FdbCase

LAUNCHER = Path(__file__).resolve().parent.parent / 'fuck_data_brokers.py'


def launch(*args, flags=('-I',), **options):
    """Run a fresh Python. -I: it sees nothing of this test run. Without it, it starts the way a person types
    `python fuck_data_brokers.py`, the script's own folder searched first; -S leaves out whatever is installed."""
    done = subprocess.run([sys.executable, *flags, *map(str, args)], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120, **options)
    return done.returncode, done.stdout + done.stderr


class LauncherTests(FdbCase):
    def test_the_launcher_in_the_repository_folder_runs_the_tool(self):
        code, said = launch(LAUNCHER, '--help')
        self.assertEqual(code, 0, said)
        self.assertIn('usage: fuck_data_brokers', said)
        code, said = launch(LAUNCHER, 'status')
        self.assertEqual(code, 0, said)
        self.assertIn('brokers_known', said)

    def test_the_old_entry_point_still_runs_the_command_line(self):
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(fuck_data_brokers.main(['status']), 0)
        self.assertIn('brokers_known', shown.getvalue())

    def test_importing_it_in_the_repository_folder_gives_the_package(self):
        code, said = launch('-c', 'import fuck_data_brokers as f; from fuck_data_brokers import registry; print(f.VERSION, registry.BUNDLED_LIST.exists())', flags=(), cwd=LAUNCHER.parent)
        self.assertEqual((code, said.strip()), (0, fuck_data_brokers.VERSION + ' True'))

    def launcher_alone(self):
        folder = Path(tempfile.mkdtemp(dir=self.folder.name))
        return Path(shutil.copy(LAUNCHER, folder / 'fuck_data_brokers.py'))

    def test_the_launcher_alone_says_what_is_missing_instead_of_a_traceback(self):
        code, said = launch(self.launcher_alone(), '--help', flags=('-S', '-E'))
        self.assertNotIn('Traceback', said, 'a person who downloaded one file gets a plain answer')
        self.assertNotEqual(code, 0)
        self.assertIn('pip install fuck-data-brokers', said)

    def test_the_launcher_alone_runs_a_copy_installed_with_pip(self):
        installed = Path(tempfile.mkdtemp(dir=self.folder.name)) / 'fuck_data_brokers'
        installed.mkdir()
        (installed / '__init__.py').write_text("def main(argv=None):\n    print('the installed copy ran')\n", encoding='utf-8')
        code, said = launch(self.launcher_alone(), '--help', flags=('-S',), env=dict(os.environ, PYTHONPATH=str(installed.parent)))
        self.assertEqual((code, said.strip()), (0, 'the installed copy ran'))
