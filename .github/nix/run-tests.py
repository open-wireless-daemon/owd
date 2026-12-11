#!/usr/bin/env python3
"""Execute upstream tests; reject false passes without changing the harness."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys


ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
SANITIZER = re.compile(
    r'(AddressSanitizer|LeakSanitizer|UndefinedBehaviorSanitizer|'
    r'runtime error:|Sanitizer:DEADLYSIGNAL)')


def run(command, log, cwd=None):
    with log.open('w') as output:
        try:
            result = subprocess.run(command, cwd=cwd, stdout=output,
                                    stderr=subprocess.STDOUT, timeout=7200)
            status = result.returncode
        except subprocess.TimeoutExpired:
            output.write('\nCI timeout\n')
            status = 124
    print(log.read_text(errors='replace'), flush=True)
    return status


def check_unit(tree):
    errors = []
    expected = (tree / 'ci-tests').read_text().split()
    if not expected:
        return ['No unit tests selected']
    for test in expected:
        path = tree / (test + '.log')
        if not path.exists():
            errors.append(f'Missing unit log: {test}')
            continue
        log = path.read_text(errors='replace')
        results = re.findall(r'^(?:not )?ok\s+\d+\b.*$', log, re.M)
        plans = re.findall(r'^1\.\.(\d+)\s*$', log, re.M)
        if len(plans) != 1 or not results or int(plans[0]) != len(results):
            errors.append(f'Incomplete TAP: {test}')
        if re.search(r'^not ok\b|#\s*(SKIP|TODO)\b', log, re.M | re.I):
            errors.append(f'Failed or skipped test: {test}')
        if SANITIZER.search(log):
            errors.append(f'Sanitizer diagnostic: {test}')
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
        if path.is_file() and SANITIZER.search(
                path.read_text(errors='replace')):
            errors.append(f'Sanitizer diagnostic: {path}')
    return errors


def main():
    suite, ell, owd, kernel = sys.argv[1:]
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
    if suite == 'unit':
        cap = int(next(line.split()[1] for line in
                       Path('/proc/self/status').read_text().splitlines()
                       if line.startswith('CapEff:')), 16)
        if not cap & (1 << 12):
            errors.append('CAP_NET_ADMIN unavailable')
        if run([str(root / 'ell/ci-capabilities')], logs / 'capabilities.log'):
            errors.append('Missing required crypto capabilities')
        wrapper = root / 'all-tests'
        wrapper.write_text('#!/bin/sh\nexec "$@" --all\n')
        wrapper.chmod(0o755)
        for project in ['ell', 'owd']:
            tree = root / project
            if run(['make', '-k', '-j1', 'check', f'LOG_COMPILER={wrapper}'],
                   logs / f'{project}-check.log', cwd=tree):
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
        # Packaging adaptation only: use the declared Python environment.
        for name in ['test-runner', 'run-tests']:
            path = tree / 'tools' / name
            lines = path.read_text().splitlines(keepends=True)
            lines[0] = f'#!{python}\n'
            path.write_text(''.join(lines))
        expected = sorted(path.name for path in (tree / 'autotests').glob(
            'test*') if path.is_dir())
        if not expected:
            errors.append('No integration suites selected')
        (logs / 'processes').mkdir()
        os.environ['TMPDIR'] = '/ci/uml-tmp'
        Path('/ci/uml-tmp').mkdir()
        command = [python, 'tools/test-runner', '--runner', 'uml',
                   '--kernel', kernel, '--autotests', 'test*',
                   '--log', str(logs / 'processes'),
                   '--result', str(logs / 'results.txt')]
        if run(command, logs / 'console.log', cwd=tree):
            errors.append('Integration runner failed')
        errors.extend(check_integration(logs, expected))
    for error in errors:
        print(error, file=sys.stderr)
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())
