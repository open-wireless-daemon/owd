#!/usr/bin/python3

import signal
import unittest
import sys

sys.path.append('../util')
from config import ctx
from iwd import IWD, PSKAgent
from hostapd import HostapdCLI
from medium import Medium

class Test(unittest.TestCase):
    '''
        IWD is told to exit while the kernel has yet to answer a
        disconnect. The device's objects are freed first and the callback
        of the disconnect must not be called for them afterwards. This
        only shows under a sanitizer, as an error when IWD exits.
    '''
    def exit_after(self, request):
        iwd = self.wd._iwd_proc

        # Hold IWD so that the request and the signal are both waiting
        # for it, in this order. It then sends the disconnect and exits
        # in one pass through its main loop, before the kernel's answer.
        iwd.send_signal(signal.SIGSTOP)
        request(wait=False)
        ctx.get_bus().flush()
        self.wd.wait(0.5)
        iwd.send_signal(signal.SIGTERM)
        iwd.send_signal(signal.SIGCONT)

        self.wd.stop()
        self.assertEqual(iwd.returncode, 0)

    def test_station_disconnect(self):
        agent = PSKAgent('secret123')
        self.wd.register_psk_agent(agent)

        network = self.device.get_ordered_network('ssidWPS')
        network.network_object.connect()
        self.wd.wait_for_object_condition(self.device,
                                    'obj.state == DeviceState.connected')
        self.hostapd.wait_for_event('AP-STA-CONNECTED %s' %
                                    self.device.address)

        self.exit_after(self.device.disconnect)

    def test_wsc_cancel(self):
        # Lose what the enrollee sends after it has associated, so that
        # it stays where it is: waiting for the AP to go on with EAP
        medium = Medium()
        for prefix in ('08', '88'):
            rule = medium.rules.create()
            self.addCleanup(rule.remove)
            rule.source = medium.get_radio('rad1').addresses[0]
            rule.prefix = prefix
            rule.drop = True
            rule.enabled = True

        self.hostapd.wps_push_button()
        self.device.wps_push_button(wait=False)
        self.hostapd.wait_for_event('CTRL-EVENT-EAP-STARTED %s' %
                                    self.device.address, timeout=30)
        # Let the requests which follow the scan results be answered.
        # IWD reads one D-Bus message at a time.
        self.wd.wait(1)

        self.exit_after(self.device.wps_cancel)

    def setUp(self):
        self.hostapd = HostapdCLI(config='ssidWPS.conf')
        self.wd = IWD(True)
        self.addCleanup(IWD.clear_storage)
        self.addCleanup(self.wd.stop)
        self.device = self.wd.list_devices(1)[0]

if __name__ == '__main__':
    unittest.main(exit=True)
