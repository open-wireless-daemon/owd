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

    def unit(self, log):
        (self.path / 'ci-tests').write_text('unit/test-example\n')
        (self.path / 'unit').mkdir(exist_ok=True)
        (self.path / 'unit/test-example.log').write_text(log)
        return runner.check_unit(self.path)

    def integration(self, console, results='test-example:PASS\n'):
        (self.path / 'results.txt').write_text(results)
        (self.path / 'console.log').write_text(console)
        return runner.check_integration(self.path, ['test-example'])

    def test_unit_pass(self):
        self.assertEqual(self.unit('1..1\nok 1 - example\n'), [])

    def test_skipped_sanitizer_failure(self):
        errors = self.unit('runtime error: invalid function call\n1..1\n'
                           'ok 1 - example # SKIP allow-failure\n')
        self.assertTrue(any('Sanitizer' in error for error in errors))
        self.assertTrue(any('skipped' in error for error in errors))

    def test_skipped_expensive_failure(self):
        self.assertTrue(self.unit('1..1\nok 1 - example # SKIP expensive\n'))

    def test_missing_unit_cases(self):
        self.assertTrue(self.unit('1..2\nok 1 - example\n'))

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
