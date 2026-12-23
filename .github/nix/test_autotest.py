"""Check the guest's reporting without starting a VM."""
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
sys.path.insert(0, str(TOOLS))
from runner import RunnerNamespace, unit_workdir
from runner_results import ModuleResult, ReportingResult, ResultWriter, outcome
from runner_results import module_output


class Autotest(unittest.TestCase):
    def run_cases(self, cls):
        module = ModuleResult('testExample/example_test')
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(cls)
        module.discover([test.id() for test in suite])

        class Result(ReportingResult):
            def getDescription(self, test):
                return test.id()

            def emit(self, event, data):
                if event == 'finish':
                    module.finish(data)
                elif event == 'fixture':
                    module.fixtures.append(data)

        unittest.TextTestRunner(stream=StringIO(), resultclass=Result).run(suite)
        module.complete = True
        return module

    def test_body_and_cleanup(self):
        class Example(unittest.TestCase):
            def test_bad(self):
                self.addCleanup(lambda: 1 / 0)
                self.fail('body failed')

            def test_ok(self):
                pass

        result = self.run_cases(Example)
        self.assertEqual(result.counts(), (1, 1, 0))
        bad, good = result.tests.values()
        self.assertEqual(len(bad['details']), 2)
        self.assertIn('body failed', bad['details'][0])
        self.assertIn('ZeroDivisionError', bad['details'][1])
        self.assertEqual(good['status'], 'pass')

    def test_subtests_and_skips(self):
        class Example(unittest.TestCase):
            @unittest.skip('missing capability')
            def test_skip(self):
                pass

            def test_subtest(self):
                for i in range(2):
                    with self.subTest(index=i):
                        self.fail('failed')

        result = self.run_cases(Example)
        self.assertEqual(result.counts(), (0, 1, 1))
        skip, bad = result.tests.values()
        self.assertEqual(skip['details'], ['missing capability'])
        self.assertEqual(len(bad['details']), 2)

    def test_fixture_error(self):
        class Example(unittest.TestCase):
            def test_ok(self):
                pass

            @classmethod
            def tearDownClass(cls):
                raise ValueError('fixture failed')

        result = self.run_cases(Example)
        self.assertEqual(result.counts(), (1, 0, 0))
        self.assertFalse(result.successful())
        self.assertIn('fixture failed', result.fixtures[0]['details'][0])

    def test_incomplete_worker(self):
        result = ModuleResult('testExample/example_test')
        result.discover(['one', 'two', 'three'])
        result.finish({'name': 'one', 'status': 'pass', 'details': []})
        result.abort('two', 'time limit', 'timeout')
        self.assertEqual(result.counts(), (1, 1, 0))
        self.assertEqual([t['status'] for t in result.tests.values()],
                         ['pass', 'timeout', 'not_run'])
        self.assertEqual(result.report()['status'], 'fail')

    def test_exit_after_success(self):
        result = ModuleResult('testExample/example_test')
        result.discover(['one'])
        result.finish({'name': 'one', 'status': 'pass', 'details': []})
        result.complete = True
        result.abort(None, 'worker exited with status 7')
        self.assertFalse(result.successful())
        self.assertEqual(result.counts(), (1, 0, 0))

    def test_completion_marker(self):
        for done in (False, True):
            with tempfile.TemporaryFile(mode='w+') as records:
                reader, writer = os.pipe()
                with os.fdopen(reader, 'rb', 0) as pipe:
                    with os.fdopen(writer, 'wb', 0) as control:
                        stream = ResultWriter(records, control, 60)
                        stream.emit('discover', ['one'])
                        stream.emit('start', ('one', 3))
                        stream.emit('finish', outcome('one', 'pass'))
                        if done:
                            stream.emit('done')
                    ticks = list(iter(lambda: stream.receive(pipe), None))
                self.assertEqual([t[1] for t in ticks[:3]], [0, 3, 60])
                self.assertEqual(ticks[-1][2], done)
                result = ModuleResult('testExample/example_test')
                records.seek(0)
                result.read(records, len(ticks))
                self.assertEqual(result.successful(), done)
                self.assertEqual(result.report()['complete'], done)

    def test_replay_after_cleanup_error(self):
        records = StringIO('["discover", ["one"]]\n'
                           '["finish", {"name":"one","status":"pass","details":[]}]\n'
                           '["done", null]\n')
        result = ModuleResult('testExample/example_test')
        result.abort(None, 'Worker cleanup failed')
        result.read(records, 3)
        self.assertEqual(result.counts(), (1, 0, 0))
        self.assertEqual(result.fixtures[0]['details'], ['Worker cleanup failed'])
        self.assertFalse(result.successful())

    def test_large_result_and_interrupted_write(self):
        with tempfile.TemporaryFile(mode='w+') as records:
            reader, writer = os.pipe()
            with os.fdopen(reader, 'rb', 0) as pipe, os.fdopen(
                    writer, 'wb', 0) as control:
                # Fail immediately if the traceback goes through the pipe.
                os.set_blocking(writer, False)
                stream = ResultWriter(records, control, 60)
                stream.emit('discover', ['one', 'two'])
                detail = 'x' * (1024 * 1024)
                stream.emit('finish', outcome('one', 'fail', detail))
                stream.emit('start', ('two', None))
                self.assertTrue(all(stream.receive(pipe) for _ in range(3)))
                records.write('["finish", {')
                records.seek(0)
                result = ModuleResult('testExample/example_test')
                result.read(records, 3, 'timed out', 'timeout')
                self.assertEqual(result.tests['one']['details'], [detail])
                self.assertEqual(result.tests['two']['status'], 'timeout')
                self.assertFalse(result.complete)

    def test_same_unit_basename(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('a', 'b'):
                path = Path(tmp, 'unit', name, 'test-same')
                path.parent.mkdir(parents=True)
                path.touch(mode=0o755)
            args = RunnerNamespace(testhome=tmp, unit_tests='a/test-same,*/test-*',
                                   jobs=2, hw=None, start=None, monitor=None)
            self.assertEqual(args.worker_count(4), 2)
            args.jobs = None
            self.assertEqual(args.worker_count(4), 1)
            self.assertEqual(args.unit_paths(), {
                f'unit/{d}/test-same': str(Path(tmp, 'unit', d, 'test-same'))
                for d in ('a', 'b')})

    def test_private_unit_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp, 'src')
            (home / 'unit').mkdir(parents=True)
            cert = home / 'unit/cert-ca.pem'
            cert.write_text('original')
            names = ('unit/a/test-same', 'unit/b/test-same', 'unit/a/test-other',
                     '/opt/a/test-same')
            for name in names:
                cwd = unit_workdir(Path(tmp, 'work'), home, name)
                self.assertTrue(cwd.is_relative_to(Path(tmp, 'work')))
                self.assertTrue(str(cwd).endswith(name))
                self.assertFalse((cwd / 'state').exists())
                (cwd / 'state').touch()
                fixture = cwd / 'unit/cert-ca.pem'
                self.assertEqual(fixture.read_text(), 'original')
                fixture.write_text('changed')
            self.assertEqual(cert.read_text(), 'original')

    def test_stalled_printer(self):
        # A pipe with no reader draining it must not stall shutdown.
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            reader, writer = os.pipe()
            with os.fdopen(reader, 'rb'), os.fdopen(writer, 'w') as console:
                with patch.object(sys, '__stdout__', console):
                    with self.assertRaisesRegex(RuntimeError, 'printer'):
                        with module_output(tmp, timeout=0.2) as report:
                            report('x' * (4 * 1024 * 1024))

    def test_guest_exit_status(self):
        # Substitute a minimal guest for UML. A clean VM shutdown alone
        # does not imply the test run completed.
        with tempfile.TemporaryDirectory() as tmp:
            kernel = Path(tmp) / 'linux'
            for passed, code, expected in [(False, 0, 1), (True, 0, 0),
                                           (True, 7, 7)]:
                script = f'#!{sys.executable}\nimport sys, pathlib\n'
                if passed:
                    script += ('path = next(s.split("=", 1)[1] for s in sys.argv '
                               'if s.startswith("status_dir="))\n'
                               '(pathlib.Path(path) / "passed").touch()\n')
                kernel.write_text(script + f'sys.exit({code})\n')
                kernel.chmod(0o755)
                proc = subprocess.run([sys.executable, '-B', 'test-runner',
                                       '--runner', 'uml', '-k', str(kernel)],
                                      cwd=TOOLS, capture_output=True)
                self.assertEqual(proc.returncode, expected, proc.stderr)


if __name__ == '__main__':
    unittest.main()
