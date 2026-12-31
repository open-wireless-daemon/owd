#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
import testutil

class Test(unittest.TestCase):

    def test_connection_success(self):
        wd = IWD()

        psk_agent = PSKAgent("secret123")
        wd.register_psk_agent(psk_agent)

        device = wd.list_devices(1)[0]

        wpa_net = device.get_ordered_network('ssidTKIP')
        self.assertEqual(wpa_net.type, NetworkType.psk)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(wpa_net.network_object, condition)

        wpa_net.network_object.connect()

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        open_net = device.get_ordered_network('ssidOpen')
        self.assertEqual(open_net.type, NetworkType.open)

        open_net.network_object.connect()

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        device.disconnect()

        condition = 'not obj.connected'
        wd.wait_for_object_condition(open_net.network_object, condition)

        wd.unregister_psk_agent(psk_agent)

    def test_switch_repeatedly(self):
        '''
            Connecting to another network disconnects from the current
            one first. The kernel may still be finishing that when it
            answers the command, and refuses a connect which comes too
            early. This depends on timing, so switch several times.
        '''
        wd = IWD()

        psk_agent = PSKAgent("secret123")
        wd.register_psk_agent(psk_agent)
        self.addCleanup(wd.unregister_psk_agent, psk_agent)

        device = wd.list_devices(1)[0]

        networks = [device.get_ordered_network(ssid).network_object
                        for ssid in ('ssidTKIP', 'ssidOpen')]

        for i in range(20):
            network = networks[i % 2]

            # Raises if the connection fails
            network.connect()

            condition = 'obj.state == DeviceState.connected'
            wd.wait_for_object_condition(device, condition)
            wd.wait_for_object_condition(network, 'obj.connected')

        device.disconnect()

        condition = 'obj.state == DeviceState.disconnected'
        wd.wait_for_object_condition(device, condition)

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
