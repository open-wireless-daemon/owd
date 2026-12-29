#!/usr/bin/python3

from math import ceil
import signal
from time import monotonic, sleep
import unittest
import sys

sys.path.append('../util')
from iwd import IWD
from iwd import DeviceProvisioning
from wpas import Wpas
from hostapd import HostapdCLI
from medium import Medium
from config import ctx

class Test(unittest.TestCase):
    def test_iwd_as_enrollee(self):
        self.device.autoconnect = True
        self.hapd.reload()

        uri = self.device.dpp_start_enrollee()

        self.wpas.dpp_configurator_create(uri)
        self.wpas.dpp_configurator_start('ssidCCMP', 'secret123')

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

        # A queued quick scan used to put the station back into
        # autoconnect just after it reported connected. Check the
        # transitions through an explicit disconnect.
        self.device.wait_for_event('connected')
        self.device.disconnect()
        condition = 'obj.state == DeviceState.disconnected'
        self.wd.wait_for_object_condition(self.device, condition)

        events = [event for event, _ in self.device.drain_events()]
        self.assertNotIn('autoconnect_full', events)
        self.assertIn('disconnecting', events)

    def test_iwd_as_enrollee_channel_switch(self):
        self.device.autoconnect = True
        self.hapd.reload()

        uri = self.device.dpp_start_enrollee()

        self.wpas.dpp_configurator_create(uri)
        self.wpas.dpp_configurator_start('ssidCCMP', 'secret123', freq=2462)

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

    def test_iwd_as_enrollee_scan_after(self):
        self.wpas.disconnect()
        self.device.autoconnect = True
        uri = self.device.dpp_start_enrollee()

        self.wpas.dpp_configurator_create(uri)
        self.wpas.dpp_configurator_start('ssidCCMP', 'secret123')

        with self.assertRaises(Exception):
            self.device.get_ordered_network('ssidCCMP', scan_if_needed=False)

        self.hapd.reload()
        self.hapd.wait_for_event('AP-ENABLED')

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

    def test_iwd_as_enrollee_no_ack(self):
        self.rule0.enabled = True
        self.device.autoconnect = True
        self.hapd.reload()

        uri = self.device.dpp_start_enrollee()

        self.wpas.dpp_configurator_create(uri)
        self.wpas.dpp_configurator_start('ssidCCMP', 'secret123')

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

    def test_iwd_as_configurator(self):
        self.hapd.reload()
        self.hapd.wait_for_event('AP-ENABLED')

        IWD.copy_to_storage('ssidCCMP.psk')
        self.device.autoconnect = True

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

        uri = self.device.dpp_start_configurator()

        self.wpas.dpp_enrollee_start(uri)

        self.wpas.wait_for_event('DPP-CONF-RECEIVED', timeout=30)

    def test_iwd_as_configurator_initiator_missed_chirp(self):
        # The URI names channel 2 and iwd is connected on channel 6.
        # wpa_supplicant chirps on both, and listens for the reply on the
        # channel it last used. Without the first chirp iwd has to answer
        # the one it receives on channel 6.
        heard = self.medium.rules.create()
        self.addCleanup(heard.remove)
        for rule in (self.rule0, heard):
            rule.destination = self.medium.get_radio('rad4').addresses[0]
            rule.prefix = 'd0'
            rule.match_offset = 24
            rule.match = '04 09 50 6f 9a 1a 01 0d'
            rule.match_times = 1
        self.rule0.frequency = 2417
        heard.frequency = 2437
        self.rule0.enabled = True
        heard.enabled = True

        self.start_configurator_initiator()
        deadline = monotonic() + 30

        def wait_for_chirp(rule):
            # Neither medium signals a change to the counter.
            while rule.match_times and monotonic() < deadline:
                sleep(0.05)
            self.assertEqual(rule.match_times, 0)

        wait_for_chirp(self.rule0)

        # Let the channel 2 dwell expire and the radio return to its BSS.
        # Queue the channel 6 chirp before iwd can start another dwell.
        iwd = self.wd._iwd_proc
        iwd.send_signal(signal.SIGSTOP)
        try:
            wait_for_chirp(heard)
        finally:
            iwd.send_signal(signal.SIGCONT)

        remaining = ceil(deadline - monotonic())
        self.assertGreater(remaining, 0)
        self.wpas.wait_for_event('DPP-CONF-RECEIVED', timeout=remaining)

    def start_configurator_initiator(self):
        self.hapd.reload()
        self.hapd.wait_for_event('AP-ENABLED')

        IWD.copy_to_storage('ssidCCMP.psk')
        self.device.autoconnect = True

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

        uri = self.wpas.dpp_enrollee_start(oper_and_channel='81/2')

        self.device.dpp_start_configurator(uri)

    def test_iwd_as_configurator_initiator(self):
        self.start_configurator_initiator()
        self.wpas.wait_for_event('DPP-CONF-RECEIVED', timeout=30)

    def test_iwd_as_configurator_initiator_second_round(self):
        # Lose every Authentication Request of the first chirping round.
        # wpa_supplicant listens for two seconds per channel and starts
        # the next round after a 30 second pause. iwd has to be waiting
        # for a chirp again by then.
        self.rule0.match = '04 09 50 6f 9a 1a 01 00'
        self.rule0.match_times = 64
        self.rule0.enabled = True

        self.start_configurator_initiator()

        # The first round is over and the second has not started.
        self.wd.wait(15)
        self.assertLess(self.rule0.match_times, 64)
        self.rule0.enabled = False

        self.wpas.wait_for_event('DPP-CONF-RECEIVED', timeout=60)

    def test_client_as_configurator(self):
        self.hapd.reload()
        self.hapd.wait_for_event('AP-ENABLED')

        IWD.copy_to_storage('ssidCCMP.psk')
        self.device.autoconnect = True

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

        ctx.start_process(['iwctl', 'dpp', self.device.name, 'start-configurator'], check=True)

        dpp = DeviceProvisioning(self.device.device_path)

        self.wpas.dpp_enrollee_start(dpp.uri)

        self.wpas.wait_for_event('DPP-CONF-RECEIVED', timeout=30)

    def test_client_as_enrollee(self):
        self.device.autoconnect = True
        self.hapd.reload()

        ctx.start_process(['iwctl', 'dpp', self.device.name, 'start-enrollee'], check=True)

        dpp = DeviceProvisioning(self.device.device_path)

        self.wpas.dpp_configurator_create(dpp.uri)
        self.wpas.dpp_configurator_start('ssidCCMP', 'secret123')

        condition = 'obj.state == DeviceState.connected'
        self.wd.wait_for_object_condition(self.device, condition)

    def setUp(self):
        self.wpas = Wpas('wpas.conf')
        self.wd = IWD(True)
        self.device = self.wd.list_devices(1)[0]
        self.hapd = HostapdCLI('hostapd.conf')
        self.hapd.disable()
        self.medium = Medium()

        self.rule0 = self.medium.rules.create()
        self.rule0.prefix = 'd0'
        self.rule0.match_offset = 24
        self.rule0.match = '04 09 50 6f 9a 1a 01 01'
        self.rule0.match_times = 1
        self.rule0.drop = True

    def tearDown(self):
        # Tests end in various states, don't fail when tearing down.
        try:
            self.device.disconnect()
            self.device.dpp_stop()
        except:
            pass

        self.wpas.dpp_configurator_remove()
        self.wpas.clean_up()

        self.wd = None
        self.device = None
        self.wpas = None
        self.hapd = None
        self.rule0 = None
        IWD.clear_storage()

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        pass

if __name__ == '__main__':
    unittest.main(exit=True)
