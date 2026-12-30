#! /usr/bin/python3

import unittest
import sys, os

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from medium import Medium, fullmac_only, softmac_only, current, SOFTMAC
from hostapd import HostapdCLI
import testutil

FULLMAC_FEATURES = { 'rad3': 'pkt_loss' }

class Test(unittest.TestCase):
    def configure(self, ssid, **settings):
        self.ssid = ssid
        IWD.copy_to_storage('TestFT.psk', name=ssid + '.psk')
        for hapd in self.bss_hostapd:
            hapd.reconfigure(ssid, **settings)
        HostapdCLI.group_neighbors(*self.bss_hostapd)

    def check_transition(self, hapd, device, ft):
        # The APs offer WPA-PSK next to FT-PSK, and a roam without Fast
        # Transition looks the same from the station's side
        status = hapd.sta_status(device.address)

        self.assertEqual(status['AKMSuiteSelector'],
                            '00-0f-ac-4' if ft else '00-0f-ac-2')
        # 2 is Fast BSS Transition, 0 is Open System
        self.assertEqual(status['auth_alg'], '2' if ft else '0')

    def validate_connection(self, wd, ft, over_ds=False, pkt_loss=False):
        device = wd.list_devices(1)[0]

        ordered_network = device.get_ordered_network(self.ssid, full_scan=True)

        self.assertEqual(ordered_network.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

        self.assertFalse(self.bss_hostapd[0].list_sta())
        self.assertFalse(self.bss_hostapd[1].list_sta())

        device.connect_bssid(self.bss_hostapd[0].bssid)

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        self.bss_hostapd[0].wait_for_event('AP-STA-CONNECTED %s' % device.address)

        status = self.bss_hostapd[0].sta_status(device.address)
        self.assertEqual(status['AKMSuiteSelector'],
                            '00-0f-ac-4' if ft else '00-0f-ac-2')

        testutil.test_iface_operstate(device.name)
        testutil.test_ifaces_connected(self.bss_hostapd[0].ifname, device.name)
        testutil.test_ifaces_disconnected(self.bss_hostapd[1].ifname, device.name)

        if over_ds:
            self.rule0.enabled = True

        if pkt_loss:
            # Drop all data frames
            self.rule1.enabled = True
            # Set the current BSS signal lower so we have roam candidates
            self.rule2.enabled = True
            # Send 100 packets (to be dropped), should trigger beacon loss
            testutil.tx_packets(device.name, self.bss_hostapd[0].ifname, 100)
            device.wait_for_event('packet-loss-roam', timeout=60)
        else:
            device.roam(self.bss_hostapd[1].bssid)

        # Check that iwd is on BSS 1 once out of roaming state and doesn't
        # go through 'disconnected', 'autoconnect', 'connecting' in between
        from_condition = 'obj.state == DeviceState.roaming'
        to_condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_change(device, from_condition, to_condition)

        if pkt_loss:
            self.rule1.enabled = False
            self.rule2.enabled = False

        self.bss_hostapd[1].wait_for_event('AP-STA-CONNECTED %s' % device.address)
        self.check_transition(self.bss_hostapd[1], device, ft)

        testutil.test_iface_operstate(device.name)
        testutil.test_ifaces_connected(self.bss_hostapd[1].ifname, device.name)
        testutil.test_ifaces_disconnected(self.bss_hostapd[0].ifname, device.name)

        self.bss_hostapd[1].rekey(device.address)

        device.roam(self.bss_hostapd[0].bssid)

        # Check that iwd is on BSS 0 once out of roaming state and doesn't
        # go through 'disconnected', 'autoconnect', 'connecting' in between
        from_condition = 'obj.state == DeviceState.roaming'
        to_condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_change(device, from_condition, to_condition)

        self.bss_hostapd[0].wait_for_event('AP-STA-CONNECTED %s' % device.address)
        self.check_transition(self.bss_hostapd[0], device, ft)

        testutil.test_iface_operstate(device.name)
        testutil.test_ifaces_connected(self.bss_hostapd[0].ifname, device.name)
        testutil.test_ifaces_disconnected(self.bss_hostapd[1].ifname, device.name)

        self.bss_hostapd[0].deauthenticate(device.address)
        condition = 'obj.state == DeviceState.disconnected'
        wd.wait_for_object_condition(device, condition)

    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_psk(self):
        self.validate_connection(self.wd, ft=True)

    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_psk_over_ds(self):
        self.configure('TestFT-DS', ft_over_ds='1')
        self.validate_connection(self.wd, ft=True, over_ds=True)

    def test_reassociate_psk(self):
        self.configure('TestPSK-Reassociate', wpa_key_mgmt='WPA-PSK')
        self.validate_connection(self.wd, ft=False)

    @fullmac_only('vwifi rejects CONNECT while retaining the old association')
    def test_reassociate_rejected(self):
        self.configure('TestPSK-Rejected')
        device = self.wd.list_devices(1)[0]
        original, target = self.bss_hostapd
        device.get_ordered_network(self.ssid, full_scan=True)
        device.connect_bssid(original.bssid)
        original.wait_for_event('AP-STA-CONNECTED %s' % device.address)
        connected = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(device, connected)
        device.autoconnect = False
        old_bss = device.connected_bss

        # Like mwifiex returning -EALREADY, vwifi rejects CONNECT before
        # leaving the original AP if the reassociation request is lost.
        rule = Medium().rules.create()
        self.addCleanup(rule.remove)
        rule.source = device.address
        rule.prefix = '20'
        rule.drop = True
        rule.match_times = 1
        rule.enabled = True
        device.roam(target.bssid)
        self.wd.wait_for_object_condition(rule, 'obj.match_times == 0', 3)

        # The scan queues behind CONNECT, so iwd has handled the error
        # by the time it completes.
        device.get_ordered_network(self.ssid, full_scan=True)
        self.assertEqual(device.state, iwd.DeviceState.connected)
        self.assertEqual(device.connected_bss, old_bss)
        original.rekey(device.address)
        testutil.test_ifaces_connected(original.ifname, device.name)

        device.roam(target.bssid)
        roaming = 'obj.state == DeviceState.roaming'
        self.wd.wait_for_object_change(device, roaming, connected)
        target.wait_for_event('AP-STA-CONNECTED %s' % device.address)
        bss = target.bssid.replace(':', '')
        condition = '"%s" in str(obj.connected_bss)' % bss
        self.wd.wait_for_object_condition(device, condition, max_wait=5)
        testutil.test_ifaces_connected(target.ifname, device.name)
        device.disconnect()

    def test_roam_packet_loss(self):
        self.configure('TestPSK-PacketLoss')
        # A FullMAC station without handshake offload roams without
        # Fast Transition
        self.validate_connection(self.wd, ft=current() == SOFTMAC,
                                    pkt_loss=True)

    def tearDown(self):
        os.system('ip link set "' + self.bss_hostapd[0].ifname + '" down')
        os.system('ip link set "' + self.bss_hostapd[1].ifname + '" down')
        os.system('ip link set "' + self.bss_hostapd[0].ifname + '" up')
        os.system('ip link set "' + self.bss_hostapd[1].ifname + '" up')

        self.rule0.enabled = False
        self.rule1.enabled = False
        self.rule2.enabled = False

        for hapd in self.bss_hostapd:
            hapd.default()

        self.wd.stop()
        self.wd = None

    def setUp(self):
        self.ssid = 'TestFT'
        self.wd = IWD(True)

    @classmethod
    def setUpClass(cls):
        medium = Medium()

        IWD.copy_to_storage('TestFT.psk')

        cls.bss_hostapd = [ HostapdCLI(config='ft-psk-ccmp-1.conf'),
                            HostapdCLI(config='ft-psk-ccmp-2.conf') ]

        unused = HostapdCLI(config='ft-psk-ccmp-3.conf')
        unused.disable()

        rad0 = medium.get_radio('rad0')
        rad3 = medium.get_radio('rad3')

        cls.rule0 = medium.rules.create()
        cls.rule0.source = rad3.addresses[0]
        cls.rule0.bidirectional = True
        cls.rule0.signal = -2000
        cls.rule0.prefix = 'b0'
        cls.rule0.drop = True

        cls.rule1 = medium.rules.create()
        cls.rule1.source = rad3.addresses[0]
        # Only on the way to the first AP, or the handshake with the
        # second would be lost as well
        cls.rule1.destination = rad0.addresses[0]
        cls.rule1.prefix = '08'
        cls.rule1.drop = True

        cls.rule2 = medium.rules.create()
        cls.rule2.source = rad0.addresses[0]
        cls.rule2.signal = -7000

        cls.bss_hostapd[0].set_address('12:00:00:00:00:01')
        cls.bss_hostapd[1].set_address('12:00:00:00:00:02')

        HostapdCLI.group_neighbors(*cls.bss_hostapd)

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()
        cls.bss_hostapd = None
        cls.rule0.remove()
        cls.rule1.remove()
        cls.rule2.remove()

if __name__ == '__main__':
    unittest.main(exit=True)
