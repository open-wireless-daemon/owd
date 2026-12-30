#!/usr/bin/python3
'''
    The simulated medium that a test's radios share, and decorators to
    say which kind of radio a test is written for.

    The autotests run on one of two kinds of simulated radio:

    softmac     mac80211_hwsim. The supplicant sends its own
                Authentication and Association frames.
    fullmac     vwifi. The "firmware" authenticates and associates
                on a single Connect command, and can roam on its own.

    Most tests apply to both and need no decorator.
'''
from functools import partial
import re
import unittest

import config

SOFTMAC = 'softmac'
FULLMAC = 'fullmac'

class Unsupported(Exception):
    '''
        The test asked the medium for something this kind of radio
        cannot do. Such a test should be marked softmac_only or
        fullmac_only.
    '''

def current():
    return config.ctx.args.medium

def _only(medium, reason):
    if not isinstance(reason, str) or not reason:
        raise TypeError('State why the test only applies to %s' % medium)

    def decorate(test):
        # Add to the marks made on this very object. A class does not add
        # to the list of its base class, which _marks finds by itself.
        test._medium_only = vars(test).get('_medium_only', ()) + \
                                ((medium, reason),)
        return test

    return decorate

def softmac_only(reason):
    '''
        Mark a test method or TestCase class which only applies to
        softmac radios. On a fullmac run it is left out altogether:
        it is neither run nor reported as skipped.
    '''
    return _only(SOFTMAC, reason)

def fullmac_only(reason):
    '''
        Mark a test method or TestCase class which only applies to
        fullmac radios. See softmac_only.
    '''
    return _only(FULLMAC, reason)

def _marks(test):
    '''
        Every mark which bears on a loaded test case: those on its method
        and those on its class and the classes that one inherits from.
    '''
    method = getattr(type(test), test._testMethodName)
    marks = list(getattr(method, '_medium_only', ()))

    for cls in type(test).__mro__:
        marks += vars(cls).get('_medium_only', ())

    return marks

def unreachable(test):
    '''
        Why a loaded test case can run on neither medium, or None. A test
        with marks for both media, be they on the method, its class or a
        base class, would otherwise be left out of every run without
        anybody noticing.
    '''
    marks = _marks(test)
    if len({medium for medium, reason in marks}) < 2:
        return None

    return 'This test is unreachable: it is marked ' + ' and '.join(
                '%s only (%s)' % mark for mark in dict.fromkeys(marks))

def applies(test):
    '''
        Whether a loaded test case applies to the medium of this run. An
        unreachable test applies to both, so that it can fail. unittest
        looks at its own skip marks first: a class marked with one of
        those is skipped and does not fail.
    '''
    media = {medium for medium, reason in _marks(test)}

    return len(media) != 1 or current() in media

def applicable_tests(suite):
    '''
        The tests of a suite which apply to the medium of this run. The
        others are not skipped: such a test does not exist as far as this
        run and its report are concerned. An unreachable test stays, and
        fails.
    '''
    kept = type(suite)()
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            kept.addTest(applicable_tests(test))
        elif applies(test):
            reason = unreachable(test)
            if reason:
                setattr(test, test._testMethodName, partial(test.fail, reason))

            kept.addTest(test)

    return kept

def features(module):
    '''
        The firmware features which a test module asks for on its fullmac
        radios, as { radio name: features }. The module names them by the
        radio names of hw.conf:

        FULLMAC_FEATURES = { 'rad2': ('fw_roam', 'psk_offload') }

        Radios are created once for a module, so this is a property of
        the module and not of a test. It has no effect on a softmac run.
    '''
    wanted = getattr(module, 'FULLMAC_FEATURES', {})
    if not isinstance(wanted, dict):
        raise TypeError('FULLMAC_FEATURES maps radio names to features')

    radios = {}
    for name, value in wanted.items():
        value = (value,) if isinstance(value, str) else tuple(value)
        # One name each: "a,b" would reach the driver as two features
        # while the runner took it for one
        if not isinstance(name, str) or not value or \
                    not all(isinstance(f, str) and
                            re.fullmatch('[a-z0-9_]+', f) for f in value):
            raise TypeError('FULLMAC_FEATURES maps radio names to features')

        radios[name] = value

    return radios

