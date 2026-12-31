#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from hostapd import HostapdCLI
from medium import Medium
import testutil

class Test(unittest.TestCase):

    def test_incorrect_password(self):
        ssid = 'WPA2-WrongPassword'
        HostapdCLI(config='ssidWPA2.conf').reconfigure(ssid)
        wd = IWD(True)

        psk_agent = PSKAgent("InvalidPassword")
        wd.register_psk_agent(psk_agent)

        devices = wd.list_devices(1)
        self.assertIsNotNone(devices)
        device = devices[0]

        ordered_network = device.get_ordered_network(ssid)

        self.assertEqual(ordered_network.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

        with self.assertRaises(iwd.FailedEx):
            ordered_network.network_object.connect()

        wd.unregister_psk_agent(psk_agent)

    def test_deauth_after_connection(self):
        ssid = 'WPA2-Deauth'
        hostapd = HostapdCLI(config="ssidWPA2.conf")
        hostapd.reconfigure(ssid)
        wd = IWD(True, iwd_storage_dir='/tmp/deauth')

        psk_agent = PSKAgent("secret123")
        wd.register_psk_agent(psk_agent)

        devices = wd.list_devices(1)
        self.assertIsNotNone(devices)
        device = devices[0]

        ordered_network = device.get_ordered_network(ssid)

        self.assertEqual(ordered_network.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

        # Give the AP time to deauthenticate before association.
        medium = Medium()
        rule = medium.rules.create()
        self.addCleanup(rule.remove)
        rule.destination = medium.get_radio('rad0').addresses[0]
        rule.prefix = '00'  # Association Request
        rule.delay = 500
        rule.match_times = 1
        rule.enabled = True

        ordered_network.network_object.connect(wait=False)

        # FullMAC handles authentication without a separate MLME event.
        # Deauthenticate once the medium has held the Association Request.
        wd.wait_for_object_condition(rule, 'obj.match_times == 0', 3)
        hostapd.deauthenticate(device.address)

        device.wait_for_event("disconnected")

        wd.unregister_psk_agent(psk_agent)

if __name__ == '__main__':
    unittest.main(exit=True)
