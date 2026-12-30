#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from hostapd import HostapdCLI
from medium import FULLMAC, Medium, current

# Have the FullMAC station report unprotected disconnect frames
FULLMAC_FEATURES = { 'rad1': 'unprot_mlme' }

class Test(unittest.TestCase):

    def test_connection_success(self):
        medium = Medium()

        hostapd = HostapdCLI(config='ssidCCMP.conf')
        radio = medium.get_radio('rad0')

        wd = IWD()

        psk_agent = PSKAgent("secret123")
        wd.register_psk_agent(psk_agent)

        devices = wd.list_devices(1)
        device = devices[0]

        ordered_network = device.get_ordered_network('ssidCCMP')

        self.assertEqual(ordered_network.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

        ordered_network.network_object.connect()

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        # Wait for the station to return to the operating channel.
        if device.scanning:
            condition = 'not obj.scanning'
            wd.wait_for_object_condition(device, condition)

        # Check both directions of the SA Query exchange. Staying
        # connected alone would also pass if the frame were ignored.
        exchange = []
        for receiver, action in ((radio.addresses[0], '0800'),
                                 (device.address, '0801')):
            rule = medium.rules.create()
            self.addCleanup(rule.remove)
            rule.destination = receiver
            rule.prefix = 'd0'
            if current() == FULLMAC:
                rule.match_offset = 24
                rule.match = action
            else:
                # Protected Action frames have an encrypted body. Check
                # address 1 so the request's ACK cannot count as a reply.
                rule.match_offset = 4
                rule.match = receiver.replace(':', '')
            rule.match_times = 1
            rule.enabled = True
            exchange.append(rule)

        medium.spoof_disassociate(radio, hostapd.frequency, device.address)

        # ensure hostapd responds and SA Query does not timeout
        with self.assertRaises(TimeoutError):
            condition = 'obj.state == DeviceState.disconnected'
            wd.wait_for_object_condition(device, condition, 4)

        for rule in exchange:
            self.assertEqual(rule.match_times, 0, rule.destination)

        # Since disassociate was spoofed we should still be connected
        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        device.disconnect()

        condition = 'not obj.connected'
        wd.wait_for_object_condition(ordered_network.network_object, condition)

        wd.unregister_psk_agent(psk_agent)

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
