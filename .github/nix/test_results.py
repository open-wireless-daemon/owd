"""Regression checks for false-green cases in the test runners."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    'runner', Path(__file__).with_name('run-tests.py'))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class Results(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def unit(self, results, log=''):
        (self.path / 'ci-tests').write_text('unit/test-example\n')
        (self.path / 'unit').mkdir(exist_ok=True)
        if log is not None:
            (self.path / 'unit/test-example.log').write_text(log)
        if results is not None:
            (self.path / 'unit/test-example.trs').write_text(results)
        return runner.check_unit(self.path)

    def module(self, name='testA/one', status='pass'):
        test = {'name': name + '.Test.test_one', 'status': status,
                'details': []}
        return {'name': name, 'status': 'pass', 'tests': [test],
                'fixtures': [], 'duration': 1.0, 'complete': True, 'discovered': 1}

    def integration(self, *modules, console='', kernel='6.12.1', name='testA/one'):
        data = {'version': 1, 'modules': modules}
        (self.path / 'results.json').write_text(json.dumps(data))
        (self.path / 'console.log').write_text(console)
        return runner.check_integration(self.path, [name], kernel)

    def test_unit_pass(self):
        results = (':global-test-result: PASS\n:recheck: no\n'
                   ':copy-in-global-log: no\n'
                   ':test-result: PASS\n:test-result: PASS\n')
        self.assertEqual(self.unit(results), [])

    def test_unit_sanitizer_failure(self):
        errors = self.unit(':global-test-result: PASS\n:test-result: PASS\n',
                           'runtime error: invalid function call\n')
        self.assertTrue(any('Sanitizer' in error for error in errors))

    def test_nonpassing_unit_case(self):
        for result in ('SKIP', 'FAIL', 'ERROR', 'XFAIL', 'XPASS'):
            with self.subTest(result=result):
                self.assertTrue(self.unit(':global-test-result: PASS\n'
                                          ':test-result: PASS\n'
                                          f':test-result: {result}\n'))

    def test_missing_unit_log(self):
        self.assertTrue(self.unit(':global-test-result: PASS\n'
                                  ':test-result: PASS\n', log=None))

    def test_incomplete_unit_results(self):
        for results in (None, '', ':global-test-result: PASS\n',
                        ':test-result: PASS\n',
                        ':global-test-result: ERROR\n:test-result: PASS\n'):
            with self.subTest(results=results):
                self.assertTrue(self.unit(results, '1..1\nok 1 - example\n'))

    def test_integration_modules(self):
        for name in ('testA', 'testB'):
            directory = self.path / name
            directory.mkdir()
            for file in ('test_one.py', 'other_test.py', 'helper.py'):
                (directory / file).touch()

        expected = runner.integration_modules(self.path)
        self.assertCountEqual(expected, ['testA/test_one', 'testA/other_test',
                                         'testB/test_one', 'testB/other_test'])

    def test_same_module_basename(self):
        names = ['testA/one', 'testB/one']
        modules = [self.module(name) for name in names]
        report = self.path / 'results.json'
        for status in ('pass', 'fail'):
            modules[0]['tests'][0]['status'] = status
            report.write_text(json.dumps({'version': 1, 'modules': modules}))
            errors = runner.check_report(report, names, '6.12.1')
            if status == 'pass':
                self.assertEqual(errors, [])
            else:
                self.assertEqual(errors, ['testA/one.Test.test_one: fail'])

    def test_integration_pass_without_console_table(self):
        self.assertEqual(self.integration(self.module()), [])
        self.assertEqual(self.integration(self.module(), console='| changed |'),
                         [])

    def test_not_applicable_modules(self):
        names = ['testA/one', 'testB/one']
        report = self.path / 'results.json'

        def check(**data):
            report.write_text(json.dumps({'version': 1, **data}))
            return runner.check_report(report, names, '6.12.1')

        mod = self.module()
        self.assertEqual(check(modules=[mod], not_applicable=['testB/one']),
                         [])
        # A module may not be dropped without saying so, counted twice,
        # or made up. A run which applies to nothing proves nothing.
        self.assertTrue(check(modules=[mod]))
        self.assertTrue(check(modules=[mod], not_applicable=[]))
        self.assertTrue(check(modules=[mod, self.module('testB/one')],
                              not_applicable=['testB/one']))
        self.assertTrue(check(modules=[mod],
                              not_applicable=['testB/one', 'testC/one']))
        self.assertTrue(check(modules=[], not_applicable=names))

    def test_missing_or_invalid_results(self):
        (self.path / 'console.log').write_text('| testA/one | 1 | 0 | 0 | 1 |')
        for text in (None, '', '{', 'null', '{}', '[1]', '{"version":2}',
                     '{"version":1,"modules":[null]}'):
            with self.subTest(text=text):
                if text is not None:
                    (self.path / 'results.json').write_text(text)
                self.assertTrue(runner.check_integration(
                    self.path, ['testA/one']))

    def test_incomplete_or_duplicate_modules(self):
        mod = self.module()
        self.assertTrue(self.integration())
        self.assertTrue(self.integration(mod, mod))
        self.assertTrue(self.integration(self.module('testB/one')))
        for field in ('complete', 'discovered'):
            self.assertTrue(self.integration({k: v for k, v in mod.items()
                                              if k != field}))
        for change in (dict(complete=False), dict(complete=1),
                       dict(discovered=2), dict(discovered=True)):
            self.assertTrue(self.integration(dict(mod, **change)))
        self.assertTrue(self.integration(dict(mod, tests=[])))
        self.assertTrue(self.integration(dict(mod, tests=mod['tests'] * 2)))
        self.assertTrue(self.integration(dict(mod, tests=[{}])))
        self.assertTrue(self.integration(dict(mod, status='not_run')))
        self.assertTrue(self.integration(dict(mod, status='fail')))
        self.assertTrue(self.integration(dict(mod, fixtures=[
            {'name': 'iwd', 'status': 'error', 'details': ['signal 9']}])))
        for status in ('timeout', 'error', 'not_run', 'fail', 'skip',
                       'expected_failure', 'unexpected_success', 'unknown'):
            with self.subTest(status=status):
                self.assertTrue(self.integration(self.module(status=status)))

    def test_capability_skip(self):
        name = 'testPSK-roam/chan_switch_test'
        mod = self.module(name, 'skip')
        case = mod['tests'][0]
        case['name'] = name + '.Test.test_channel_switch_during_roam'
        case['details'] = ['Channel switch during roam requires Linux 6.8']
        for kernel in ('6.1.0', '6.6.164'):
            self.assertEqual(self.integration(mod, kernel=kernel, name=name), [])
        for kernel in ('6.8.0', '7.3', 'invalid'):
            self.assertTrue(self.integration(mod, kernel=kernel, name=name))
        for field, value in [('details', ['missing iwd']), ('name', name + '.x')]:
            bad = dict(mod, tests=[dict(case, **{field: value})])
            self.assertTrue(self.integration(bad, kernel='6.6', name=name))

    def test_crash_only_in_daemon_log(self):
        directory = self.path / 'processes/test-example'
        directory.mkdir(parents=True)
        for marker in ['Aborting (signal 6) [/ci/owd/src/iwd]',
                       '++++++++ backtrace ++++++++']:
            with self.subTest(marker=marker):
                (directory / 'iwd').write_text('04:21:44.423555: ' + marker)
                errors = self.integration(self.module())
                self.assertTrue(any('IWD crash' in error for error in errors))

    def test_monitor_diagnostics(self):
        path = self.path / 'iwmon.zst'
        path.write_bytes(subprocess.check_output(['zstd', '-qc'], input=b'normal'))
        with patch.object(subprocess, 'run', wraps=subprocess.run) as run:
            self.assertEqual(self.integration(self.module()), [])
            self.assertNotIn('zstdgrep', [c.args[0][0] for c in run.call_args_list])

        for data, error in [(b'AddressSanitizer: failure', 'Sanitizer diagnostic'),
                            (b'Aborting (signal 6) [iwd]', 'IWD crash'),
                            (b'++++++++ backtrace ++++++++', 'IWD crash')]:
            with self.subTest(data=data):
                path.write_bytes(subprocess.check_output(['zstd', '-qc'], input=data))
                errors = self.integration(self.module())
                self.assertIn(f'{error} in iwmon logs', errors)
                self.assertTrue(any(e.startswith(f'{path}:1:') for e in errors), errors)

    def test_monitor_locations(self):
        paths = [self.path / 'processes' / name / 'iwmon.zst'
                 for name in ('testA/one', 'testB/one', 'testC/one')]
        traces = [b'ok\nAddressSanitizer: failure\n', b'clean\n',
                  b'ok\n\n++++++++ backtrace ++++++++\n']
        for path, data in zip(paths, traces):
            path.parent.mkdir(parents=True)
            path.write_bytes(subprocess.check_output(['zstd', '-qc'], input=data))
        errors = self.integration(self.module())
        self.assertIn(f'{paths[0]}:2:AddressSanitizer', errors)
        self.assertIn(f'{paths[2]}:3:++++++++ backtrace ++++++++', errors)
        self.assertFalse(any(str(paths[1]) in e for e in errors))

        # A successful search must not hide a damaged frame.
        paths[1].write_bytes(paths[1].read_bytes()[:-4])
        errors = runner.check_monitor_logs(paths)
        self.assertIn('Failed to decompress iwmon logs', errors)
        self.assertIn(f'{paths[0]}:2:AddressSanitizer', errors)

    def test_uncaught_callback(self):
        self.assertTrue(self.integration(
            self.module(), console='Traceback (most recent call last):'))


if __name__ == '__main__':
    unittest.main()
