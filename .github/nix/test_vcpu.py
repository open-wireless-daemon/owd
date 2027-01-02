"""Check vCPU placement without changing the lint runner's affinity."""
from unittest import TestCase
from unittest.mock import Mock, call, patch

import vcpu


class Placement(TestCase):
    def setUp(self):
        self.enterContext(patch('builtins.print'))
        self.os = self.enterContext(patch.object(vcpu, 'os'))
        self.os.environ = {}
        self.os.sched_getaffinity.return_value = {1, 4}
        self.machine = Mock()
        self.machine.start.side_effect = self.record_options
        self.qmp = self.machine.qmp_client
        self.threads = [{'cpu-index': i, 'thread-id': 100 + i}
                        for i in (1, 0)]
        self.qmp.send.return_value = {'return': self.threads}

    def record_options(self):
        self.options = self.os.environ['QEMU_OPTS']

    def test_sparse_cpu_mask(self):
        vcpu.start_vm(self.machine)
        self.assertEqual(self.options, '-smp 2')
        self.assertNotIn('QEMU_OPTS', self.os.environ)
        self.qmp.send.assert_called_once_with('query-cpus-fast')
        self.os.sched_getaffinity.assert_called_once_with(0)
        self.assertEqual(self.os.sched_setaffinity.call_args_list, [
            call(100, {1}), call(101, {4})])

    def test_larger_host(self):
        self.os.environ['QEMU_OPTS'] = '-no-reboot'
        self.os.sched_getaffinity.return_value = set(range(8))
        self.threads.extend({'cpu-index': i, 'thread-id': 100 + i}
                            for i in range(2, 8))
        vcpu.start_vm(self.machine)
        self.assertEqual(self.options, '-no-reboot -smp 8')
        self.assertEqual(self.os.environ['QEMU_OPTS'], '-no-reboot')
        self.assertEqual(self.os.sched_setaffinity.call_args_list,
                         [call(100 + i, {i}) for i in range(8)])

    def test_missing_cpu(self):
        self.threads.pop()
        with self.assertRaises(RuntimeError):
            vcpu.start_vm(self.machine)
        self.os.sched_setaffinity.assert_not_called()

    def test_shared_thread(self):
        self.threads[0]['thread-id'] = self.threads[1]['thread-id']
        with self.assertRaises(RuntimeError):
            vcpu.start_vm(self.machine)
        self.os.sched_setaffinity.assert_not_called()
