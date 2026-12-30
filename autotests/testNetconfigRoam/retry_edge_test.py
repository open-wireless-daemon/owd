#!/usr/bin/python3

import unittest
from pathlib import Path

from scapy.all import ARP, Ether, conf, sendp

from config import ctx
from hostapd import HostapdCLI
from medium import Medium, softmac_only
from iwd import IWD


class Test(unittest.TestCase):
    def setUp(self):
        self.medium = Medium()
        self.first = HostapdCLI('ft-psk-ccmp-1.conf')
        self.second = HostapdCLI('ft-psk-ccmp-2.conf')
        address = '192.0.2.10'
        IWD.create_in_storage('TestFT.psk', Path('TestFT.psk').read_text() +
                              f'\n[IPv4]\nAddress={address}\n')
        self.addCleanup(IWD.clear_storage)
        # Exercise on-channel FT and keep the current AP reachable.
        self.second.set_value('channel', '1')
        self.second.reload()
        self.second.wait_for_event('AP-ENABLED')
        self.wd = wd = IWD(True)
        self.addCleanup(wd.stop)
        self.device = d = wd.list_devices(1)[0]
        d.get_ordered_network('TestFT', full_scan=True)
        self.conflict = Ether(src=self.first.bssid, dst=d.address) / ARP(
            hwsrc=self.first.bssid, psrc=address, pdst=address)
        d.connect_bssid(self.first.bssid, wait=False)
        d.wait_for_event('connecting (netconfig)')

    def rule(self, prefix):
        rule = self.medium.rules.create()
        self.addCleanup(rule.remove)
        rule.source = self.second.bssid
        rule.prefix = prefix
        return rule

    def test_low_signal_during_retry(self):
        # Make the retry AP's beacons weak. Allow time for the low RSSI
        # notification to arrive before the four-way handshake completes.
        weak = self.rule('80')
        weak.signal = -8400
        weak.enabled = True
        for prefix in ('08', '88'):
            delay = self.rule(prefix)
            delay.destination = self.device.address
            delay.delay = 180
            delay.enabled = True
        sendp(self.conflict, iface=self.first.ifname, verbose=False)
        self.device.wait_for_event('netconfig-failed')
        self.device.wait_for_event('handshake-started')
        self.device.wait_for_event('connecting (netconfig)')
        self.device.wait_for_event('roam-scan-triggered', timeout=12)

    @softmac_only('Fast Transition needs the Authenticate command')
    def test_address_loss_during_ft(self):
        self.device.wait_for_event('connected', timeout=14)
        # Hold FT authentication open. A regular retry must be able to
        # authenticate with the same AP using Open System authentication.
        block = self.rule('b0')
        block.match_offset = 24
        block.match = '0200'  # FT authentication algorithm
        block.drop = True
        block.enabled = True
        # Open the socket before the 300 ms FT authentication window.
        sock = conf.L2socket(iface=self.first.ifname)
        self.addCleanup(sock.close)
        self.device.roam(self.second.bssid)
        self.device.wait_for_event('ft-authenticating')
        # The station defends its address once, then gives it up.
        sendp(self.conflict, socket=sock, count=2, inter=0.02, verbose=False)

        def address_lost():
            self.assertFalse(self.device.event_ocurred('ft-roam-failed'),
                             'FT timed out before address loss')
            return self.device.event_ocurred('netconfig-failed')

        ctx.non_block_wait(address_lost, 10)
        self.second.wait_for_event(f'AP-STA-CONNECTED {self.device.address}')
        self.device.wait_for_event('connected', timeout=15)


if __name__ == '__main__':
    unittest.main(exit=True)
