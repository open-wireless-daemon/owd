"""Check the FullMAC medium's control commands without loading vwifi."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'autotests/util'))
import medium
import vwifi
sys.path.pop(0)


class FrameDelivery(unittest.TestCase):
    def setUp(self):
        self.ap = SimpleNamespace(phy='ap', addresses=['02:00:00:00:00:01'])
        sta = SimpleNamespace(phy='sta', addresses=['02:00:00:00:00:02'])
        self.address = sta.addresses[0]
        ctx = SimpleNamespace(radios=[self.ap],
                              namespaces=[SimpleNamespace(radios=[sta])])
        self.enterContext(patch.object(vwifi, 'ctx', ctx))
        self.enterContext(patch.object(medium, 'current',
                                       return_value=medium.FULLMAC))
        self.write = self.enterContext(patch.object(vwifi, 'control'))

    def test_receiving_radio(self):
        # Only serialization is tested here. The kernel validates the frame.
        medium.Medium().spoof_frame(self.ap, 2412, self.address, b'\x00\xab\xff')
        self.write.assert_called_once_with('inject sta 2412 00abff signal=-30')

    def test_unknown_receiver(self):
        for address in (None, '02:00:00:00:00:03'):
            with self.subTest(address=address), self.assertRaises(ValueError):
                medium.Medium().spoof_frame(self.ap, 2412, address, b'')
        self.write.assert_not_called()

    def test_softmac(self):
        backend = Mock()
        hwsim = SimpleNamespace(Hwsim=lambda: backend)
        with patch.object(medium, 'current', return_value=medium.SOFTMAC), \
                patch.dict(sys.modules, hwsim=hwsim):
            medium.Medium().spoof_frame(self.ap, 2437, self.address, b'\x00\xab\xff')
        backend.spoof_frame.assert_called_once_with(self.ap, 2437, self.address,
                                                    b'\x00\xab\xff')
        self.write.assert_not_called()


class ManagementRules(unittest.TestCase):
    def setUp(self):
        self.radio = SimpleNamespace(phy='phy0', addresses=['02:00:00:00:00:01'])
        self.enterContext(patch.object(vwifi, '_radios', return_value=[self.radio]))
        self.write = self.enterContext(patch.object(vwifi, 'control'))
        self.rule = vwifi.Rules().create()

    def test_count_and_rearm(self):
        rule = self.rule
        rule.destination = self.radio.addresses[0]
        rule.prefix = 'd0'
        rule.match = '05 05'
        rule.match_offset = 24
        rule.match_times = 1
        rule.enabled = True
        command = 'mgmt_filter * phy0 d0 1 24 0505 action=pass'
        self.write.assert_called_once_with(command)
        state = ('radio phy0 02:00:00:00:00:01\n'
                 'mgmt_filter * phy0 d0 1 24 050500 action=pass\n'
                 'mgmt_filter * phy0 d0 0 24 0505 action=pass\n')
        with patch('builtins.open', mock_open(read_data=state)):
            self.assertEqual(rule.match_times, 0)
            rule.enabled = False
        self.write.assert_called_with('mgmt_filter * phy0 d0 0 24 0505')
        self.write.reset_mock()
        rule.enabled = True
        self.write.assert_not_called()
        rule.match_times = 1
        self.write.assert_called_once_with(command)

    def test_frequency(self):
        self.enterContext(patch.dict(vwifi._owners, clear=True))
        rules = vwifi.Rules()
        first, second = rules.create(), rules.create()
        for rule, freq in ((first, 2417), (second, 2437)):
            rule.prefix = 'd0'
            rule.match = '04 09'
            rule.match_offset = 24
            rule.frequency = freq
            rule.match_times = 2
            rule.drop = True
            rule.enabled = True
            self.write.assert_called_with(
                'mgmt_filter * * d0 2 24 0409 freq=%d' % freq)

        state = ('mgmt_filter * * d0 2 24 0409 action=pass\n'
                 'mgmt_filter * * d0 0 24 0409 freq=2417 action=drop\n'
                 'mgmt_filter * * d0 1 24 0409 freq=2437 action=drop\n')
        with patch('builtins.open', mock_open(read_data=state)):
            self.assertEqual(first.match_times, 0)
            self.assertEqual(second.match_times, 1)
        first.remove()
        self.write.assert_called_with('mgmt_filter * * d0 0 24 0409 freq=2417')
        second.remove()
        self.write.assert_called_with('mgmt_filter * * d0 0 24 0409 freq=2437')

    def test_signal_update_in_place(self):
        # Going through the default on the way to a new level would be a
        # signal change of its own, and can cross an RSSI threshold.
        other = SimpleNamespace(phy='phy1', addresses=['02:00:00:00:00:02'])
        self.enterContext(patch.object(vwifi, '_radios',
                                       return_value=[self.radio, other]))
        rule = self.rule
        rule.source = self.radio.addresses[0]
        rule.signal = -7000
        rule.enabled = True
        self.assertCountEqual(
            [call.args[0] for call in self.write.call_args_list],
            ['signal phy1 phy0 -70', 'signal phy0 phy1 -70'])
        self.write.reset_mock()
        rule.signal = -7200
        self.assertCountEqual(
            [call.args[0] for call in self.write.call_args_list],
            ['signal phy1 phy0 -72', 'signal phy0 phy1 -72'])
        self.write.reset_mock()
        rule.signal = -7200
        self.write.assert_not_called()
        rule.enabled = False
        self.assertCountEqual(
            [call.args[0] for call in self.write.call_args_list],
            ['signal phy1 phy0 -50', 'signal phy0 phy1 -50'])

    def test_drop_added_to_signal(self):
        other = SimpleNamespace(phy='phy1', addresses=['02:00:00:00:00:02'])
        self.enterContext(patch.object(vwifi, '_radios',
                                       return_value=[self.radio, other]))
        rule = self.rule
        rule.source = self.radio.addresses[0]
        rule.signal = -7000
        rule.enabled = True
        self.write.reset_mock()
        rule.drop = True
        self.write.assert_called_once_with('filter phy0 phy1 0 -1')
        self.write.reset_mock()
        rule.remove()
        self.assertCountEqual(
            [call.args[0] for call in self.write.call_args_list],
            ['signal phy1 phy0 -50', 'signal phy0 phy1 -50',
             'filter phy0 phy1 0 0'])

    def test_shared_setting(self):
        other = SimpleNamespace(phy='phy1', addresses=['02:00:00:00:00:02'])
        self.enterContext(patch.object(vwifi, '_radios',
                                       return_value=[self.radio, other]))
        self.enterContext(patch.dict(vwifi._owners, clear=True))

        def written():
            calls = [call.args[0] for call in self.write.call_args_list]
            self.write.reset_mock()
            return calls

        def levels(dbm):
            return ['signal phy1 phy0 %d' % dbm, 'signal phy0 phy1 %d' % dbm]

        rules = []
        for signal in (-6000, -7000, -8000):
            rule = vwifi.Rules().create()
            rule.source = self.radio.addresses[0]
            rule.destination = other.addresses[0]
            rule.signal = signal
            rule.enabled = True
            rules.append(rule)

        # The driver has what the last rule to write asked for. A rule
        # that goes away without having had its way changes nothing.
        written()
        rules[0].signal = -9000
        self.assertCountEqual(written(), levels(-90))
        rules[1].remove()
        self.assertEqual(written(), [])
        # The next in line is the one that wrote before it
        rules[0].remove()
        self.assertCountEqual(written(), levels(-80))
        rules[2].remove()
        self.assertCountEqual(written(), levels(-50))
        self.assertEqual(vwifi._owners, {})

    def test_shared_counter(self):
        self.enterContext(patch.dict(vwifi._owners, clear=True))

        def frames(count):
            rule = vwifi.Rules().create()
            rule.destination = self.radio.addresses[0]
            rule.prefix = 'd0'
            if count:
                rule.match_times = count
            return rule

        # The driver counts for a selector, not for a rule. Removing one
        # of two rules would rearm the counter or lose the other's count.
        for first, second in ((1, 1), (1, None), (None, 1)):
            with self.subTest(first=first, second=second):
                a, b = frames(first), frames(second)
                a.enabled = True
                self.write.reset_mock()
                with self.assertRaises(medium.Unsupported):
                    b.enabled = True
                self.write.assert_not_called()
                a.remove()
                self.assertEqual(vwifi._owners, {})

        # A rule which is turned down in one direction has no effect in
        # the other, and is as it was before
        other = SimpleNamespace(phy='phy1', addresses=['02:00:00:00:00:02'])
        self.enterContext(patch.object(vwifi, '_radios',
                                       return_value=[self.radio, other]))
        counted = frames(1)
        counted.source = other.addresses[0]
        counted.enabled = True
        owners = { undo: dict(rules) for undo, rules in vwifi._owners.items() }
        both = vwifi.Rules().create()
        both.source = self.radio.addresses[0]
        both.destination = other.addresses[0]
        both.prefix = 'd0'
        both.bidirectional = True
        both.drop = True
        self.write.reset_mock()
        with self.assertRaises(medium.Unsupported):
            both.enabled = True
        self.write.assert_not_called()
        self.assertFalse(both.enabled)
        self.assertEqual(vwifi._owners, owners)
        both.remove()
        self.write.assert_not_called()
        counted.remove()
        self.assertEqual(vwifi._owners, {})

        # Without a count they share the selector like any other setting
        a, b = frames(None), frames(None)
        a.enabled = True
        b.enabled = True
        self.write.reset_mock()
        a.remove()
        self.write.assert_not_called()
        b.remove()
        self.write.assert_called_once_with('mgmt_filter * phy0 d0 0')

    def test_data_frames(self):
        other = SimpleNamespace(phy='phy1', addresses=['02:00:00:00:00:02'])
        self.enterContext(patch.object(vwifi, '_radios',
                                       return_value=[self.radio, other]))
        self.enterContext(patch.dict(vwifi._owners, clear=True))
        types = ('0x0800', '0x0806', '0x86dd', '0x888e')
        drop = ['filter phy1 phy0 %s -1' % t for t in types]
        clear = ['filter phy1 phy0 %s 0' % t for t in types]

        def written():
            calls = [call.args[0] for call in self.write.call_args_list]
            self.write.reset_mock()
            return calls

        # hwsim tests use one rule for data and one for QoS data. Here
        # both stand for all data, and the first to go must not undo
        # the other.
        rules = []
        for prefix in ('08', '88'):
            rule = vwifi.Rules().create()
            rule.destination = self.radio.addresses[0]
            rule.source = other.addresses[0]
            rule.prefix = prefix
            rule.drop = True
            rule.enabled = True
            self.assertCountEqual(written(), drop)
            rules.append(rule)

        rules[0].remove()
        self.assertEqual(written(), [])
        rules[1].enabled = False
        self.assertCountEqual(written(), clear)

        rule = self.rule
        rule.source = other.addresses[0]
        rule.destination = self.radio.addresses[0]
        rule.prefix = '08'
        rule.delay = 180
        rule.enabled = True
        self.assertCountEqual(written(),
                              ['filter phy1 phy0 %s 180' % t for t in types])
        for name, value in (('match', '00'), ('signal', -3000),
                            ('match_times', 1), ('frequency', 2417),
                            ('status_delay', 170)):
            bad = vwifi.Rules().create()
            bad.prefix = '08'
            bad.drop = True
            setattr(bad, name, value)
            with self.subTest(name=name), self.assertRaises(medium.Unsupported):
                bad.enabled = True

    def test_beacon_signal(self):
        # Data has no signal strength on this medium, so the signal of a
        # pair's Beacons is the signal of the pair.
        other = SimpleNamespace(phy='phy1', addresses=['02:00:00:00:00:02'])
        self.enterContext(patch.object(vwifi, '_radios',
                                       return_value=[self.radio, other]))
        self.enterContext(patch.dict(vwifi._owners, clear=True))
        rule = self.rule
        rule.source = other.addresses[0]
        rule.prefix = '80'
        rule.signal = -8400
        rule.enabled = True
        self.assertCountEqual(
            [call.args[0] for call in self.write.call_args_list],
            ['signal phy0 phy1 -84', 'signal phy1 phy0 -84'])

    def test_missing_counter(self):
        self.rule.prefix = 'd0'
        self.rule.match_times = 1
        self.rule.enabled = True
        with patch('builtins.open', mock_open()), self.assertRaises(RuntimeError):
            self.rule.match_times

    def test_drop_return_ack(self):
        rule = self.rule
        rule.source = self.radio.addresses[0]
        rule.ack_only = rule.drop = True
        rule.prefix = 'b0'
        rule.match = '01 00 00 00 13 00'
        rule.match_offset = 26
        rule.match_times = 1
        rule.enabled = True
        self.write.assert_called_once_with(
            'mgmt_filter * phy0 b0 1 26 010000001300 action=drop_ack')
        rule.remove()
        self.write.assert_called_with('mgmt_filter * phy0 b0 0 26 010000001300')

    def test_delay_return_ack(self):
        rule = self.rule
        rule.source = self.radio.addresses[0]
        rule.prefix = 'd0'
        rule.frequency = 2437
        rule.ack_only = True
        rule.delay = 12000
        rule.match_times = 1
        rule.enabled = True
        self.write.assert_called_once_with(
            'mgmt_filter * phy0 d0 1 freq=2437 action=pass status_delay=12000')
        rule.remove()
        self.write.assert_called_with('mgmt_filter * phy0 d0 0 freq=2437')

    def test_delay_broadcast_status(self):
        rule = self.rule
        rule.prefix = 'd0'
        with patch.object(medium, 'current', return_value=medium.FULLMAC):
            medium.Medium().delay_broadcast_status(rule, 170, 'rad1')
        rule.enabled = True
        self.write.assert_called_once_with(
            'mgmt_filter * * d0 -1 action=pass status_delay=170')
        # A delay without an explicit action makes vwifi pass the frame.
        # Reject a conflicting drop instead of silently delivering it.
        with self.assertRaises(medium.Unsupported):
            rule.drop = True
        self.assertFalse(rule.drop)
        self.write.assert_called_once()
        rule.remove()

        backend = Mock()
        backend.get_radio.return_value = self.radio
        hwsim = SimpleNamespace(Hwsim=lambda: backend)
        rule = SimpleNamespace()
        with patch.object(medium, 'current', return_value=medium.SOFTMAC), \
                patch.dict(sys.modules, hwsim=hwsim):
            medium.Medium().delay_broadcast_status(rule, 170, 'rad1')
        backend.get_radio.assert_called_once_with('rad1')
        self.assertEqual(vars(rule), dict(destination=self.radio.addresses[0],
                                          delay=170))

    def test_delay_association(self):
        rule = self.rule
        rule.destination = self.radio.addresses[0]
        rule.prefix = '00'
        rule.delay = 500
        rule.match_times = 1
        rule.enabled = True
        self.write.assert_called_once_with(
            'mgmt_filter * phy0 00 1 action=pass delay=500')

    def test_no_shared_counter_for_two_rules(self):
        rule = self.rule
        rule.source = self.radio.addresses[0]
        rule.prefix = 'b0'
        rule.bidirectional = True
        rule.match_times = 1
        with self.assertRaises(medium.Unsupported):
            rule.enabled = True
        self.write.assert_not_called()
