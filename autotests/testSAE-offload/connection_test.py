#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD, FailedEx, NetworkType, PSKAgent
from hostapd import HostapdCLI
from medium import Medium, fullmac_only
from station_events import StationEvents
import station_events as events
import testutil

FULLMAC_FEATURES = { 'rad2': ('fw_roam', 'sae_offload') }

@fullmac_only('The firmware performs SAE and the 4-way handshake')
class Test(unittest.TestCase):
    def scan(self, ssid):
        network = self.device.get_ordered_network(ssid, full_scan=True)
        self.events.watch(self.device.name)
        return network

    def network(self, ssid, password='secret123'):
        self.wd.register_psk_agent(PSKAgent(password))
        network = self.scan(ssid)
        self.assertEqual(network.type, NetworkType.psk)
        return network.network_object

    def firmware_did_sae(self):
        # With external authentication IWD sends the SAE frames itself
        # and gets a TX status for each
        self.assertEqual(self.events.count(events.TX_STATUS), 0)

    def expect_auth(self, source, destination, body):
        rule = self.medium.rules.create()
        self.addCleanup(rule.remove)
        rule.source = source
        rule.destination = destination
        rule.prefix = 'b0'
        rule.match_offset = 24
        rule.match = body
        rule.match_times = 1
        rule.enabled = True
        return rule

    def connected_to(self, ap, cached=False):
        ap.wait_for_event('EAPOL-4WAY-HS-COMPLETED %s' % self.device.address)
        self.wd.wait_for_object_condition(self.device,
                                    'obj.state == DeviceState.connected')
        # External authentication would start IWD's EAPoL state machine.
        self.assertFalse(self.device.event_ocurred('handshake-started'))
        self.firmware_did_sae()
        testutil.test_iface_operstate(self.device.name)
        testutil.test_ifaces_connected(ap.ifname, self.device.name)

        status = ap.sta_status(self.device.address)
        self.assertEqual(status['AKMSuiteSelector'], '00-0f-ac-8')
        self.assertIn('[MFP]', status['flags'])
        if cached:
            self.assertNotIn('sae_group', status)
        else:
            self.assertEqual(status['sae_group'], '19')

    def disconnect(self, ap):
        self.device.disconnect()
        ap.wait_for_event('AP-STA-DISCONNECTED %s' % self.device.address)
        self.wd.wait_for_object_condition(self.device,
                                    'obj.state == DeviceState.disconnected')

    def test_hunting_and_pecking(self):
        self.network('SAEOffload').connect()
        self.connected_to(self.ap)
        self.disconnect(self.ap)

    def test_hash_to_element(self):
        # SAE Commit with status 76 requests an anti-clogging token.
        token = self.expect_auth(self.h2e.bssid, self.device.address,
                                '03 00 01 00 4c 00')
        network = self.network('SAEOffload-H2E')
        network.connect()
        self.connected_to(self.h2e)
        self.assertEqual(token.match_times, 0)
        self.disconnect(self.h2e)

        network.connect()
        self.connected_to(self.h2e, cached=True)
        self.disconnect(self.h2e)

        # Only the firmware has a PMKSA. It must repeat SAE on a miss.
        self.h2e.pmksa_flush()
        network.connect()
        self.connected_to(self.h2e)
        self.disconnect(self.h2e)

    def check_failure(self, ssid, password, group='19'):
        self.ap.reconfigure(ssid, sae_groups=group)
        network = self.network(ssid, password)
        with self.assertRaises(FailedEx):
            network.connect()
        self.wd.wait_for_object_condition(self.device,
                                    'obj.state == DeviceState.disconnected')
        self.wd.wait_for_object_condition(network, 'not obj.connected')
        testutil.test_ifaces_disconnected(self.ap.ifname, self.device.name)
        # The frames which the tests count look the same when IWD does
        # SAE over external authentication
        self.firmware_did_sae()
        self.assertEqual(self.events.count(events.AUTHORIZED), 0)

    def test_wrong_password(self):
        # Make sure the station got as far as its SAE Confirm.
        confirm = self.expect_auth(self.device.address, self.ap.bssid,
                                    '03 00 02 00 00 00')
        self.check_failure('SAEOffload-WrongPassword', 'wrong-password')
        self.assertEqual(confirm.match_times, 0)

    def test_unsupported_group(self):
        # Status 77 rejects the proposed group.
        reject = self.expect_auth(self.ap.bssid, self.device.address,
                                    '03 00 01 00 4d 00')
        self.check_failure('SAEOffload-Group20', 'secret123', group='20')
        self.assertEqual(reject.match_times, 0)
        # The firmware passes on the status of the AP
        self.assertEqual(self.events.count(events.CONNECT, status=77,
                                            bssid=self.ap.bssid), 1)

    def test_firmware_roam(self):
        ssid = 'SAEOffload-Roam'
        self.ap.reconfigure(ssid)
        self.addCleanup(self.h2e.default)
        self.h2e.reconfigure(ssid)
        IWD.copy_to_storage('SAEOffload-H2E.psk', name=ssid + '.psk')
        self.scan(ssid)
        self.device.connect_bssid(self.ap.bssid)
        self.connected_to(self.ap)

        station = self.medium.get_radio('rad2')
        self.medium.firmware_roam(station, self.h2e.bssid)
        self.device.wait_for_event('fw-roaming')
        self.connected_to(self.h2e)
        testutil.test_ifaces_disconnected(self.ap.ifname, self.device.name)
        self.disconnect(self.h2e)

    def setUp(self):
        self.medium = Medium()
        self.ap.default()
        self.ap.wait_for_event('AP-ENABLED')
        self.h2e.pmksa_flush()
        self.events = StationEvents()
        self.addCleanup(self.events.close)
        self.wd = IWD(True)
        self.device = self.wd.list_devices(1)[0]

    def tearDown(self):
        self.wd.stop()
        IWD.clear_storage()

    @classmethod
    def setUpClass(cls):
        cls.ap = HostapdCLI(config='sae.conf')
        cls.h2e = HostapdCLI(config='sae-h2e.conf')
        cls.h2e.wait_for_event('AP-ENABLED')

if __name__ == '__main__':
    unittest.main(exit=True)
