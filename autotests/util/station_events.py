#!/usr/bin/python3
'''
    What the kernel reports about one interface on the nl80211 MLME group.

    The access point and IWD see the same thing whether a handshake is
    done by IWD or by the firmware. The kernel's events tell them apart:
    only the firmware reports that it authorized the port, and only a
    supplicant which sends its own frames gets a TX status for them.
'''
import select
import socket
import time

from pyroute2.netlink import genlmsg
from pyroute2.netlink.generic import GenericNetlinkSocket
from pyroute2.netlink.nl80211 import NL80211_CMD_CONNECT as CONNECT
from pyroute2.netlink.nl80211 import NL80211_CMD_DISCONNECT as DISCONNECTED
from pyroute2.netlink.nl80211 import NL80211_CMD_FRAME_TX_STATUS as TX_STATUS

AUTHORIZED = 125  # NL80211_CMD_PORT_AUTHORIZED is missing from pyroute2

class StationEvent(genlmsg):
    # pyroute2's nl80211cmd returns the status code as a hex dump.
    nla_map = (
        (3, 'NL80211_ATTR_IFINDEX', 'uint32'),
        (6, 'NL80211_ATTR_MAC', 'l2addr'),
        (72, 'NL80211_ATTR_STATUS_CODE', 'uint16'),
    )

class StationEvents:
    def __init__(self):
        self._events = []
        self._nl = GenericNetlinkSocket()
        try:
            self._nl.bind('nl80211', StationEvent)
            self._nl.add_membership('mlme')
        except Exception:
            self._nl.close()
            raise

    def close(self):
        self._nl.close()

    def watch(self, ifname):
        self._ifname = ifname
        self._ifindex = socket.if_nametoindex(ifname)

    def _drain(self):
        # Include events already queued on the socket in marks and counts.
        while select.select([self._nl], [], [], 0)[0]:
            for event in self._nl.marshal.parse(self._nl.recv(65536)):
                if event.get_attr('NL80211_ATTR_IFINDEX') == self._ifindex:
                    self._events.append(event)

    def mark(self):
        '''A point in time, to count only the events after it.'''
        self._drain()
        return len(self._events)

    def count(self, cmd, since=0, *, status=None, bssid=None):
        self._drain()
        return sum(event['cmd'] == cmd and
                   (status is None or
                    event.get_attr('NL80211_ATTR_STATUS_CODE') == status) and
                   (bssid is None or
                    event.get_attr('NL80211_ATTR_MAC') == bssid)
                   for event in self._events[since:])

    def wait_authorized(self, since, timeout=5):
        deadline = time.monotonic() + timeout
        while not self.count(AUTHORIZED, since):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('No port authorization for %s' %
                                    self._ifname)
            select.select([self._nl], [], [], remaining)
