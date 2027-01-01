#!/usr/bin/env python3
"""Run the test suites and check their results in the guest."""
from contextlib import ExitStack, suppress
from pathlib import Path
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time


JOBS = '-j8'
SANITIZER = re.compile(
    r'(AddressSanitizer|LeakSanitizer|UndefinedBehaviorSanitizer|'
    r'runtime error:|Sanitizer:DEADLYSIGNAL)')
IWD_CRASH = re.compile(r'Aborting \(signal [0-9]+\) \[|\+{8} backtrace \+{8}')


def run(command, log, cwd=None, *, deadline=None, terminal=False):
    with ExitStack() as stack:
        if terminal:
            # The harness claims stdin with TIOCSCTTY. Run it directly so
            # its process group is the one we can kill on timeout.
            master, stdin = os.openpty()
            stack.callback(os.close, master)
            stack.callback(os.close, stdin)
            # The NixOS driver streams stderr over its serial port.
            tee = stack.enter_context(subprocess.Popen(
                ['tee', str(log)], stdin=subprocess.PIPE, stdout=sys.stderr))
            output = tee.stdin
        else:
            stdin = subprocess.DEVNULL
            output = stack.enter_context(log.open('wb'))

        timeout = None if deadline is None else deadline - time.monotonic()
        if timeout is not None and timeout <= 0:
            output.write(b'CI timeout\n')
            return 124
        with subprocess.Popen(command, cwd=cwd, stdin=stdin, stdout=output,
                              stderr=subprocess.STDOUT,
                              start_new_session=True) as process:
            try:
                status = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                output.write(b'\nCI timeout\n')
                status = 124
    if terminal:
        return status or tee.returncode
    print(log.read_text(errors='replace'), flush=True)
    return status


def check_unit(tree):
    errors = []
    expected = (tree / 'ci-tests').read_text().split()
    if not expected:
        return ['No unit tests selected']
    for test in expected:
        log = tree / (test + '.log')
        if not log.is_file():
            errors.append(f'Missing unit log: {test}')
        elif SANITIZER.search(log.read_text(errors='replace')):
            errors.append(f'Sanitizer diagnostic: {test}')

        trs = tree / (test + '.trs')
        if not trs.is_file():
            errors.append(f'Missing unit results: {test}')
            continue
        # Automake can report an overall PASS despite skipped cases.
        lines = trs.read_text(errors='replace').splitlines()
        summary = [s for s in lines if s.startswith(':global-test-result:')]
        cases = {s for s in lines if s.startswith(':test-result:')}
        if (summary != [':global-test-result: PASS'] or
                cases != {':test-result: PASS'}):
            errors.append(f'Failed, skipped or incomplete test: {test}')
    return errors


def integration_modules(root):
    return [f'{path.parent.name}/{path.stem}'
            for path in root.glob('test*/*.py')
            if path.name.startswith('test') or path.name.endswith('test.py')]


def allowed_skip(test, kernel):
    # mac80211 gained channel switch support during roaming in Linux 6.8.
    version = re.match(r'(\d+)\.(\d+)(?:\.|-|$)', kernel)
    return (version is not None and tuple(map(int, version.groups())) < (6, 8)
            and test['name'] == 'testPSK-roam/chan_switch_test.'
                                'Test.test_channel_switch_during_roam'
            and test['details'] == ['Channel switch during roam requires Linux 6.8'])


