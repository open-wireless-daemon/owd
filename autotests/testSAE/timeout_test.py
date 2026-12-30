#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from medium import Medium
from hostapd import HostapdCLI
from config import ctx

class Test(unittest.TestCase):

    def validate_connection(self, wd):
        psk_agent = PSKAgent(["secret123", "secret123"])
        wd.register_psk_agent(psk_agent)

        devices = wd.list_devices(1)
        self.assertIsNotNone(devices)
        device = devices[0]

        network = device.get_ordered_network('ssidSAE')

        self.assertEqual(network.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(network.network_object, condition)

        network.network_object.connect()

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

    def check_missing_ack(self, match):
        self.hostapd.set_value('vendor_elements', 'dd0cf4f5e8050500000000000000')
        self.hostapd.reload()

        medium = Medium()
        rule = medium.rules.create()
        self.addCleanup(rule.remove)

        # An ACK uses the original frame's bytes with the radios reversed.
        rule.source = medium.get_radio('rad0').addresses[0]
        rule.ack_only = True
        rule.drop = True
        rule.prefix = 'b0'
        rule.match = match
        rule.match_offset = 26
        rule.match_times = 1
        rule.enabled = True

        wd = IWD(True)
        self.validate_connection(wd)
        self.assertEqual(rule.match_times, 0)

    def test_not_acked_commit(self):
        # Match the group 19 Commit after group negotiation.
        self.check_missing_ack('01 00 00 00 13 00')

    def test_sta_confirm_not_acked(self):
        self.check_missing_ack('02 00 00 00')

    def setUp(self):
        self.hostapd = HostapdCLI(config='ssidSAE.conf')
        self.hostapd.default()

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
