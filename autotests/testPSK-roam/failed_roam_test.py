#! /usr/bin/python3

import unittest
import os, sys

sys.path.append('../util')
from iwd import IWD
from iwd import NetworkType, DeviceState
from medium import Medium, softmac_only
from hostapd import HostapdCLI
import testutil

class Test(unittest.TestCase):
    def configure(self, ssid, reject_ft=False):
        self.ssid = ssid
        IWD.copy_to_storage('TestFT.psk', name=ssid + '.psk')
        for hapd in self.bss_hostapd[:2]:
            hapd.reconfigure(ssid)
        # Without local generation the last AP cannot get keys from its peers.
        self.bss_hostapd[2].reconfigure(ssid,
                        ft_psk_generate_local='0' if reject_ft else '1')
        HostapdCLI.group_neighbors(*self.bss_hostapd)
        self.wd = IWD(True)

    def connect(self, wd, device, hostapd):
        ordered_network = device.get_ordered_network(self.ssid, full_scan=True)

        self.assertEqual(ordered_network.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

        device.connect_bssid(hostapd.bssid)

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        hostapd.wait_for_event('AP-STA-CONNECTED %s' % device.address)

        testutil.test_iface_operstate(device.name)
        testutil.test_ifaces_connected(hostapd.ifname, device.name)

    def verify_roam(self, wd, device, prev, new):
        # The roam may have finished by the time we see the roaming event.
        device.wait_for_event('connected')
        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        new.wait_for_event('AP-STA-CONNECTED %s' % device.address)

        testutil.test_iface_operstate(device.name)
        testutil.test_ifaces_connected(new.ifname, device.name)
        testutil.test_ifaces_disconnected(prev.ifname, device.name)

    # FT-over-Air failure, should stay connected
    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_over_air_failure(self):
        self.configure('TestFT-AirFailure')
        self.rule2.enabled = True
        # Keep BSS 2 above the roam threshold once we reach it.
        self.rule_bss2.signal = -6000
        self.rule_bss2.enabled = True

        device = self.wd.list_devices(1)[0]

        self.connect(self.wd, device, self.bss_hostapd[0])

        self.rule0.enabled = True

        # IWD should connect, then attempt a roam to BSS 1, which should fail...
        device.wait_for_event('ft-roam-failed', timeout=60)
        # ... but IWD should remain connected
        self.assertTrue(device.state == DeviceState.connected)

        self.rule0.enabled = False

        # IWD should then try BSS 2, and succeed
        device.wait_for_event('ft-roaming', timeout=60)
        self.verify_roam(self.wd, device, self.bss_hostapd[0], self.bss_hostapd[2])

        self.bss_hostapd[2].deauthenticate(device.address)

    def test_disconnect_during_roam_scan(self):
        self.configure('TestFT-DisconnectScan')
        device = self.wd.list_devices(1)[0]
        self.connect(self.wd, device, self.bss_hostapd[0])

        # An unknown BSSID forces a full scan. Queue Disconnect on the
        # same bus connection without waiting for Roam to finish.
        replies = []
        device.roam('02:00:00:ff:ff:ff',
                    reply_handler=lambda: replies.append(None),
                    error_handler=lambda e: replies.append(e.get_dbus_name()))
        device.disconnect()

        self.wd.wait_for_object_condition(replies, 'len(obj) > 0', 5)
        self.assertEqual(replies, ['net.connman.iwd.Aborted'])

    @softmac_only('Fast Transition needs the Authenticate command')
    def test_disconnect_during_ft(self):
        self.configure('TestFT-DisconnectFT')
        device = self.wd.list_devices(1)[0]
        self.connect(self.wd, device, self.bss_hostapd[0])

        # Let the target AP receive the request but hold back its reply.
        rule = Medium().rules.create()
        self.addCleanup(rule.remove)
        rule.prefix = '30'  # Reassociation Response
        rule.destination = device.address
        rule.drop = True
        rule.enabled = True

        device.roam(self.bss_hostapd[1].bssid)
        device.wait_for_event('ft-roaming')
        condition = 'obj.state == DeviceState.roaming'
        self.wd.wait_for_object_condition(device, condition, 5)

        device.disconnect()
        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(device, condition)

        rule.enabled = False
        self.connect(self.wd, device, self.bss_hostapd[0])

    # Tests that an associate even should cause a disconnect
    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_over_air_assoc_timeout(self):
        self.configure('TestFT-AssocTimeout')
        self.rule2.enabled = True
        self.rule3.enabled = True
        self.assoc_rule.enabled = True

        device = self.wd.list_devices(1)[0]

        self.connect(self.wd, device, self.bss_hostapd[0])

        device.wait_for_event('ft-roaming', timeout=60)

        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(device, condition)

    # FT-over-Air failure with Invalid PMKID, should reassociate
    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_over_air_fallback(self):
        self.configure('TestFT-Fallback', reject_ft=True)
        self.rule_bss0.signal = -8000
        self.rule_bss0.enabled = True
        self.rule_bss1.signal = -7500
        self.rule_bss1.enabled = True
        self.rule_bss2.signal = -6000
        self.rule_bss2.enabled = True

        device = self.wd.list_devices(1)[0]

        self.connect(self.wd, device, self.bss_hostapd[0])

        # BSS 2 should still rank first after it rejects FT.
        device.wait_for_event('ft-fallback-to-reassoc', timeout=60)
        self.wd.wait_for_object_condition(device, 'obj.state == DeviceState.roaming')
        self.assertTrue(device.event_ocurred('roaming'))
        self.verify_roam(self.wd, device, self.bss_hostapd[0], self.bss_hostapd[2])

        # Trigger another roam
        self.rule_bss2.signal = -8000

        device.wait_for_event('ft-roaming', timeout=60)

        # Ensure an FT roam back to a properly configured AP works.
        self.verify_roam(self.wd, device, self.bss_hostapd[2], self.bss_hostapd[1])

        self.bss_hostapd[1].deauthenticate(device.address)
        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(device, condition)

    # FT-over-Air failure with Invalid PMKID. The ranking is such that other
    # FT candidates are available so it should FT elsewhere rather than
    # retry with reassociation
    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_over_air_fallback_retry_ft(self):
        self.configure('TestFT-FallbackRetry', reject_ft=True)
        self.rule_bss0.signal = -8000
        self.rule_bss0.enabled = True
        self.rule_bss1.signal = -7300
        self.rule_bss1.enabled = True
        self.rule_bss2.signal = -7100
        self.rule_bss2.enabled = True

        device = self.wd.list_devices(1)[0]

        self.connect(self.wd, device, self.bss_hostapd[0])

        # IWD should connect, then attempt a roam to BSS 1, which should
        # fail and cause the rank to be re-computed. This should then put
        # bss 1 as the next candidate (since the FT factor is removed)
        device.wait_for_event('ft-fallback-to-reassoc', timeout=60)
        device.wait_for_event('ft-roaming', timeout=60)

        self.verify_roam(self.wd, device, self.bss_hostapd[0], self.bss_hostapd[1])

        self.bss_hostapd[1].deauthenticate(device.address)
        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(device, condition)

    @softmac_only('Fast Transition needs the Authenticate command')
    def test_ft_deauth_before_association(self):
        self.configure('TestFT-Deauth')
        self.rule2.enabled = True
        self.rule3.enabled = True

        device = self.wd.list_devices(1)[0]

        self.connect(self.wd, device, self.bss_hostapd[0])

        device.wait_for_event('ft-authenticating', timeout=60)

        self.bss_hostapd[1].deauthenticate(device.address)

        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(device, condition)

    def tearDown(self):
        os.system('ip link set "' + self.bss_hostapd[0].ifname + '" down')
        os.system('ip link set "' + self.bss_hostapd[1].ifname + '" down')
        os.system('ip link set "' + self.bss_hostapd[0].ifname + '" up')
        os.system('ip link set "' + self.bss_hostapd[1].ifname + '" up')

        self.rule0.enabled = False
        self.rule1.enabled = False
        self.rule2.enabled = False
        self.rule3.enabled = False
        self.rule_bss0.enabled = False
        self.rule_bss1.enabled = False
        self.rule_bss2.enabled = False
        self.assoc_rule.enabled = False

        self.wd.stop()
        self.wd = None
        IWD.clear_storage()

    @classmethod
    def setUpClass(cls):
        medium = Medium()

        cls.bss_hostapd = [ HostapdCLI(config='ft-psk-ccmp-1.conf'),
                            HostapdCLI(config='ft-psk-ccmp-2.conf'),
                            HostapdCLI(config='ft-psk-ccmp-3.conf') ]

        cls.bss_hostapd[0].set_address('12:00:00:00:00:01')
        cls.bss_hostapd[1].set_address('12:00:00:00:00:02')
        cls.bss_hostapd[2].set_address('12:00:00:00:00:03')

        # Drop Authenticate frames
        cls.rule0 = medium.rules.create()
        cls.rule0.source = medium.get_radio('rad1').addresses[0]
        cls.rule0.prefix = 'b0'
        cls.rule0.drop = True

        # Drop Associate frames
        cls.assoc_rule = medium.rules.create()
        cls.assoc_rule.prefix = '20'
        cls.assoc_rule.drop = True

        # Drop Action frames
        cls.rule1 = medium.rules.create()
        cls.rule1.bidirectional = True
        cls.rule1.prefix = 'd0'
        cls.rule1.drop = True

        # Causes IWD to immediately roam away from BSS 0
        cls.rule2 = medium.rules.create()
        cls.rule2.source = medium.get_radio('rad0').addresses[0]
        cls.rule2.signal = -8000

        # Causes IWD to first prefer BSS 1 to roam, then BSS 2.
        cls.rule3 = medium.rules.create()
        cls.rule3.source = medium.get_radio('rad2').addresses[0]
        cls.rule3.signal = -7000

        cls.rule_bss0 = medium.rules.create()
        cls.rule_bss0.source = medium.get_radio('rad0').addresses[0]
        cls.rule_bss1 = medium.rules.create()
        cls.rule_bss1.source = medium.get_radio('rad1').addresses[0]
        cls.rule_bss2 = medium.rules.create()
        cls.rule_bss2.source = medium.get_radio('rad2').addresses[0]

    @classmethod
    def tearDownClass(cls):
        cls.bss_hostapd = None
        cls.rule0.remove()
        cls.rule1.remove()
        cls.rule2.remove()
        cls.rule3.remove()
        cls.assoc_rule.remove()
        cls.rule_bss0.remove()
        cls.rule_bss1.remove()
        cls.rule_bss2.remove()

if __name__ == '__main__':
    unittest.main(exit=True)
