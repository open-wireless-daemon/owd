#!/usr/bin/env python3
"""Run the integration harness in an already booted NixOS test VM."""
from pathlib import Path
import runpy
import sys


def main():
    tools = Path.cwd() / 'tools'
    sys.path.insert(0, str(tools))
    import runner

    class GuestRunner(runner.RunnerAbstract):
        def stop(self):
            # The NixOS driver owns the VM's lifetime.
            pass

    args = runner.RunnerCoreArgParse().parse_args()
    # Reuse the harness setup, execution, cleanup and result reporting. NixOS
    # already mounted the guest filesystems; script(1) supplies its terminal.
    runner.Runner = lambda: GuestRunner(args)
    runpy.run_path(str(tools / 'run-tests'), run_name='__main__')


if __name__ == '__main__':
    main()
