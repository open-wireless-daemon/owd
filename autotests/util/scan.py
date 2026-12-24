#!/usr/bin/python3

import select
import socket
import time
from contextlib import contextmanager

from pyroute2.netlink import genlmsg
from pyroute2.netlink.generic import GenericNetlinkSocket
from pyroute2.netlink.nl80211 import NL80211_CMD_TRIGGER_SCAN

class ScanEvent(genlmsg):
    # pyroute2's nl80211cmd returns the frequency list as a hex dump.
    nla_map = (
        (3, 'NL80211_ATTR_IFINDEX', 'uint32'),
        (44, 'NL80211_ATTR_SCAN_FREQUENCIES', '*uint32'),
        (45, 'NL80211_ATTR_SCAN_SSIDS', '*string'),
    )

@contextmanager
def watch_scan_triggers(device):
    ifindex = socket.if_nametoindex(device.name)

    def wait_for_trigger(frequency=None):
        deadline = time.monotonic() + 10
        while True:
            timeout = deadline - time.monotonic()
            if timeout <= 0 or not select.select([nl], [], [], timeout)[0]:
                raise TimeoutError('No scan trigger for %s' % device.name)

            # nl.get() can buffer later events, hiding them from select().
            for event in nl.marshal.parse(nl.recv(65536)):
                if event['cmd'] != NL80211_CMD_TRIGGER_SCAN:
                    continue
                if event.get_attr('NL80211_ATTR_IFINDEX') != ifindex:
                    continue
                freqs = event.get_attr('NL80211_ATTR_SCAN_FREQUENCIES', [])
                if frequency is None or frequency in freqs:
                    return event

    with GenericNetlinkSocket() as nl:
        nl.bind('nl80211', ScanEvent)
        nl.add_membership('scan')
        yield wait_for_trigger
