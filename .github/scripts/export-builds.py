#!/usr/bin/env python3
"""Cache local outputs and a list of their public prerequisites."""
import json
from pathlib import Path
import subprocess


def split_closure(closure):
    local = {path for path, info in closure.items()
             if not any(sig.startswith('cache.nixos.org-1:')
                        for sig in info['signatures'])}
    public = {ref for path in local for ref in closure[path]['references']
              if ref not in local}
    return sorted(local), sorted(public)


def main():
    closure = json.loads(Path('.ci-logs/closure.json').read_text())
    local, public = split_closure(closure)
    cache = Path('.ci-cache')
    cache.mkdir(exist_ok=True)
    (cache / 'public-paths').write_text(''.join(p + '\n' for p in public))
    # Unlike nix copy, --export archives only the named paths.
    with (cache / 'local.nar').open('wb') as archive:
        subprocess.run(['nix-store', '--export', *local], stdout=archive,
                       check=True)


if __name__ == '__main__':
    main()
