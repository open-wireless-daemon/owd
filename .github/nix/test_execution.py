"""Check command execution under the Nix driver's terminal setup."""
from contextlib import ExitStack, nullcontext, redirect_stderr, redirect_stdout
import fcntl
from importlib.machinery import SourceFileLoader
import os
from pathlib import Path
import pty
import runpy
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import termios
import time
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


RUNNER = Path(__file__).with_name('run-tests.py').resolve()
run = runpy.run_path(str(RUNNER))['run']


class Execution(unittest.TestCase):
    def harness(self, tmp, run_autotest):
        # Guest libraries are not installed on the lint runner.
        tools = RUNNER.parents[2] / 'tools'
        libraries = ('dbus', 'dbus.mainloop', 'dbus.mainloop.glib',
                     'gi', 'prettytable', 'termcolor')
        modules = {name: Mock() for name in libraries}
        modules['gi.repository'] = Mock(GLib=Mock(IO_IN=1, IO_HUP=8, IO_ERR=4))
        harness = ModuleType('harness')
        argv = ['run-tests', '--log', tmp, '--compress-iwmon', '--timeout', '15']
        with patch.dict(sys.modules, modules), \
                patch.object(sys, 'argv', argv), \
                patch.object(sys, 'path', [str(tools)] + sys.path):
            SourceFileLoader('harness', str(tools / 'run-tests')).exec_module(harness)

        # Use real workers and compressors without mounting guest filesystems.
        harness.runner = Mock()
        harness.cgroup = lambda name: nullcontext(Path(tmp))
        harness.kernel_log = lambda args: nullcontext()
        harness.run_autotest = run_autotest
        ctx = harness.TestContext(harness.Process.testargs)
        ctx.report = Mock()
        ctx.directory = tmp
        return harness, ctx

    def test_monitor_pipe(self):
        def monitor_test(ctx, *args):
            process = harness.Process
            with ExitStack() as stack:
                process.cleanup_stack = stack
                script = ('import sys; print("x" * 1000000); '
                          'print("diagnostic", file=sys.stderr)')
                monitor = process([sys.executable, '-c', script], service=True,
                                  logfile='iwmon', log_pipe=ctx.iwmon_pipe)
                subprocess.Popen.wait(monitor, timeout=5)
                process.write_separators('\n====== test ======\n')
                self.assertFalse(monitor.process_io(monitor.pipe, 8))
                self.assertEqual(monitor.out, 'diagnostic\n')
            process.write_separators('after shutdown')

        with tempfile.TemporaryDirectory() as tmp:
            harness, ctx = self.harness(tmp, monitor_test)
            name = 'testA/one'
            harness.run_workers(ctx, [(tmp, name, None)])
            result = ctx.results[name]
            self.assertTrue(result.complete, result.fixtures)
            self.assertEqual(result.fixtures, [harness.outcome(
                'iwmon', 'error', 'iwmon exited unexpectedly (status 0)')])
            path = Path(tmp) / name / 'iwmon.zst'
            data = subprocess.check_output(['zstd', '-qdc', path])
            self.assertIn(b'x' * 1000000, data)
            self.assertIn(b'====== test ======', data)
            self.assertIn(b'diagnostic', data)
            self.assertNotIn(b'after shutdown', data)

    def test_monitor_timeout(self):
        def hang(ctx, *args):
            print(ctx.suite, file=ctx.iwmon_pipe, flush=True)
            ctx.emit('discover', [])
            signal.pause()

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            harness, ctx = self.harness(tmp, hang)
            workers = []
            for name in ('testA/one', 'testB/two'):
                ctx.results[name] = harness.ModuleResult(name)
                worker = harness.Worker(ctx, tmp, name, None)
                stack.callback(worker.close)
                self.assertTrue(select.select([worker.progress], [], [], 5)[0])
                self.assertFalse(worker.poll([worker.progress], time.monotonic()))
                workers.append(worker)

            # The second worker must not keep the first worker's pipe open.
            for worker in workers:
                self.assertTrue(worker.poll([], worker.deadline))
                worker.close()
                self.assertEqual(worker.result.fixtures, [])
                path = Path(tmp) / worker.name / 'iwmon.zst'
                data = subprocess.check_output(['zstd', '-qdc', path], text=True)
                self.assertEqual(data, path.parent.parent.name + '\n')

    def test_compressor_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness, ctx = self.harness(tmp, lambda *args: None)
            compressor = Path(tmp) / 'zstd'
            compressor.write_text(f'#!{sys.executable}\nimport sys\n'
                                  'sys.stdin.read()\nsys.exit(42)\n')
            compressor.chmod(0o755)
            with patch.dict(os.environ, PATH=tmp):
                harness.run_workers(ctx, [(tmp, 'testA/one', None)])
            self.assertEqual(ctx.results['testA/one'].fixtures, [harness.outcome(
                'testA/one', 'error', 'zstd exited with status 42')])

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
