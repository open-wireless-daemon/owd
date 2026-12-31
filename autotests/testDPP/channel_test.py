#!/usr/bin/python3

import os
import sys
import unittest

sys.path.append('../util')
from config import ctx
from hostapd import HostapdCLI
from medium import Medium
from iwd import IWD
from station_events import ROC_START, StationEvents

# Hear the Response on the BSS channel before the off-channel dwell ends.
FULLMAC_FEATURES = { 'rad4': 'home_rx' }


class Test(unittest.TestCase):
    def test_direct_channel_switch(self):
        hapd = HostapdCLI('hostapd.conf')
        self.addCleanup(hapd.default)
        hapd.disable()
        hapd.set_value('channel', '2')
        hapd.reload()
        hapd.wait_for_event('AP-ENABLED')

        self.addCleanup(IWD.clear_storage)
        self.addCleanup(IWD.clear_storage, '/tmp/ns0')
        events = StationEvents()
        self.addCleanup(events.close)
        wd = IWD(True, iwd_config_dir=os.path.abspath('no-multicast'))
        self.addCleanup(wd.stop)
        peer = IWD(True, iwd_storage_dir='/tmp/ns0',
                   namespace=ctx.get_namespace('ns0'))
        self.addCleanup(peer.stop)
        configurator = wd.list_devices(1)[0]
        enrollee = peer.list_devices(1)[0]

        IWD.copy_to_storage('ssidCCMP.psk')
        configurator.autoconnect = True
        connected = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(configurator, connected)

        medium = Medium()

        def auth_rule(subtype):
            rule = medium.rules.create()
            self.addCleanup(rule.remove)
            rule.prefix = 'd0'
            rule.match_offset = 24
            rule.match = '04 09 50 6f 9a 1a 01 ' + subtype
            return rule

        # The peer starts on channel 6. Make its Authentication Response
        # the only indication that the off-channel Request arrived.
        ack = auth_rule('00')
        ack.frequency = 2437
        ack.ack_only = True
        ack.delay = 12000
        ack.match_times = 1
        ack.enabled = True

        # Waiting for the old dwell to expire can restart authentication
        # on the BSS channel or force a retry of the Confirm.
        request = auth_rule('00')
        confirm = auth_rule('02')
        for rule in (request, confirm):
            rule.source = medium.get_radio('rad4').addresses[0]
            rule.frequency = 2417
            rule.match_times = 2
            rule.enabled = True

        enrollee.autoconnect = True
        uri = enrollee.dpp_start_enrollee()
        events.watch(configurator.name)
        exchange = events.mark()
        configurator.dpp_start_configurator(uri)
        peer.wait_for_object_condition(enrollee, connected)
        self.assertEqual(ack.match_times, 0)
        self.assertEqual(request.match_times, 2)
        self.assertEqual(confirm.match_times, 1)

        # A Configuration Request can arrive before the next dwell
        # starts and suppress the extra Authentication Request. Check
        # that the configurator never started a dwell on its own BSS.
        events.wait_roc_end(2437, since=exchange)
        self.assertEqual(events.count(ROC_START, exchange, frequency=2417), 0)


if __name__ == '__main__':
    unittest.main(exit=True)