class Medium:
    '''
        What the test's radios transmit through.

        rules       Rules which change how frames travel between
                    radios: signal strength, drops and delays.
                    rules.create() returns a disabled rule; set
                    its properties and then enabled.
        radios      The radios of this test, by wiphy name.
    '''
    def __init__(self):
        if current() == FULLMAC:
            from vwifi import Vwifi
            self._backend = Vwifi()
        else:
            from hwsim import Hwsim
            self._backend = Hwsim()

    @property
    def rules(self):
        return self._backend.rules

    @property
    def radios(self):
        return self._backend.radios

    def get_radio(self, name):
        '''The radio with this hw.conf name, e.g. "rad0".'''
        return self._backend.get_radio(name)

    def delay_broadcast_status(self, rule, delay, spare_radio):
        '''
            Delay the TX status of a broadcast by delay milliseconds.
            Give the name of a radio which takes no part in the exchange.
        '''
        if current() == FULLMAC:
            rule.status_delay = delay
        else:
            # hwsim reports the status after the last copy has gone
            # out. Delay just the copy sent to the spare radio.
            rule.destination = self.get_radio(spare_radio).addresses[0]
            rule.delay = delay

    def spoof_frame(self, radio, freq, station, frame):
        """Deliver a complete 802.11 frame without FCS to a simulated peer."""
        self._backend.spoof_frame(radio, freq, station, frame)

    def spoof_disassociate(self, radio, freq, station):
        from scapy.all import Dot11, Dot11Disas

        ap = radio.addresses[0]
        hdr = Dot11(addr1=station, addr2=ap, addr3=ap)
        self.spoof_frame(radio, freq, station, bytes(hdr/Dot11Disas(reason=7)))

    def spoof_deauthenticate(self, radio, freq, station):
        from scapy.all import Dot11, Dot11Deauth

        ap = radio.addresses[0]
        hdr = Dot11(addr1=station, addr2=ap, addr3=ap)
        self.spoof_frame(radio, freq, station, bytes(hdr/Dot11Deauth(reason=6)))

    def _spoof_eapol(self, radio, freq, station, payload):
        from scapy.all import Dot11, LLC, SNAP

        ap = radio.addresses[0]
        hdr = Dot11(type="Data", addr1=station, addr2=ap, addr3=ap)
        # Preserve the original SoftMAC frames. A FullMAC station
        # decapsulates data from the AP only with From DS set.
        if current() == FULLMAC:
            hdr.FCfield = 'from_DS'

        self.spoof_frame(radio, freq, station, bytes(hdr/LLC()/SNAP()/payload))

    def spoof_eap_fail(self, radio, freq, station):
        from scapy.all import EAP, EAPOL

        frame = EAPOL(version="802.1X-2001")/EAP(code="Failure")
        self._spoof_eapol(radio, freq, station, frame)

    def spoof_invalid_ptk_1_of_4(self, radio, freq, station):
        import struct
        from scapy.all import EAPOL

        # Message 1 with the Install bit set. For FullMAC use the
        # PSK-SHA256 descriptor version and a fresh replay counter so
        # the supplicant reaches the Install check.
        fullmac = current() == FULLMAC
        try:
            from scapy.contrib.wpa_eapol import WPA_key
        except ImportError:
            from scapy.layers.eap import EAPOL_KEY

            if fullmac:
                key = EAPOL_KEY(key_descriptor_type=2, key_type=1,
                                key_descriptor_type_version=3, has_key_mic=0,
                                install=1, key_ack=1, key_replay_counter=100,
                                key_length=16)
            else:
                key = EAPOL_KEY(key_descriptor_type=2, install=1, key_ack=1,
                                key_replay_counter=1)
        else:
            key = WPA_key(descriptor_type=2,
                          key_info=0x00cb if fullmac else 0x00ca,
                          replay_counter=struct.pack(">Q", 100))

        frame = EAPOL(version="802.1X-2004", type="EAPOL-Key")/key
        self._spoof_eapol(radio, freq, station, frame)

    def firmware_roam(self, station, bssid, handshake_delay=0):
        '''
            Have the firmware of a station radio move to another AP
            of the network it is connected to. The radio needs the
            fw_roam feature.

            The station learns of the roam at once. handshake_delay
            holds the new AP's 4-way handshake back by so many
            milliseconds, and None keeps it from starting at all.
        '''
        if current() != FULLMAC:
            raise Unsupported('Only a fullmac radio roams by itself')

        self._backend.roam(station, bssid, handshake_delay)
