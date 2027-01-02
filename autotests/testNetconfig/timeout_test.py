import unittest
import sys
import os

sys.path.append('../util')
from hostapd import HostapdCLI
from iwd import IWD
from iwd import PSKAgent
from iwd import NetworkType
from config import ctx

class Test(unittest.TestCase):
    def connect_failure(self, ex):
        self.connect_error = ex.get_dbus_name()

    def refresh_scan_results(self, wd, device):
        # DHCP gives up 25.5 to 31.7 seconds after netconfig starts
        # and iwd refuses to scan in that time, so the other BSS
        # would be tried just as the kernel expires its 30 second
        # old scan result. Scan half way through so that the result
        # is 10 to 17 seconds old when iwd tries the other BSS.
        device.wait_for_event("connecting (netconfig)", timeout=1000)
        wd.wait(15)

        # Both APs are on channel 1
        ctx.start_process(['iw', 'dev', device.name, 'scan',
                           'freq', '2412'], check=True)

    def connect_and_retry(self):
        IWD.copy_to_storage('autoconnect.psk', name='ap-ns1.psk')
        self.addCleanup(IWD.clear_storage)

        wd = IWD(True)
        self.addCleanup(wd.stop)

        psk_agent = PSKAgent("secret123")
        wd.register_psk_agent(psk_agent)

        devices = wd.list_devices(1)
        device = devices[0]

        ordered_network = device.get_ordered_network('ap-ns1')

        network = ordered_network.network_object
        self.assertEqual(ordered_network.type, NetworkType.psk)
        self.assertEqual(len(network.extended_service_set), 2)

        condition = 'not obj.connected'
        wd.wait_for_object_condition(network, condition)

        self.connect_error = None

        network.connect(wait=False, timeout=1000,
                        error_handler=self.connect_failure)

        self.refresh_scan_results(wd, device)

        # Wait until the disconnect has completed and the second BSS
        # has reached netconfig. The original Connect is still pending.
        device.wait_for_event("netconfig-failed", timeout=1000)
        device.wait_for_event("connecting (netconfig)")
        self.assertIsNone(self.connect_error)

        return wd, device

    def test_disconnect_after_retry(self):
        wd, device = self.connect_and_retry()

        device.disconnect()
        condition = 'obj.state == DeviceState.disconnected'
        wd.wait_for_object_condition(device, condition)
        self.assertEqual(self.connect_error, 'net.connman.iwd.Aborted')
        self.assertFalse(device.autoconnect)

    def test_netconfig_timeout(self):
        wd, device = self.connect_and_retry()

        # Exhaust both BSSes before restarting autoconnect.
        device.wait_for_event("netconfig-failed", timeout=1000)
        device.wait_for_event("disconnected")

        device.wait_for_event("autoconnect_full")

        self.assertEqual(self.connect_error, 'net.connman.iwd.Failed')

        condition = "obj.scanning"
        wd.wait_for_object_condition(device, condition)
        condition = "not obj.scanning"
        wd.wait_for_object_condition(device, condition)

        self.refresh_scan_results(wd, device)

        # Request a disconnect as soon as netconfig fails, while the
        # disconnect for the retry may still be in progress.
        device.wait_for_event("netconfig-failed", timeout=1000)

        device.disconnect()
        condition = 'obj.state == DeviceState.disconnected'
        wd.wait_for_object_condition(device, condition)
        self.assertFalse(device.autoconnect)

    @classmethod
    def setUpClass(cls):
        os.environ['PATH'] = '/tmp/test-bin:' + os.environ['PATH']
        IWD.copy_to_storage('resolvconf', '/tmp/test-bin')

        # Both APs must advertise the same network for a BSS retry.
        hapd = HostapdCLI('ap-main.conf')
        hapd.set_value('ssid', 'ap-ns1')
        hapd.reload()
        hapd.wait_for_event('AP-ENABLED')

if __name__ == '__main__':
    unittest.main(exit=True)
