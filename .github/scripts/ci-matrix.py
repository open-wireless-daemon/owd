#!/usr/bin/env python3
"""Kernel coverage on the baseline; complementary toolchains on latest."""
import json
from pathlib import Path


def profile_id(*, suite, arch, cc, libc, sanitizers, series, medium):
    suffix = '-asan-ubsan' if sanitizers else ''
    # Only the integration tests use radios
    if suite == 'integration':
        suite += '-' + medium
    return f'{suite}-{arch}-{cc}-{libc}{suffix}-linux-{series}'


def matrix():
    pins = json.loads((Path(__file__).parent.parent /
                       'nix/kernels.json').read_text())
    latest = max(pins, key=lambda s: tuple(map(int, s.split('.'))))
    baseline = dict(arch='x86_64', cc='gcc', libc='glibc', sanitizers=False)
    profiles = [baseline, dict(baseline, arch='aarch64'),
                dict(baseline, cc='clang'), dict(baseline, libc='musl'),
                dict(baseline, cc='clang', sanitizers=True)]
    rows = []
    for profile in profiles:
        kernels = pins if profile == baseline else [latest]
        for series in kernels:
            suites = [('unit', 'softmac')]
            if profile['arch'] == 'x86_64':
                suites += [('integration', 'softmac'),
                           ('integration', 'fullmac')]
            for suite, medium in suites:
                row = dict(profile, series=series, suite=suite,
                           medium=medium)
                row['id'] = profile_id(**row)
                rows.append(row)
    if len({row['id'] for row in rows}) != len(rows):
        raise ValueError('Duplicate CI profile ID')
    return {'include': rows}


if __name__ == '__main__':
    print(json.dumps(matrix(), separators=(',', ':')))
