#! /usr/bin/python3

import unittest
import sys
from fake_ap import AP, beacon_frame

sys.path.append('../util')
from config import ctx
from iwd import IWD
from medium import FULLMAC, Medium, current

# Regression test for a crash while parsing beacon information elements
beacon=b'\xdd\nPo\x9a\t\x0e\x00\x00\x19\x10\x00\xdd/Po\x9a\t\x0c\x02\x00\x00\xdd\x05\x03\x03\x03Po\x9a\x10\x00\x0b\x05\x0e\x00\x00\x00\x00\x0b\x05\x00\x00\x00\xdd\x05\x00\x03\x03\x03\x03\x00\x00\x00\xdd\x05\x03\x03\x03\x03\x03'

class Test(unittest.TestCase):
    def test_beacon_crash(self):
        wd = IWD(True)
        self.addCleanup(wd.stop)

        # list_devices(1) waits for the device but returns at most one.
        wd.list_devices(1)
        devs = wd.list_devices()

        self.assertEqual(len(devs), 1)

        device = devs[0]
        freq = 2427  # Channel 4
        if current() == FULLMAC:
            medium = Medium()
            radio = medium.get_radio('rad1')
            bssid = radio.addresses[0]
            frame = bytes(beacon_frame(bssid, beacon))
        else:
            iface = ctx.get_radio('rad1').create_interface(None, 'fake_ap')
            ap = AP("evilAP", "password1234", mode="iface", iface=iface.name,
                    channel=4)
            bssid = ap.mac
            ap.start(beacon)
            self.addCleanup(ap.stop)

        # A short dwell on channel 4 can fall between two beacons
        # from the monitor interface. Scan again if we missed them.
        wd.wait_for_object_condition(device, 'not obj.scanning')
        for _ in range(10):
            device.debug_scan([freq])
            wd.wait_for_object_condition(device, 'obj.scanning')
            if current() == FULLMAC:
                medium.spoof_frame(radio, freq, device.address, frame)
            wd.wait_for_object_condition(device, 'not obj.scanning')

            # There is no SSID for IWD to list. The kernel's scan results
            # show that the beacon arrived, and IWD has read them by the
            # time the scan is over. That IWD parsed the beacon's elements
            # is not observed.
            scan = ctx.start_process(['iw', 'dev', device.name, 'scan', 'dump'],
                                     check=True)
            if 'BSS ' + bssid in scan.out:
                return

        self.fail('No beacon from %s in the scan results' % bssid)

if __name__ == '__main__':
    unittest.main(exit=True)
