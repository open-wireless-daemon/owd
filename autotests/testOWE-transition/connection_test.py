#!/usr/bin/python3

import unittest
import sys

sys.path.append('../util')
import iwd
from iwd import IWD
from iwd import NetworkType
from hostapd import HostapdCLI
from medium import Medium
import testutil

def transition_element(bssid, ssid, channel=None):
    # The OWE transition element advertises the other BSS's address and SSID.
    ssid = ssid.encode('ascii')
    data = bytes.fromhex('506f9a1c') + bytes.fromhex(bssid.replace(':', ''))
    data += bytes([len(ssid)]) + ssid
    if channel is not None:
        data += bytes([81, channel])
    return (bytes([0xdd, len(data)]) + data).hex()

class Test(unittest.TestCase):

    def configure(self, name, *, visible=False, open_peer=None, owe_peer=None,
                  wrong_ssids=False, advertised_channel=None, second_pair=False):
        self.open_ssid = 'transition-' + name
        self.owe_ssid = ('owe-' if visible else 'owe-hidden-') + name
        open_ie = transition_element(open_peer or self.hapd_owe.bssid,
                    'no-' + self.owe_ssid if wrong_ssids else self.owe_ssid,
                    advertised_channel)
        owe_ie = transition_element(owe_peer or self.hapd_open.bssid,
                    self.owe_ssid if wrong_ssids else self.open_ssid)
        self.hapd_open.reconfigure(self.open_ssid, vendor_elements=open_ie)
        self.hapd_owe.reconfigure(self.owe_ssid, vendor_elements=owe_ie,
                    ignore_broadcast_ssid='0' if visible else '1',
                    channel='3' if advertised_channel is not None else '1')

        if not second_pair:
            self.hapd_owe2.disable()
            self.hapd_open2.disable()

    def configure_second_pair(self, owe_ssid):
        open_ie = transition_element(self.hapd_owe2.bssid, owe_ssid)
        owe_ie = transition_element(self.hapd_open2.bssid, self.open_ssid)
        self.hapd_open2.reconfigure(self.open_ssid, vendor_elements=open_ie)
        self.hapd_owe2.reconfigure(owe_ssid, vendor_elements=owe_ie)

    def validate(self, wd, target, autoconnect=False, connect_hidden=False):
        devices = wd.list_devices(1)
        device = devices[0]
        device.autoconnect = autoconnect

        if not autoconnect:
            if not connect_hidden:
                network = device.get_ordered_network(self.open_ssid, full_scan=True)

                network.network_object.connect()
            else:
                device.connect_hidden_network(self.owe_ssid)

        condition = 'obj.state == DeviceState.connected'
        wd.wait_for_object_condition(device, condition)

        testutil.test_iface_operstate()

        if type(target) != list:
            testutil.test_ifaces_connected(device.name, target.ifname)
            self.assertIn(device.address, target.list_sta())
        else:
            found = False
            for t in target:
                if device.address in t.list_sta():
                    testutil.test_ifaces_connected(device.name, t.ifname)
                    found = True

            self.assertTrue(found)

        device.disconnect()

    # Normal success case
    def test_owe_transition(self):
        self.configure('basic')
        self.validate(self.wd, self.hapd_owe)

    # Normal success case
    def test_owe_transition_multi_network(self):
        self.configure('multi', second_pair=True)
        self.validate(self.wd, self.hapd_owe)

    # Two pairs of open/OWE BSS's (OWE BSS's have different SSIDs) */
    def test_owe_transition_multi_bss(self):
        self.configure('multi-bss', second_pair=True)
        self.configure_second_pair(self.owe_ssid + '-2')

        self.validate(self.wd, [self.hapd_owe, self.hapd_owe2])

    # Two pairs of open/OWE BSS's (OWE BSS's have same SSID) */
    def test_owe_transition_multi_bss_same_ssid(self):
        self.configure('same', second_pair=True)
        self.configure_second_pair(self.owe_ssid)

        self.validate(self.wd, [self.hapd_owe, self.hapd_owe2])

    # Normal success autoconnect case
    def test_owe_transition_autoconnect(self):
        self.configure('auto')
        IWD.copy_to_storage('transition.open', name=self.open_ssid + '.open')

        self.validate(self.wd, self.hapd_owe, autoconnect=True)

    def test_owe_transition_visible(self):
        self.configure('visible', visible=True)
        self.validate(self.wd, self.hapd_owe)

    def test_owe_transition_visible_cleanup(self):
        self.configure('visible-cleanup', visible=True)

        device = self.wd.list_devices(1)[0]
        device.autoconnect = False
        network = device.get_ordered_network(self.open_ssid, full_scan=True)
        paths = network.network_object.extended_service_set
        bssid = self.hapd_owe.bssid.replace(':', '')
        owe_path = next(path for path in paths if path.endswith(bssid))

        manager = self.wd._object_manager
        self.assertIn(owe_path, manager.GetManagedObjects())
        removed = []
        match = manager.connect_to_signal('InterfacesRemoved',
                            lambda path, interfaces: removed.append(path))
        self.addCleanup(match.remove)

        # Keep the same OWE BSS but point it at a different open network.
        owe_ie = transition_element(self.hapd_open.bssid, self.open_ssid + '-2')
        self.hapd_owe.reconfigure(self.owe_ssid, vendor_elements=owe_ie)

        network = device.get_ordered_network(self.open_ssid, full_scan=True)
        self.assertNotIn(owe_path, network.network_object.extended_service_set)
        self.wd.wait_for_object_condition(removed, "'%s' in obj" % owe_path, max_wait=5)
        self.assertNotIn(owe_path, manager.GetManagedObjects())

    # Open BSS has invalid BSSID in OWE transition element
    # Expected connection to Open BSS
    def test_owe_transition_invalid_open_bssid(self):
        self.configure('bad-open', open_peer='02:00:00:00:ff:00')

        self.validate(self.wd, self.hapd_open)

    def test_owe_transition_visible_invalid_open_bssid(self):
        self.configure('visible-bad-open', visible=True,
                       open_peer='02:00:00:00:ff:00')
        self.validate(self.wd, self.hapd_open)

    # OWE BSS has invalid BSSID in OWE transition element
    # Expected connection to Open BSS
    def test_owe_transition_invalid_owe_bssid(self):
        self.configure('bad-owe', owe_peer='02:00:00:00:ff:00')

        self.validate(self.wd, self.hapd_open)

    def test_owe_transition_visible_invalid_owe_bssid(self):
        self.configure('visible-bad-owe', visible=True,
                       owe_peer='02:00:00:00:ff:00')
        self.validate(self.wd, self.hapd_open)

    # No OWE hidden network exists
    # Expected connection to Open BSS
    def test_owe_transition_no_hidden_found(self):
        self.configure('missing')
        self.hapd_owe.disable()

        self.validate(self.wd, self.hapd_open)

    # Directly connect to valid OWE hidden network
    # Expected connection failure
    def test_owe_transition_connect_hidden_valid(self):
        self.configure('hidden')

        with self.assertRaises(iwd.NotFoundEx):
            self.validate(self.wd, self.hapd_owe, connect_hidden=True)

    # Directly connect to invalid OWE hidden network. The SSID in the OWE BSS
    # IE points to itself. And the Open BSS IE points to a non-existent SSID.
    # Expected connection failure
    def test_owe_transition_connect_hidden_invalid(self):
        self.configure('bad-hidden', wrong_ssids=True)

        with self.assertRaises(iwd.NotFoundEx):
            self.validate(self.wd, self.hapd_owe, connect_hidden=True)

    def test_owe_transition_band_info(self):
        self.configure('band', advertised_channel=3)

        self.validate(self.wd, self.hapd_owe)

    def test_owe_transition_wrong_band_info(self):
        self.configure('wrong-band', advertised_channel=2)

        self.validate(self.wd, self.hapd_open)

    # OWE Transition pair + additional open network with the same SSID
    def test_owe_transition_extra_open(self):
        self.configure('extra', second_pair=True)
        self.hapd_open2.reconfigure(self.open_ssid)
        self.hapd_owe2.disable()

        # Set the open network signal strength very low so it gets put last on
        # the network bss_list, forcing the additional open network to be
        # checked first.
        self.rule0 = self.medium.rules.create()
        self.rule0.source = self.medium.get_radio('rad0').addresses[0]
        self.rule0.signal = -4000
        self.rule0.enabled = True

        self.validate(self.wd, self.hapd_owe)

    def setUp(self):
        self.wd = IWD(True)
        self.hapd_owe = HostapdCLI(config='ssidOWE.conf')
        self.hapd_open = HostapdCLI(config='ssidOpen.conf')
        self.hapd_owe2 = HostapdCLI(config='ssidOWE-2.conf')
        self.hapd_owe2.default()
        self.hapd_open2 = HostapdCLI(config='ssidOpen-2.conf')
        self.hapd_open2.default()

        self.medium = Medium()

    def tearDown(self):
        IWD.clear_storage()

        self.wd = None
        self.hapd_open = None
        self.hapd_owe = None
        self.medium = None

    @classmethod
    def setUpClass(cls):
        pass

    @classmethod
    def tearDownClass(cls):
        IWD.clear_storage()

if __name__ == '__main__':
    unittest.main(exit=True)