def check_report(path, expected, kernel):
    errors = []
    try:
        report = json.loads(path.read_text())
        modules = report['modules']
        if type(report['version']) is not int or report['version'] != 1:
            return ['Unsupported integration report']
        if not isinstance(modules, list):
            return ['Unsupported integration report']
        # Modules without a test for this kind of radio are not run
        skipped = report.get('not_applicable', [])
        if (not expected or not modules or
                sorted([m['name'] for m in modules] + skipped) !=
                sorted(expected)):
            errors.append('Missing, unexpected or duplicate integration modules')

        for module in modules:
            name = module['name']
            tests = module['tests']
            if not isinstance(tests, list) or not tests:
                errors.append(f'Empty or invalid module: {name}')
                continue
            if (module['complete'] is not True or
                    type(module['discovered']) is not int or
                    module['discovered'] != len(tests) or
                    module['status'] != 'pass' or module['fixtures'] != []):
                errors.append(f'Failed or incomplete module: {name}')

            seen = set()
            for test in tests:
                case = test['name']
                if (not isinstance(case, str) or not case.startswith(name + '.')
                        or case in seen):
                    errors.append(f'Invalid or duplicate test in {name}')
                    continue
                seen.add(case)
                if test['status'] == 'pass' and test['details'] == []:
                    continue
                if test['status'] == 'skip' and allowed_skip(test, kernel):
                    continue
                errors.append(f"{case}: {test['status']}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(f'Invalid integration report: {exc}')
    return errors


def check_monitor_logs(paths):
    pattern = f'{SANITIZER.pattern}|{IWD_CRASH.pattern}'
    env = dict(os.environ, LC_ALL='C')
    # Pipe the decoded traces straight to grep. Read through EOF even on
    # a match so zstd can verify the checksum of every frame.
    with subprocess.Popen(['zstd', '-qdc', '--', *paths],
                          stdout=subprocess.PIPE) as decoder:
        with decoder.stdout:
            matches = subprocess.run(
                ['grep', '-aEo', pattern], env=env, stdin=decoder.stdout,
                stdout=subprocess.PIPE, text=True)
    errors = []
    if decoder.returncode:
        errors.append('Failed to decompress iwmon logs')
    if matches.returncode not in (0, 1):
        errors.append('Failed to check iwmon logs')
    if SANITIZER.search(matches.stdout):
        errors.append('Sanitizer diagnostic in iwmon logs')
    if IWD_CRASH.search(matches.stdout):
        errors.append('IWD crash in iwmon logs')
    if errors:
        # zstdgrep runs grep per file and can miss decompression failures.
        # Use it only to add filenames and line numbers to the first scan.
        try:
            locations = subprocess.run(
                ['zstdgrep', '-aEHno', pattern, *paths], env=env,
                stdout=subprocess.PIPE, text=True, errors='replace')
        except OSError as exc:
            errors.append(f'Failed to run zstdgrep: {exc}')
        else:
            errors.extend(locations.stdout.splitlines())
            if locations.returncode not in (0, 1):
                errors.append(f'zstdgrep exited with status {locations.returncode}')
    return errors


def check_integration(logs, expected, kernel=None):
    errors = check_report(logs / 'results.json', expected,
                          kernel or os.uname().release)
    # Exceptions in asynchronous callbacks can bypass unittest.
    console = (logs / 'console.log').read_text(errors='replace')
    if not errors and re.search(
            r'uncaught exception|Traceback \(most recent call last\)', console):
        errors.append('Uncaught integration exception')
    monitors = []
    for path in logs.rglob('*'):
        if not path.is_file() or path.name == 'results.json':
            continue
        if path.name == 'iwmon.zst':
            monitors.append(path)
            continue
        text = path.read_text(errors='replace')
        if SANITIZER.search(text):
            errors.append(f'Sanitizer diagnostic: {path}')
        if IWD_CRASH.search(text):
            errors.append(f'IWD crash: {path}')
    if monitors:
        errors.extend(check_monitor_logs(monitors))
    return errors


def main():
    suite, ell, owd = sys.argv[1:]
    root = Path('/ci')
    logs = root / 'logs'
    logs.mkdir(parents=True)
    shutil.copy2(root / 'kernel.config', logs / 'kernel.config')
    for name, source in [('ell', ell), ('owd', owd)]:
        tree = root / name
        shutil.copytree(source, tree, symlinks=True)
        for path in [tree, *tree.rglob('*')]:
            if not path.is_symlink():
                path.chmod(path.stat().st_mode | 0o200)
    errors = []
    os.environ.update(ASAN_OPTIONS='detect_leaks=1:halt_on_error=1',
                      UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1:' +
                      os.environ.get('UBSAN_OPTIONS', ''))
    deadline = time.monotonic() + int(os.environ['CI_SUITE_TIMEOUT'])
    if suite == 'unit':
        cap = int(next(line.split()[1] for line in
                       Path('/proc/self/status').read_text().splitlines()
                       if line.startswith('CapEff:')), 16)
        if not cap & (1 << 12):
            errors.append('CAP_NET_ADMIN unavailable')
        if run([str(root / 'ell/ci-capabilities')], logs / 'capabilities.log',
               deadline=deadline):
            errors.append('Missing required crypto capabilities')
        wrapper = root / 'all-tests'
        # ELL's D-Bus tests bind the same socket paths in /tmp.
        wrapper.write_text('#!/bin/sh -e\n'
                           'mount -t tmpfs -o mode=1777 tmpfs /tmp\n'
                           'exec "$@" --all\n')
        wrapper.chmod(0o755)
        for project in ['ell', 'owd']:
            tree = root / project
            if run(['make', '-k', JOBS, 'check',
                    f'LOG_COMPILER=unshare --mount {wrapper}'],
                   logs / f'{project}-check.log', cwd=tree, deadline=deadline):
                errors.append(f'{project}: make check failed')
            errors.extend(check_unit(tree))
            target = logs / project
            target.mkdir()
            for pattern in ['**/*.log', '**/*.trs']:
                for path in tree.glob(pattern):
                    dest = target / path.relative_to(tree)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, dest)
    else:
        tree = root / 'owd'
        python = os.environ['CI_PYTHON']
        expected = integration_modules(tree / 'autotests')
        if not expected:
            errors.append('No integration modules selected')
        (logs / 'processes').mkdir()
        command = [python, '-u', os.environ['CI_INTEGRATION_RUNNER'],
                   '--testhome', str(tree), '--autotests', 'test*',
                   JOBS, '--timeout', '600',
                   '--log', str(logs / 'processes'), '--compress-iwmon',
                   '--result-format', 'json',
                   '--result', str(logs / 'results.json')]
        # ELL runs this file against OWD too, on the default medium.
        if os.environ.get('CI_MEDIUM'):
            command += ['--medium', os.environ['CI_MEDIUM']]
        if run(command, logs / 'console.log', cwd=tree, deadline=deadline,
               terminal=True):
            errors.append('Integration runner failed')
        errors.extend(check_integration(logs, expected))
    for error in errors:
        print(error, file=sys.stderr)
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())
