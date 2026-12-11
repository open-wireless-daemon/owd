#!/usr/bin/env python3
"""Kernel coverage on the baseline; complementary toolchains on latest."""
import json
from pathlib import Path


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
        suites = ['unit']
        if profile['arch'] == 'x86_64' and not profile['sanitizers']:
            suites.append('integration')
        for series in kernels:
            for suite in suites:
                rows.append(dict(profile, series=series, suite=suite))
    return {'include': rows}


if __name__ == '__main__':
    print(json.dumps(matrix(), separators=(',', ':')))
