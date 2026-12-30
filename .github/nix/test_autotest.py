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

    def test_medium_marks(self):
        sys.path.insert(0, str(TOOLS.parent / 'autotests/util'))
        self.addCleanup(sys.path.pop, 0)
        import config
        import medium

        class Example(unittest.TestCase):
            def test_both(self):
                pass

            @medium.softmac_only('injects frames')
            def test_softmac(self):
                pass

            @medium.fullmac_only('firmware roams')
            def test_fullmac(self):
                pass

        @medium.softmac_only('needs Authenticate')
        class Softmac(unittest.TestCase):
            def test_one(self):
                pass

        load = unittest.defaultTestLoader.loadTestsFromTestCase
        tests = list(load(Example)) + list(load(Softmac))
        self.addCleanup(setattr, config, 'ctx', config.ctx)
        for kind, expected in [
                ('softmac', ['test_both', 'test_softmac', 'test_one']),
                ('fullmac', ['test_both', 'test_fullmac'])]:
            config.ctx = RunnerNamespace(args=RunnerNamespace(medium=kind))
            self.assertCountEqual([t._testMethodName for t in tests
                                   if medium.applies(t)], expected)

        # A test excluded from both media would be lost without notice
        class Base(unittest.TestCase):
            pass

        Base = medium.softmac_only('uses hwsim')(Base)

        class Inherited(Base):
            @medium.fullmac_only('firmware roams')
            def test_lost(self):
                pass

        @medium.fullmac_only('firmware roams')
        class Direct(unittest.TestCase):
            @medium.softmac_only('injects frames')
            def test_lost(self):
                pass

            @medium.fullmac_only('agrees with the class')
            def test_kept(self):
                pass

        kept, = [t for t in load(Direct) if t._testMethodName == 'test_kept']
        self.assertIsNone(medium.unreachable(kept))
        for kind in ('softmac', 'fullmac'):
            config.ctx = RunnerNamespace(args=RunnerNamespace(medium=kind))
            for cls in (Inherited, Direct):
                lost, = [t for t in load(cls)
                         if t._testMethodName == 'test_lost']
                # It applies to both media, so that it can fail on both
                self.assertTrue(medium.applies(lost))
                self.assertRegex(medium.unreachable(lost),
                                 'unreachable.*(softmac|fullmac) only')
            self.assertEqual(medium.applies(kept), kind == 'fullmac')

        # A mark must not hide an earlier one, wherever the two are made
        class Marked(Base):
            @medium.softmac_only('agrees with the base class')
            def test_agrees(self):
                pass

            def test_inherits(self):
                pass

        @medium.fullmac_only('firmware roams')
        class Subclass(Base):
            def test_inherited(self):
                pass

        class Stacked(unittest.TestCase):
            @medium.softmac_only('injects frames')
            @medium.fullmac_only('firmware roams')
            def test_both_marks(self):
                pass

            @medium.softmac_only('injects frames')
            @medium.softmac_only('needs Authenticate')
            def test_same_marks(self):
                pass

        self.assertEqual(vars(Base)['_medium_only'], (('softmac', 'uses hwsim'),))
        outcomes = {}
        for kind in ('softmac', 'fullmac'):
            config.ctx = RunnerNamespace(args=RunnerNamespace(medium=kind))
            for cls in (Marked, Subclass, Stacked):
                suite = medium.applicable_tests(load(cls))
                names = [t._testMethodName for t in suite]
                result = unittest.TestResult()
                suite.run(result)
                self.assertEqual(result.errors, [])
                failed = [t._testMethodName for t, _ in result.failures]
                for name in names:
                    outcomes.setdefault(name, []).append(
                            'unreachable' if name in failed else 'run')
                for _, text in result.failures:
                    self.assertRegex(text, r'softmac only \(.*\) and '
                                           r'fullmac only \(.*\)|fullmac only '
                                           r'\(.*\) and softmac only \(.*\)')

        self.assertEqual(outcomes, {
            'test_agrees': ['run'], 'test_inherits': ['run'],
            'test_same_marks': ['run'],
            'test_inherited': ['unreachable'] * 2,
            'test_both_marks': ['unreachable'] * 2 })

        with self.assertRaises(TypeError):
            medium.softmac_only('')
        with self.assertRaises(TypeError):
            medium.softmac_only(Example)

    def test_fullmac_features(self):
        sys.path.insert(0, str(TOOLS.parent / 'autotests/util'))
        self.addCleanup(sys.path.pop, 0)
        import medium
        from types import SimpleNamespace as Module

        self.assertEqual(medium.features(Module()), {})
        wanted = dict(rad0='ap_mlme', rad1=('fw_roam', '1x_offload'),
                      rad2=['y'])
        self.assertEqual(medium.features(Module(FULLMAC_FEATURES=wanted)),
                         dict(rad0=('ap_mlme',), rad1=('fw_roam', '1x_offload'),
                              rad2=('y',)))
        # Two names in one string would be two features to the driver
        # and one to the runner
        for bad in ('fw_roam', ['rad0'], {'rad0': ()}, {'rad0': ''},
                    {'rad0': (1,)}, {0: 'fw_roam'},
                    {'rad0': 'fw_roam,sae_offload'}, {'rad0': 'fw_roam '},
                    {'rad0': ('fw_roam', 'sae offload')}):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                medium.features(Module(FULLMAC_FEATURES=bad))

    def test_not_applicable_module(self):
        module = ModuleResult('testExample/example_test')
        with tempfile.TemporaryFile('w+') as records:
            for event in ('not_applicable', 'done'):
                print('["%s", null]' % event, file=records)
            records.seek(0)
            module.read(records, 2)
        self.assertTrue(module.not_applicable and module.complete)
        self.assertFalse(module.tests or module.fixtures)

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
