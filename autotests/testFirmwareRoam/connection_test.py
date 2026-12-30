#! /usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD
from iwd import NetworkType
from medium import Medium, fullmac_only
from hostapd import HostapdCLI
import testutil

FULLMAC_FEATURES = { 'rad4': 'fw_roam' }

@fullmac_only('The firmware decides to roam')
class Test(unittest.TestCase):
    def connect(self, ssid, kind, hapd, other):
        self.network = self.device.get_ordered_network(ssid, full_scan=True)
        self.assertEqual(self.network.type, kind)

        self.device.connect_bssid(hapd.bssid)
        self.connected_to(hapd, other)

    def connected_to(self, hapd, other):
        '''
            The station is connected to this access point and not the other
            one, and IWD says so.
        '''
        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

        hapd.wait_for_event('AP-STA-CONNECTED %s' % self.device.address)

        testutil.test_iface_operstate(self.device.name)
        testutil.test_ifaces_connected(hapd.ifname, self.device.name)
        testutil.test_ifaces_disconnected(other.ifname, self.device.name)

        bss = hapd.bssid.replace(':', '')
        condition = '"%s" in str(obj.connected_bss)' % bss
        self.wd.wait_for_object_condition(self.device, condition, max_wait=5)

    def roam(self, target, handshake_delay=0):
        self.device.clear_events()
        self.medium.firmware_roam(self.station, target.bssid,
                                    handshake_delay=handshake_delay)
        self.device.wait_for_event('fw-roaming')

    def disconnected(self):
        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(self.device, condition, max_wait=30)

        condition = 'not obj.connected'
        self.wd.wait_for_object_condition(self.network.network_object,
                                            condition)

    def roam_both_ways(self, ssid, kind, ap0, ap1):
        self.connect(ssid, kind, ap0, ap1)

        for target, old in ((ap1, ap0), (ap0, ap1)):
            self.roam(target)
            self.connected_to(target, old)

        self.device.disconnect()
        self.disconnected()

    def test_roam_psk(self):
        # IWD repeats the 4-way handshake with each new access point
        self.roam_both_ways('FwRoamPSK', NetworkType.psk, *self.psk)

    def test_roam_open(self):
        self.roam_both_ways('FwRoamOpen', NetworkType.open, *self.open)

    def test_roam_without_handshake(self):
        '''
            The new access point never starts the 4-way handshake. IWD
            gives up on the roam, and nothing of it is left to affect the
            next connection.
        '''
        ap0, ap1 = self.psk

        self.connect('FwRoamPSK', NetworkType.psk, ap0, ap1)

        self.roam(ap1, handshake_delay=None)
        self.device.wait_for_event('handshake-started')
        self.disconnected()

        self.device.connect_bssid(ap0.bssid)
        self.connected_to(ap0, ap1)

        self.device.disconnect()
        self.disconnected()

    def test_disconnect_during_roam(self):
        ap0, ap1 = self.psk

        self.connect('FwRoamPSK', NetworkType.psk, ap0, ap1)

        self.roam(ap1, handshake_delay=None)
        self.device.wait_for_event('handshake-started')
        self.device.disconnect()
        self.disconnected()

        self.device.connect_bssid(ap0.bssid)
        self.connected_to(ap0, ap1)

        self.device.disconnect()
        self.disconnected()

    def setUp(self):
        self.wd = IWD(True)
        self.device = self.wd.list_devices(1)[0]
        self.medium = Medium()
        self.station = self.medium.get_radio('rad4')

    def tearDown(self):
        self.wd.stop()
        self.wd = None

    @classmethod
    def setUpClass(cls):
        IWD.copy_to_storage('FwRoamPSK.psk')
        IWD.copy_to_storage('FwRoamOpen.open')

        cls.psk = [ HostapdCLI(config='psk-1.conf'),
                    HostapdCLI(config='psk-2.conf') ]
        cls.open = [ HostapdCLI(config='open-1.conf'),
                     HostapdCLI(config='open-2.conf') ]

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()
        cls.psk = None
        cls.open = None

if __name__ == '__main__':
    unittest.main(exit=True)
