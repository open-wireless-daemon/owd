#! /usr/bin/python3

import unittest
import os

from iwd import IWD, IWD_STORAGE_DIR
from config import ctx
from validation import validate, client_connect

class Test(unittest.TestCase):
    def test_connection_success(self):
        IWD.copy_to_storage('TestAP1.psk')

        wd = IWD(True)

        dev1, dev2 = wd.list_devices(2)

        client_connect(wd, dev1, 'TestAP1')

        dev1.start_ap('TestAP2', 'Password2')

        validate(wd, dev2, dev1, 'TestAP2', 'Password2')

        # Finally test dev1 can go to client mode and connect again
        client_connect(wd, dev1, 'TestAP1')

    def test_client_start_ap(self):
        ssid = 'TestAP2-iwctl'
        IWD.copy_to_storage('TestAP1.psk')

        wd = IWD(True)

        dev1, dev2 = wd.list_devices(2)

        ctx.start_process(['iwctl', 'device', dev1.name, 'set-property', 'Mode', 'ap'], check=True)
        ctx.start_process(['iwctl', 'ap', dev1.name, 'start', ssid, 'Password2'], check=True)

        iwctl = ctx.start_process(['iwctl', 'ap', 'list'], check=True)

        self.assertIn(dev1.name, iwctl.out)

        iwctl = ctx.start_process(['iwctl', 'ap', dev1.name, 'show'], check=True)

        self.assertIn(ssid, iwctl.out)

        validate(wd, dev2, dev1, ssid, 'Password2')

    def test_valid_ciphers(self):
        ciphers = ['TKIP', 'CCMP-128', 'GCMP-128', 'CCMP-256', 'GCMP-256']
        ap_dir = os.path.join(IWD_STORAGE_DIR, 'ap')

        for group in ciphers:
            for pairwise in ciphers:
                # A new beacon can refresh a cached probe response from
                # the previous iteration if the SSID and BSSID match.
                ssid = 'TestAP2-%s-%s' % (pairwise, group)
                profile = ssid + '.ap'
                IWD.copy_to_storage('TestAP2.ap', ap_dir, name=profile)
                with open(os.path.join(ap_dir, profile), 'a') as f:
                    f.write('PairwiseCiphers=%s\n' % pairwise)
                    f.write('GroupCipher=%s\n' % group)

                wd = IWD(True)

                dev1, dev2 = wd.list_devices(2)

                dev1.start_ap(ssid)

                self.assertTrue(dev1.group_cipher == group)
                self.assertIn(pairwise, dev1.pairwise_ciphers)

                try:
                    validate(wd, dev2, dev1, ssid, 'Password2',
                             ip_checks=False, frequency=dev1.ap_frequency)
                except:
                    raise Exception("Failed with pairwise=%s group=%s" % (pairwise, group))
                finally:
                    IWD.clear_storage()
                    del wd

    def tearDown(self):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
