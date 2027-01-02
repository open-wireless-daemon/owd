"""Start the test VM with one vCPU per allowed host CPU."""
import os


def start_vm(machine):
    cpus = sorted(os.sched_getaffinity(0))
    count = len(cpus)

    # The NixOS launcher appends QEMU_OPTS after its build-time -smp.
    opts = os.environ.get('QEMU_OPTS')
    os.environ['QEMU_OPTS'] = f'{opts or ""} -smp {count}'.lstrip()
    try:
        machine.start()
    finally:
        if opts is None:
            del os.environ['QEMU_OPTS']
        else:
            os.environ['QEMU_OPTS'] = opts

    machine.wait_for_unit('multi-user.target')

    # QEMU may run under a virtiofsd wrapper. Ask QEMU for its own
    # thread IDs, leaving the emulator and I/O threads unrestricted.
    vcpus = machine.qmp_client.send('query-cpus-fast')['return']
    threads = {v['cpu-index']: v['thread-id'] for v in vcpus}
    if (len(vcpus) != count or sorted(threads) != list(range(count)) or
            len(set(threads.values())) != count):
        raise RuntimeError(f'Expected {count} distinct vCPU threads, got {vcpus}')

    for index, cpu in enumerate(cpus):
        tid = threads[index]
        os.sched_setaffinity(tid, {cpu})
        print(f'Pinned vCPU {index} (thread {tid}) to host CPU {cpu}', flush=True)
