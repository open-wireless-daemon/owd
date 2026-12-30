#! /usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD, NetworkType, FailedEx, PSKAgent
from medium import Medium, fullmac_only
from hostapd import HostapdCLI
from station_events import StationEvents
import station_events as events
import testutil

FULLMAC_FEATURES = { 'rad2': ('fw_roam', '1x_offload') }

@fullmac_only('IWD runs EAP and the firmware does the 4-way handshake')
class Test(unittest.TestCase):
    def start(self, password=None):
        profile = 'ttls.8021x' if password else 'tls.8021x'
        IWD.copy_to_storage(profile, name='EAPOffload.8021x')
        self.events = StationEvents()
        self.wd = IWD(True)
        self.addCleanup(self.wd.stop)
        if password:
            agent = PSKAgent(users=('ttls-pap-phase2@example.com', password))
            self.wd.register_psk_agent(agent)
            self.addCleanup(self.wd.unregister_psk_agent, agent)

        self.device = self.wd.list_devices(1)[0]
        network = self.device.get_ordered_network('EAPOffload', full_scan=True)
        self.assertEqual(network.type, NetworkType.eap)
        self.network = network.network_object
        self.events.watch(self.device.name, ready='scan finished')
        self.exchange = self.events.mark()

    def handshake(self, ap):
        # EAP success alone does not mean the firmware has installed keys.
        ap.wait_for_event('EAPOL-4WAY-HS-COMPLETED %s' % self.device.address,
                            disallow=['AP-STA-DISCONNECTED'])
        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)
        self.assertIn('[AUTHORIZED]', ap.sta_status(self.device.address)['flags'])
        # The AP sees the same whoever answers it. Only the firmware
        # reports the port as authorized, once for each handshake.
        self.events.wait(events.AUTHORIZED, since=self.exchange)
        self.exchange = self.events.mark()
        testutil.test_iface_operstate(self.device.name)
        testutil.test_ifaces_connected(ap.ifname, self.device.name)

    def connect(self):
        self.exchange = self.events.mark()
        self.device.connect_bssid(self.ap0.bssid)
        self.ap0.wait_for_event('CTRL-EVENT-EAP-SUCCESS')
        self.handshake(self.ap0)

    def disconnected(self):
        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(self.device, condition)
        self.wd.wait_for_object_condition(self.network, 'not obj.connected')

    def test_tls(self):
        self.start()
        self.connect()
        self.device.disconnect()
        self.disconnected()
        self.connect()
        self.device.disconnect()
        self.disconnected()

    def test_ttls_reauth(self):
        self.start('Password')
        self.connect()
        # The reauthentication timer also tells the WPA state machine
        # to renew the PTK. EAPOL_REAUTH only restarts EAP.
        self.ap0.wait_for_event('CTRL-EVENT-EAP-SUCCESS',
                                disallow=['AP-STA-DISCONNECTED'])
        self.handshake(self.ap0)
        # It has to be the same link. A station which lost it and came
        # back would have been through EAP and a handshake as well.
        self.assertEqual(self.events.count(events.DISCONNECTED), 0)
        self.assertEqual(self.events.count(events.CONNECTED), 1)
        self.device.disconnect()
        self.disconnected()

    def test_ttls_failure(self):
        self.start('IncorrectPassword')
        with self.assertRaises(FailedEx):
            self.device.connect_bssid(self.ap0.bssid)
        self.ap0.wait_for_event('CTRL-EVENT-EAP-FAILURE')
        self.disconnected()
        self.assertEqual(self.events.count(events.AUTHORIZED), 0)
        testutil.test_ifaces_disconnected(self.ap0.ifname, self.device.name)

    def test_roam(self):
        self.start()
        self.connect()
        medium = Medium()
        station = medium.get_radio('rad2')
        self.exchange = self.events.mark()
        # Hold back the first EAP frames of the new AP until IWD has
        # replaced the EAP state of the old connection. IWD can hand
        # frames which arrive before that to the old state, so a roam
        # without the delay is not tested here.
        medium.firmware_roam(station, self.ap1.bssid, handshake_delay=200)
        self.device.wait_for_event('fw-roaming')
        self.ap1.wait_for_event('CTRL-EVENT-EAP-SUCCESS')
        self.handshake(self.ap1)
        testutil.test_ifaces_disconnected(self.ap0.ifname, self.device.name)
        self.device.disconnect()
        self.disconnected()

    def setUp(self):
        self.addCleanup(IWD.clear_storage)
        self.ap0 = HostapdCLI(config='eap-1.conf')
        self.ap1 = HostapdCLI(config='eap-2.conf')

if __name__ == '__main__':
    unittest.main(exit=True)
