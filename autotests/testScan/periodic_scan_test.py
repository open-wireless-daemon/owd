#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD
from scan import watch_scan_triggers

class Test(unittest.TestCase):
    def test_scan(self):
        wd = IWD(True, '/tmp')
        device = wd.list_devices(1)[0]
        self.assertFalse(device.scanning)

        # A scan can be split by band. All four APs are on channel 1.
        with watch_scan_triggers(device) as wait_for_trigger:
            device.autoconnect = True
            wd.wait_for_object_condition(device, 'obj.scanning')
            event = wait_for_trigger(frequency=2412)
            self.assertEqual(event.get_attr('NL80211_ATTR_SCAN_SSIDS'), [])
            wd.wait_for_object_condition(device, 'not obj.scanning')

            # Check the directed scan request. The station may leave the
            # channel before hostapd answers the probe.
            wd.wait_for_object_condition(device, 'obj.scanning')
            event = wait_for_trigger(frequency=2412)
            self.assertIn('ssid_hidden_0',
                          event.get_attr('NL80211_ATTR_SCAN_SSIDS', []))
            wd.wait_for_object_condition(device, 'not obj.scanning')

        networks = device.get_ordered_networks(scan_if_needed=False)
        names = [network.name for network in networks or []]
        for ssid in ('ssid_open', 'ssid_psk', 'ssid_8021x'):
            self.assertEqual(names.count(ssid), 1, ssid)
        self.assertLessEqual(names.count('ssid_hidden_0'), 1)

    @classmethod
    def setUpClass(cls):
        IWD.copy_to_storage('ssid_hidden_0.open')

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
