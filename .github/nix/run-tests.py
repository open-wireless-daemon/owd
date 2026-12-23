#!/usr/bin/env python3
"""Execute the test suites; reject false passes without changing the harness."""
from contextlib import ExitStack, suppress
from pathlib import Path
import os
import re
import shutil
import signal
import subprocess
import sys
import time


ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
SANITIZER = re.compile(
    r'(AddressSanitizer|LeakSanitizer|UndefinedBehaviorSanitizer|'
    r'runtime error:|Sanitizer:DEADLYSIGNAL)')
IWD_CRASH = re.compile(r'Aborting \(signal \d+\) \[|\+{8} backtrace \+{8}')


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


def check_integration(logs, expected):
    errors = []
    path = logs / 'results.txt'
    results = path.read_text().splitlines() if path.exists() else []
    if sorted(results) != sorted(f'{test}:PASS' for test in expected):
        errors.append('Incomplete or failing autotest results')
    console = ANSI.sub('', (logs / 'console.log').read_text(errors='replace'))
    if re.search(r'uncaught exception|Traceback \(most recent call last\)|'
                 r'\|\s*(Timed out|Exception)\s*\|', console):
        errors.append('Integration exception or timeout')
    # A PASS in results.txt does not prove any test methods actually ran.
    rows = re.findall(r'^\|\s*(test[^| ]+)\s*\|\s*(\d+)\s*\|'
                      r'\s*(\d+)\s*\|\s*(\d+)\s*\|', console, re.M)
    if sorted(row[0] for row in rows) != sorted(expected):
        errors.append('Missing or duplicate integration summary rows')
    for name, passed, failed, skipped in rows:
        if int(passed) == 0 or int(failed) or int(skipped):
            errors.append(f'Failed, skipped, or empty suite: {name}')
    for path in logs.rglob('*'):
        if not path.is_file():
            continue
        text = path.read_text(errors='replace')
        if SANITIZER.search(text):
            errors.append(f'Sanitizer diagnostic: {path}')
        if IWD_CRASH.search(text):
            errors.append(f'IWD crash: {path}')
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
        wrapper.write_text('#!/bin/sh\nexec "$@" --all\n')
        wrapper.chmod(0o755)
        for project in ['ell', 'owd']:
            tree = root / project
            if run(['make', '-k', '-j1', 'check', f'LOG_COMPILER={wrapper}'],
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
        expected = sorted(path.name for path in (tree / 'autotests').glob(
            'test*') if path.is_dir())
        if not expected:
            errors.append('No integration suites selected')
        (logs / 'processes').mkdir()
        command = [python, '-u', os.environ['CI_INTEGRATION_RUNNER'],
                   '--testhome', str(tree), '--autotests', 'test*',
                   '--timeout', '240',
                   '--log', str(logs / 'processes'),
                   '--result', str(logs / 'results.txt')]
        if run(command, logs / 'console.log', cwd=tree, deadline=deadline,
               terminal=True):
            errors.append('Integration runner failed')
        errors.extend(check_integration(logs, expected))
    for error in errors:
        print(error, file=sys.stderr)
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())
