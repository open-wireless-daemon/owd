"""Regression checks for false-green cases in the test runners."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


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

    def integration(self, console, results='test-example:PASS\n'):
        (self.path / 'results.txt').write_text(results)
        (self.path / 'console.log').write_text(console)
        return runner.check_integration(self.path, ['test-example'])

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

    def test_integration_pass(self):
        self.assertEqual(self.integration('| test-example | 2 | 0 | 0 | 1 |'),
                         [])

    def test_crash_only_in_daemon_log(self):
        directory = self.path / 'processes/test-example'
        directory.mkdir(parents=True)
        for marker in ['Aborting (signal 6) [/ci/owd/src/iwd]',
                       '++++++++ backtrace ++++++++']:
            with self.subTest(marker=marker):
                (directory / 'iwd').write_text('04:21:44.423555: ' + marker)
                errors = self.integration('| test-example | 2 | 0 | 0 | 1 |')
                self.assertTrue(any('IWD crash' in error for error in errors))

    def test_uncaught_setup_exception_with_other_passing_cases(self):
        self.assertTrue(self.integration('Example threw an uncaught exception'
                                         '\n| test-example | 2 | 0 | 0 | 1 |'))

    def test_empty_or_skipped_suite(self):
        for row in ['0 | 0 | 0', '1 | 0 | 1']:
            with self.subTest(row=row):
                self.assertTrue(self.integration(
                    f'| test-example | {row} | 1 |'))

    def test_incomplete_or_duplicate_suites(self):
        self.assertTrue(self.integration(''))
        row = '| test-example | 1 | 0 | 0 | 1 |\n'
        self.assertTrue(self.integration(row * 2))
        self.assertTrue(self.integration(row, results=''))

    def test_timeout_misreported_as_pass(self):
        self.assertTrue(self.integration(
            '| test-example | Timed out | Timed out | 0 | 1000 |'))


if __name__ == '__main__':
    unittest.main()
