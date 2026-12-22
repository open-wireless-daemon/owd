"""Check command execution under the Nix driver's terminal setup."""
import fcntl
import os
from pathlib import Path
import pty
import shlex
import subprocess
import sys
import tempfile
import termios
import unittest


class Execution(unittest.TestCase):
    def test_terminal_wrapper_in_background_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'console.log'
            runner = Path(__file__).with_name('run-tests.py').resolve()
            command = ['printf', 'terminal-ready']
            code = ('import runpy, sys\nfrom pathlib import Path\n'
                    f'run = runpy.run_path({str(runner)!r})["run"]\n'
                    f'sys.exit(run({command!r}, Path({str(log)!r}), '
                    'terminal=True))\n')
            # Like machine.execute(), keep the shell in the terminal's
            # foreground group while timeout creates another process group.
            shell = 'set -o pipefail; timeout 3 ' + shlex.join(
                [sys.executable, '-c', code]) + ' | cat'
            master, slave = pty.openpty()

            def acquire_terminal():
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)

            try:
                result = subprocess.run(
                    ['bash', '-c', shell], stdin=slave,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    start_new_session=True, preexec_fn=acquire_terminal,
                    timeout=10, text=True)
            finally:
                os.close(master)
                os.close(slave)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(result.stdout, 'terminal-ready')
            self.assertIn('\nterminal-ready\n', log.read_text())


if __name__ == '__main__':
    unittest.main()
