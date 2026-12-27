#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD
from medium import Medium, softmac_only

class Test(unittest.TestCase):
    def connect_failure(self, ex):
        self.connect_error = ex.get_dbus_name()

    @softmac_only("The kernel SME scans for an expired BSS before authenticating")
    def test_disconnect_during_scan(self):
        medium = Medium()
        ap_address = medium.get_radio('rad0').addresses[0]

        wd = IWD(True)
        self.addCleanup(wd.stop)

        device = wd.list_devices(1)[0]
        ordered_network = device.get_ordered_network('ssidOpen')
        network = ordered_network.network_object

        # Without autoconnect no periodic scan refreshes the scan result
        device.disconnect()
        wd.wait_for_object_condition(device, 'not obj.scanning')

        # Nor do the AP's Beacons, which Linux 6.9 and later would use
        rule = medium.rules.create()
        self.addCleanup(rule.remove)
        rule.source = ap_address
        rule.drop = True
        rule.enabled = True

        # The kernel's SME ignores scan results older than 30 seconds
        wd.wait(32)

        # The kernel now scans for the BSS before it authenticates, which
        # takes 30 ms with mac80211_hwsim.  Let that scan find the BSS but
        # hold the authentication up, so that a disconnect which misses the
        # scan still finds the connection in progress.
        auth_rule = medium.rules.create()
        self.addCleanup(auth_rule.remove)
        auth_rule.source = ap_address
        auth_rule.prefix = 'b0'
        auth_rule.drop = True
        auth_rule.drop_ack = False
        auth_rule.enabled = True

        # Only drop the Beacons from here on
        rule.prefix = '80'

        self.connect_error = None
        network.connect(wait=False, error_handler=self.connect_failure)

        # iwd sends CMD_CONNECT right after it has handled Connect()
        condition = 'obj.state == DeviceState.connecting'
        wd.wait_for_object_condition(device, condition)

        device.disconnect()

        condition = 'obj.state == DeviceState.disconnected'
        wd.wait_for_object_condition(device, condition)
        self.assertEqual(self.connect_error, 'net.connman.iwd.Aborted')

        # The kernel must have given up on the first connection
        rule.enabled = False
        auth_rule.enabled = False

        network.connect()

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        device.disconnect()

        condition = 'obj.state == DeviceState.disconnected'
        wd.wait_for_object_condition(device, condition)

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
