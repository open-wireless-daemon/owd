#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD

class Test(unittest.TestCase):

    def test_start_after_failure(self):
        wd = IWD(True)

        dev = wd.list_devices(1)[0]

        # A WPA2 passphrase has to be at least 8 characters long
        with self.assertRaises(iwd.InvalidArgumentsEx):
            dev.start_adhoc("AdHocNetwork", "short")

        # The failed attempt must not leave the interface busy. Stay in
        # ad-hoc mode so the same AdHoc object is used again.
        adhoc = dev.start_adhoc("AdHocNetwork", "secret123")

        condition = 'obj.started == True'
        wd.wait_for_object_condition(adhoc, condition)

        adhoc.stop()

        condition = 'obj.started == False'
        wd.wait_for_object_condition(adhoc, condition)

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
