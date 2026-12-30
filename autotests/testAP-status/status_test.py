#!/usr/bin/python3

import unittest
from scapy.layers.dot11 import (AKMSuite, Dot11, Dot11AssoReq, Dot11Auth,
                                Dot11Elt, Dot11EltRSN, Dot11ReassoReq,
                                RSNCipherSuite)

from iwd import IWD
from medium import Medium, softmac_only

@softmac_only("A FullMAC AP does not pass Authentication and Association "
              "frames to OWD")
class Test(unittest.TestCase):
    def test_rejection_frames(self):
        IWD.copy_to_ap('Status.ap')
        self.addCleanup(IWD.clear_storage)

        wd = IWD(True)
        ap, sta = wd.list_devices(2)
        ap.start_ap('Status')

        medium = Medium()
        radio = next(r for r in medium.radios.values()
                     if sta.address in r.addresses)
        hdr = Dot11(addr1=ap.address, addr2=sta.address, addr3=ap.address)

        reply = medium.rules.create()
        expected = medium.rules.create()
        for rule in (reply, expected):
            self.addCleanup(rule.remove)
            rule.source = ap.address
            rule.destination = sta.address

        # Wait for any unicast reply, including one of the wrong subtype.
        reply.match_offset = 4
        reply.match = sta.address.replace(':', '')

        # First frame control byte and offset of the reason or status code.
        deauth = ('c0', 24)
        auth = ('b0', 28)
        assoc_resp = ('10', 26)
        reassoc_resp = ('30', 26)

        def check(request, response, code):
            expected.prefix, expected.match_offset = response
            expected.match = code.to_bytes(2, 'little').hex()
            for rule in (reply, expected):
                rule.match_times = 1
                rule.enabled = True

            medium.spoof_frame(radio, 2437, ap.address, bytes(hdr/request))
            with self.subTest(request=request.name, response=response,
                              code=code):
                wd.wait_for_object_condition(reply, 'obj.match_times == 0', 5)
                self.assertEqual(expected.match_times, 0)

        def rsn(group='CCMP-128', pairwise='CCMP-128', akm='PSK'):
            return Dot11EltRSN(group_cipher_suite=RSNCipherSuite(cipher=group),
                    pairwise_cipher_suites=[RSNCipherSuite(cipher=pairwise)],
                    akm_suites=[AKMSuite(suite=akm)], mfp_required=0)

        ssid = Dot11Elt(ID=0, info=b'Status')
        rates = Dot11Elt(ID=1, info=b'\x82\x84\x8b\x96')
        assoc = Dot11AssoReq()/ssid/rates
        reassoc = Dot11ReassoReq(current_AP=ap.address)/ssid/rates

        # Both requests are Class 2 frames and require authentication.
        check(assoc/rsn(), deauth, 6)
        check(reassoc/rsn(), deauth, 6)
        check(Dot11Auth(algo='sharedkey', seqnum=1), auth, 13)
        check(Dot11Auth(seqnum=3), auth, 14)
        check(Dot11Auth(seqnum=1), auth, 0)

        # The station is now authenticated but has never associated.
        check(reassoc/rsn(), reassoc_resp, 11)
        other_ap = Dot11ReassoReq(current_AP=sta.address)/ssid/rates
        check(other_ap/rsn(), reassoc_resp, 11)
        bad_rates = Dot11AssoReq()/ssid/Dot11Elt(ID=1, info=b'\x84')
        check(bad_rates/rsn(), assoc_resp, 18)
        check(assoc, assoc_resp, 40)
        check(assoc/rsn(group='TKIP'), assoc_resp, 41)
        check(assoc/rsn(pairwise='TKIP'), assoc_resp, 42)
        check(assoc/rsn(akm='802.1X'), assoc_resp, 43)

        invalid_caps = rsn()
        invalid_caps.mfp_required = 1
        invalid_caps.spp_a_msdu_required = 1
        check(assoc/invalid_caps, assoc_resp, 45)

if __name__ == '__main__':
    unittest.main(exit=True)
