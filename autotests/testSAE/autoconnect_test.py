#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from hostapd import HostapdCLI

class Test(unittest.TestCase):

    def validate_connection(self, ssid, hostapd, group, profile='default'):
        hostapd.reconfigure(ssid, sae_groups=group)
        IWD.copy_to_storage('profiles/ssidSAE.psk.' + profile, name=ssid + '.psk')
        wd = IWD(True)
        devices = wd.list_devices(1)
        self.assertIsNotNone(devices)
        device = devices[0]
        device.autoconnect = True

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        condition = 'obj.connected_network is not None'
        wd.wait_for_object_condition(device, condition)

        ordered_network = device.get_ordered_network(ssid)

        self.assertTrue(ordered_network.network_object.connected)

        device.disconnect()

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

    def test_SAE(self):
        self.validate_connection('ssidSAE-Autoconnect', self.hostapd, '19')

    def test_SAE_H2E(self):
        self.validate_connection('ssidSAE-H2E-Autoconnect', self.hostapd_h2e, '20')

    def test_SAE_H2E_password_identifier(self):
        self.validate_connection('ssidSAE-H2E-Identifier', self.hostapd_h2e,
                                 '20', profile='identifier')

    def tearDown(self):
        IWD.clear_storage()

    @classmethod
    def setUpClass(cls):
        cls.hostapd = HostapdCLI(config='ssidSAE.conf')
        cls.hostapd_h2e = HostapdCLI(config='ssidSAE-H2E.conf')

if __name__ == '__main__':
    unittest.main(exit=True)
