#!/usr/bin/env python3
"""Summarize kernel diagnostics from the guest journal or serial log."""
from collections import Counter
from pathlib import Path
import re


def summarize(logs):
    journal = logs / 'test-logs/logs/journal.log'
    path = journal if journal.is_file() else logs / 'driver.log'
    if not path.is_file():
        return

    # Serial output includes the kernel's monotonic timestamp.
    prefix = r' kernel: ' if path == journal else r'machine # \[\s*[\d.]+\] '
    warning = re.compile(prefix + r'((?:WARNING:|BUG:|Oops:|KASAN:|UBSAN:|'
                         r'Kernel panic\b|general protection fault\b).*)')
    counts = Counter()
    with path.open(errors='replace') as source:
        for line in source:
            match = warning.search(line)
            if match:
                message = match[1].removesuffix('\x1b[0m')
                # Group reports at the same site across CPUs and processes.
                message = re.sub(r'^WARNING: CPU: .*? at ', '', message)
                counts[message] += 1

    if counts:
        print(f'\n### Kernel warnings ({counts.total()})\n')
        for message, count in counts.most_common(20):
            print(f'    {count} × {message[:300]}')
        print(f'\nSee `{path.relative_to(logs)}` for full traces.')


if __name__ == '__main__':
    summarize(Path('.ci-logs'))
