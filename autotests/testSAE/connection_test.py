#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from hostapd import HostapdCLI
from medium import Medium, softmac_only
import testutil

class Test(unittest.TestCase):

    def validate_connection(self, wd, ssid, hostapd, expected_group,
                            before_connect=None):
        psk_agent = PSKAgent("secret123")
        wd.register_psk_agent(psk_agent)

        devices = wd.list_devices(1)
        self.assertIsNotNone(devices)
        device = devices[0]

        device.disconnect()

        network = device.get_ordered_network(ssid, full_scan=True)

        self.assertEqual(network.type, NetworkType.psk)

        if before_connect:
            before_connect()

        network.network_object.connect(wait=False)

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        wd.wait(2)

        testutil.test_iface_operstate(intf=device.name)
        testutil.test_ifaces_connected(if0=device.name, if1=hostapd.ifname)

        sta_status = hostapd.sta_status(device.address)

        self.assertEqual(int(sta_status["sae_group"]), expected_group)

        device.disconnect()

        condition = 'not obj.connected'
        wd.wait_for_object_condition(network.network_object, condition)

        wd.unregister_psk_agent(psk_agent)

    def test_SAE(self):
        self.hostapd.wait_for_event("AP-ENABLED")
        self.validate_connection(self.wd, "ssidSAE", self.hostapd, 19)

    def test_SAE_Group20(self):
        ssid = 'ssidSAE-20'
        self.hostapd.reconfigure(ssid, sae_groups='20')
        self.validate_connection(self.wd, ssid, self.hostapd, 20)

    @softmac_only('CMD_AUTHENTICATE needs the BSS in the kernel scan results')
    def test_SAE_after_full_scan(self):
        medium = Medium()

        # The scan has to leave the BSS in the kernel's scan results. Hide
        # the AP from any further scan, the connection then fails if the
        # kernel has to find the BSS again first.
        def hide_ap():
            # Only a few Beacons, losing more would look like beacon loss
            for prefix, times in (('50', None), ('80', 5)):
                rule = medium.rules.create()
                self.addCleanup(rule.remove)

                rule.source = medium.get_radio('rad0').addresses[0]
                rule.destination = medium.get_radio('rad2').addresses[0]
                rule.prefix = prefix
                rule.drop = True

                if times:
                    rule.match_times = times

                rule.enabled = True

        ssid = 'ssidSAE-FullScan'
        self.hostapd.reconfigure(ssid)
        self.validate_connection(self.wd, ssid, self.hostapd, 19,
                                    before_connect=hide_ap)

    def test_SAE_H2E(self):
        ssid = 'ssidSAE-H2E'
        self.hostapd_h2e.reconfigure(ssid, sae_groups='19')
        self.validate_connection(self.wd, ssid, self.hostapd_h2e, 19)

    def test_SAE_H2E_Group20(self):
        ssid = 'ssidSAE-H2E-20'
        self.hostapd_h2e.reconfigure(ssid, sae_groups='20')
        self.validate_connection(self.wd, ssid, self.hostapd_h2e, 20)

    def setUp(self):
        self.hostapd.default()
        self.wd = IWD(True)

    def tearDown(self):
        self.wd.clear_storage()
        self.wd = None

    @classmethod
    def setUpClass(cls):
        cls.hostapd = HostapdCLI(config='ssidSAE.conf')
        cls.hostapd_h2e = HostapdCLI(config='ssidSAE-H2E.conf')

    @classmethod
    def tearDownClass(cls):
        pass

if __name__ == '__main__':
    unittest.main(exit=True)
