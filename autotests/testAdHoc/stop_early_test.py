#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD

class Test(unittest.TestCase):

    def test_stop_before_join_event(self):
        wd = IWD(True)

        dev = wd.list_devices(1)[0]

        # Start returns once the kernel accepts the join. With no other
        # station around the join event only follows several seconds
        # later, when the kernel gives up looking for an existing IBSS.
        adhoc = dev.start_adhoc("AdHocNetwork", "secret123")
        self.assertFalse(adhoc.started)

        # Stop has to leave the IBSS even though it has not started yet
        adhoc.stop()

        # If it did, nothing is left that keeps a new Start from running
        # and no late join event can start the stopped network.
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
