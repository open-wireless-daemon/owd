#!/usr/bin/python3
'''
    What the kernel reports about one interface, as "iw event" prints it.

    The access point and IWD see the same thing whether a handshake is
    done by IWD or by the firmware. The kernel's events tell them apart:
    only the firmware reports that it authorized the port, and only a
    supplicant which sends its own frames gets a TX status for them.
'''
from config import ctx

AUTHORIZED = '(port_authorized)'
CONNECTED = 'connected to '
DISCONNECTED = ': disconnected'
TX_STATUS = 'mgmt TX status'

class StationEvents:
    def __init__(self):
        # Line buffered, as iw does not write to a terminal here
        self._process = ctx.start_process(['stdbuf', '-oL', 'iw', 'event'],
                                            logfile='station-events')
        self._ifname = None

    def watch(self, ifname, ready):
        '''
            Report the events of @ifname from now on. @ready is an event
            which the caller knows to have happened since the listener
            was started, such as "scan finished". Waiting for it shows
            that the listener was in time.
        '''
        self._ifname = ifname
        self.wait(ready, since=0)

    def _lines(self):
        # The last piece is a line still being written, or empty
        lines = self._process.out.split('\n')[:-1]
        prefix = self._ifname + ' '

        return [line for line in lines if line.startswith(prefix)]

    def mark(self):
        '''A point in time, to count only the events after it.'''
        return len(self._lines())

    def count(self, event, since=0):
        return sum(event in line for line in self._lines()[since:])

    def wait(self, event, since=0, timeout=5):
        '''Wait until @event has happened after the mark @since.'''
        ctx.non_block_wait(lambda: self.count(event, since) > 0, timeout,
                exception=TimeoutError('No "%s" event for %s' %
                                            (event, self._ifname)))
