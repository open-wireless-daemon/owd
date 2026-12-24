#!/usr/bin/python3

import os
from pathlib import Path
import sys
import unittest

sys.path.append('../util')
from config import ctx
from hostapd import HostapdCLI
from iwd import IWD, PSKAgent
import testutil


class Test(unittest.TestCase):
    def test_retry_failed_removal(self):
        IWD.copy_to_storage('auto.psk', name='ap-ns1.psk')
        IWD.create_in_storage('ap-main.psk', '[Settings]\nAutoConnect=false\n'
                                            '[IPv4]\nAddress=192.168.2.10\n'
                                            '[IPv6]\nEnabled=false\n')
        wd = IWD(True)
        agent = PSKAgent(['secret123', 'secret123'])
        wd.register_psk_agent(agent)
        device = wd.list_devices(1)[0]
        dns = device.name + '.dns'
        domain = device.name + '.domain'
        connected = 'obj.state == DeviceState.connected'
        disconnected = 'obj.state == DeviceState.disconnected'

        device.get_ordered_network('ap-ns1').network_object.connect()
        wd.wait_for_object_condition(device, connected)
        entries = testutil.get_resolvconf_entries()
        self.assertEqual({dns, domain}, set(entries))

        # Fail the first deletion. The other key should still be removed.
        fail = Path('/tmp/resolvconf.fail-' + dns)
        fail.touch()
        device.disconnect()
        wd.wait_for_object_condition(device, disconnected)
        self.assertFalse(fail.exists())
        self.assertEqual({dns: entries[dns]}, testutil.get_resolvconf_entries())

        # A static connection without resolver settings leaves both keys
        # untouched until the next revert, which should retry only DNS.
        with open('/tmp/resolvconf.log') as log:
            log.seek(0, os.SEEK_END)
            device.get_ordered_network('ap-main').network_object.connect()
            wd.wait_for_object_condition(device, connected)
            device.disconnect()
            wd.wait_for_object_condition(device, disconnected)
            self.assertEqual(['-d ' + dns], log.read().splitlines())

        wd.unregister_psk_agent(agent)

    @classmethod
    def setUpClass(cls):
        os.environ['PATH'] = '/tmp/test-bin:' + os.environ['PATH']
        IWD.copy_to_storage('resolvconf', '/tmp/test-bin')
        ns = ctx.get_namespace('ns1')
        hapd = HostapdCLI('ap-ns1.conf')
        ns.start_process(['ip', 'addr', 'add', '192.168.1.1/17',
                          'dev', hapd.ifname]).wait()
        Path('/tmp/dhcpd.leases').touch()
        Path('/tmp/dhcpd.conf').write_text('option domain-name "example.test";\n' +
                                           Path('dhcpd.conf').read_text())
        ns.start_service(['dhcpd', '-f', '-d', '-cf', '/tmp/dhcpd.conf',
                          '-lf', '/tmp/dhcpd.leases', hapd.ifname])


if __name__ == '__main__':
    unittest.main(exit=True)
