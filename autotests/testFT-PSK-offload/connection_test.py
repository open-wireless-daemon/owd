#! /usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD
from iwd import NetworkType
from medium import Medium, fullmac_only
from hostapd import HostapdCLI
import testutil

FULLMAC_FEATURES = { 'rad0': 'ap_mlme', 'rad1': 'ap_mlme',
                     'rad2': ('fw_roam', 'psk_offload') }

@fullmac_only('The firmware does the 4-way handshake and the transition')
class Test(unittest.TestCase):
    def connected_to(self, hapd, other):
        hapd.wait_for_event('AP-STA-CONNECTED %s' % self.device.address)

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

        testutil.test_iface_operstate(self.device.name)
        testutil.test_ifaces_connected(hapd.ifname, self.device.name)
        testutil.test_ifaces_disconnected(other.ifname, self.device.name)

        bss = hapd.bssid.replace(':', '')
        condition = '"%s" in str(obj.connected_bss)' % bss
        self.wd.wait_for_object_condition(self.device, condition, max_wait=5)

    def test_roam(self):
        medium = Medium()
        station = medium.get_radio('rad2')
        ap0, ap1 = self.bss_hostapd

        network = self.device.get_ordered_network('TestFT', full_scan=True)
        self.assertEqual(network.type, NetworkType.psk)

        self.device.connect_bssid(ap0.bssid)
        self.connected_to(ap0, ap1)

        # The network only offers FT-PSK
        status = ap0.sta_status(self.device.address)
        self.assertEqual(status['AKMSuiteSelector'], '00-0f-ac-4')

        for target, old in ((ap1, ap0), (ap0, ap1)):
            medium.firmware_roam(station, target.bssid)
            self.connected_to(target, old)

            # 2 is Fast BSS Transition
            status = target.sta_status(self.device.address)
            self.assertEqual(status['auth_alg'], '2')

        self.device.disconnect()

        condition = 'not obj.connected'
        self.wd.wait_for_object_condition(network.network_object, condition)

    def setUp(self):
        self.wd = IWD(True)
        self.device = self.wd.list_devices(1)[0]

    def tearDown(self):
        self.wd.stop()
        self.wd = None

    @classmethod
    def setUpClass(cls):
        IWD.copy_to_storage('TestFT.psk')

        cls.bss_hostapd = [ HostapdCLI(config='ft-psk-ccmp-1.conf'),
                            HostapdCLI(config='ft-psk-ccmp-2.conf') ]

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()
        cls.bss_hostapd = None

if __name__ == '__main__':
    unittest.main(exit=True)
