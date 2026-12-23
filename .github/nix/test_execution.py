"""Check command execution under the Nix driver's terminal setup."""
from contextlib import redirect_stderr, redirect_stdout
import fcntl
import os
from pathlib import Path
import pty
import runpy
import select
import shlex
import subprocess
import sys
import tempfile
import termios
import time
import unittest


RUNNER = Path(__file__).with_name('run-tests.py').resolve()
run = runpy.run_path(str(RUNNER))['run']


class Execution(unittest.TestCase):
    def test_terminal_wrapper_in_background_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'console.log'
            command = [sys.executable, '-c',
                       'import fcntl, termios\n'
                       'fcntl.ioctl(0, termios.TIOCSCTTY, 1)\n'
                       'print("terminal-ready")']
            code = ('import runpy, sys\nfrom pathlib import Path\n'
                    f'run = runpy.run_path({str(RUNNER)!r})["run"]\n'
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
            self.assertEqual(result.stdout, 'terminal-ready\n')
            self.assertEqual(result.stdout, log.read_text())

    def test_timeout_kills_grandchild(self):
        code = """
import os, signal, time
if os.fork():
    os.wait()
else:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    print(os.getpid(), flush=True)
    time.sleep(5)
    print('survived', flush=True)
"""
        for terminal in (False, True):
            with self.subTest(terminal=terminal), \
                    tempfile.TemporaryDirectory() as tmp:
                log = Path(tmp) / 'console.log'
                with tempfile.TemporaryFile(mode='w+') as console, \
                        redirect_stdout(console), redirect_stderr(console):
                    status = run([sys.executable, '-c', code], log,
                                 deadline=time.monotonic() + 0.5,
                                 terminal=terminal)
                self.assertEqual(status, 124)
                pid, message = log.read_text().strip().split(maxsplit=1)
                self.assertEqual(message, 'CI timeout')
                try:
                    fd = os.pidfd_open(int(pid))
                except ProcessLookupError:
                    continue
                try:
                    # An exited but unreaped process also signals its pidfd.
                    self.assertTrue(select.select([fd], [], [], 1)[0])
                finally:
                    os.close(fd)


if __name__ == '__main__':
    unittest.main()
