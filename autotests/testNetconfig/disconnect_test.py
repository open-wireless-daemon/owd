#!/usr/bin/python3

import os
import sys
import unittest

sys.path.append('../util')
from hostapd import HostapdCLI
from iwd import IWD, PSKAgent


class Test(unittest.TestCase):
    def test_ap_disconnect_during_netconfig(self):
        hapd = HostapdCLI('ap-ns1.conf')
        self.addCleanup(hapd.reload)
        IWD.copy_to_storage('auto.psk', name='ap-ns1.psk')
        self.addCleanup(IWD.clear_storage)

        wd = IWD(True)
        self.addCleanup(wd.stop)
        wd.register_psk_agent(PSKAgent('secret123'))
        device = wd.list_devices(1)[0]
        network = device.get_ordered_network('ap-ns1').network_object

        # Without a DHCP server, Connect stays pending after association.
        replies = []
        network.connect(wait=False, reply_handler=lambda: replies.append(None),
                        error_handler=lambda e: replies.append(e.get_dbus_name()))
        device.wait_for_event('connecting (netconfig)')
        device.autoconnect = False
        self.assertEqual(replies, [])

        hapd.disable()
        device.wait_for_event('disconnected')
        wd.wait_for_object_condition(replies, 'len(obj) > 0', 5)
        self.assertEqual(replies, ['net.connman.iwd.Failed'])

    @classmethod
    def setUpClass(cls):
        os.environ['PATH'] = '/tmp/test-bin:' + os.environ['PATH']
        IWD.copy_to_storage('resolvconf', '/tmp/test-bin')


if __name__ == '__main__':
    unittest.main(exit=True)
