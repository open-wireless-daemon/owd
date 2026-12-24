#!/usr/bin/python3

from config import ctx

def wait_for_ibss(dev1, dev2):
    link = ctx.start_process(['iw', 'dev', dev1.name, 'link'], check=True)
    if not link.out.startswith('Joined IBSS '):
        raise Exception('%s has not joined an IBSS' % dev1.name)

    bssid = link.out.split()[2]
    for attempt in range(3):
        scan = ctx.start_process(['iw', 'dev', dev2.name, 'scan', 'freq',
                                  '2437', 'flush', 'passive'], check=True)
        if 'BSS ' + bssid in scan.out:
            return

    raise Exception('%s did not find IBSS %s' % (dev2.name, bssid))
