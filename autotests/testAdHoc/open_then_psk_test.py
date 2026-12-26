#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
from iwd import IWD
from validation import wait_for_ibss
import testutil

class Test(unittest.TestCase):

    def test_psk_after_open(self):
        wd = IWD(True)

        dev1, dev2 = wd.list_devices(2)

        self.assertIsNotNone(dev1)
        self.assertIsNotNone(dev2)

        # Start and stop an open network without leaving ad-hoc mode, so
        # the same AdHoc object is used for the PSK network below.
        adhoc1 = dev1.start_adhoc("AdHocOpenNetwork")

        condition = 'obj.started == True'
        wd.wait_for_object_condition(adhoc1, condition)

        adhoc1.stop()

        condition = 'obj.started == False'
        wd.wait_for_object_condition(adhoc1, condition)

        adhoc1 = dev1.start_adhoc("AdHocNetwork", "secret123")

        condition = 'obj.started == True'
        wd.wait_for_object_condition(adhoc1, condition)
        wait_for_ibss(dev1, dev2)

        adhoc2 = dev2.start_adhoc("AdHocNetwork", "secret123")

        wd.wait_for_object_condition(adhoc2, condition)

        # These only hold once both sides have completed the handshakes
        condition = '"%s" in obj.connected_peers' % dev2.address
        wd.wait_for_object_condition(adhoc1, condition)

        condition = '"%s" in obj.connected_peers' % dev1.address
        wd.wait_for_object_condition(adhoc2, condition)

        testutil.test_iface_operstate(dev1.name)
        testutil.test_iface_operstate(dev2.name)
        testutil.test_ifaces_connected(dev1.name, dev2.name)

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
