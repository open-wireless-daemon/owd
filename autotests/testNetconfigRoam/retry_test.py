#!/usr/bin/python3

import unittest
from pathlib import Path

from scapy.all import ARP, Ether, sendp

from hostapd import HostapdCLI
from medium import Medium
from iwd import IWD
import testutil


FULLMAC_FEATURES = { 'rad2': 'pkt_loss' }


class Test(unittest.TestCase):
    def test_pending_report_on_retry(self):
        address = '192.0.2.10'
        IWD.create_in_storage('TestFT.psk', Path('TestFT.psk').read_text() +
                              f'\n[IPv4]\nAddress={address}\n')
        self.addCleanup(IWD.clear_storage)

        first = HostapdCLI('ft-psk-ccmp-1.conf')
        second = HostapdCLI('ft-psk-ccmp-2.conf')
        for ap in (first, second):
            # Keep the action category and code visible to hwsim.
            ap.set_value('ocv', '0')
            ap.set_value('ieee80211w', '0')
            ap.reload()
            ap.wait_for_event('AP-ENABLED')

        wd = IWD(True)
        self.addCleanup(wd.stop)
        device = wd.list_devices(1)[0]
        device.get_ordered_network('TestFT', full_scan=True)

        medium = Medium()
        loss = medium.rules.create()
        self.addCleanup(loss.remove)
        loss.source = device.address
        loss.prefix = '08'
        loss.drop = True

        report = medium.rules.create()
        self.addCleanup(report.remove)
        report.destination = device.address
        report.prefix = 'd0'
        report.match_offset = 24
        report.match = '0505'  # Radio Measurement, Neighbor Report Response
        report.match_times = 1
        report.enabled = True

        # Let the initial report through. Neither AP has any neighbors
        # configured, so a roam needs a fresh report.
        bssid = first.bssid
        device.connect_bssid(bssid, wait=False)
        device.wait_for_event('connecting (netconfig)')
        wd.wait_for_object_condition(report, 'obj.match_times == 0', 3)

        def lose_packets(ap):
            report.match_times = 1
            loss.enabled = True
            # mac80211 requires a full second without an ACK before it
            # reports packet loss. Drop the station's ARP probes too.
            wd.wait(2)
            testutil.tx_packets(device.name, ap.ifname, 100)
            device.wait_for_event('packet-loss-roam')
            loss.enabled = False
            wd.wait_for_object_condition(report, 'obj.match_times == 0', 3)

        # Fail address configuration while the roam request is pending.
        report.drop = True
        lose_packets(first)
        conflict = Ether(src=bssid, dst=device.address) / ARP(
            hwsrc=bssid, psrc=address, pdst=address)
        sendp(conflict, iface=first.ifname, verbose=False)
        device.wait_for_event('netconfig-failed')

        report.drop = False
        second.wait_for_event(f'AP-STA-CONNECTED {device.address}')
        device.wait_for_event('connected')

        # Cancelling the old request must not suppress roaming on this BSS.
        lose_packets(second)
        device.disconnect()


if __name__ == '__main__':
    unittest.main(exit=True)
