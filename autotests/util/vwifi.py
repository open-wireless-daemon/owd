#!/usr/bin/python3
'''
    Control of the vwifi FullMAC simulator, which stands in for
    mac80211_hwsim when the tests run on fullmac radios. Tests use it
    through medium.Medium.

    vwifi normally carries data as Ethernet frames. A test can also
    inject an 802.11 frame directly into a radio. Rules can drop or
    delay traffic between two radios and set the signal strength.
    Management frames also support matching by subtype and content,
    counting and ACK loss. A rule on data frames covers IPv4, ARP, IPv6
    and EAPoL, whatever the subtype of the frame.
'''
from config import ctx

CONTROL = '/sys/kernel/debug/vwifi/control'

# vwifi filters data by EtherType. Together these stand for "data frames".
DATA = ('0x0800', '0x0806', '0x86dd', '0x888e')

# What each rule has asked of the driver, by the command that undoes it:
# { undo: { rule: command } }, in the order of writing. Two rules may want
# the same thing, such as one for data frames and one for QoS data frames.
# The driver holds one setting for each, that of the last rule to write.
_owners = {}

def _counted(command):
    '''Whether a command is a frame rule with a limited number of matches.'''
    fields = command.split()

    return fields[0] == 'mgmt_filter' and int(fields[4]) >= 0

def control(command):
    with open(CONTROL, 'w') as f:
        f.write(command)

def _unsupported(what):
    from medium import Unsupported

    raise Unsupported('%s is not possible on a fullmac radio. Mark the test '
                        'softmac_only if it cannot do without.' % what)

def _radios():
    return [radio for ns in [ctx] + ctx.namespaces for radio in ns.radios]

def _phy(address):
    if not address:
        return None

    for radio in _radios():
        if address in radio.addresses:
            return radio.phy

    raise ValueError('No radio has the address %s' % address)

class Radio:
    '''A radio as tests see it. Mirrors hwsim.Radio.'''
    def __init__(self, radio):
        self._radio = radio

    @property
    def name(self):
        return self._radio.phy

    @property
    def addresses(self):
        return list(self._radio.addresses)

class Rule:
    '''
        Mirrors the properties of hwsim.Rule which have a meaning here:

        source, destination     Addresses of the two radios. Either may be
                                left unset to mean every radio.
        bidirectional           Apply in both directions.
        signal                  Signal strength in mBm, as in hwsim.
        drop, delay             Drop the frames, or hold them back (ms).
        prefix                  Only management frames starting with these
                                bytes (hex). The first byte is the frame
                                control byte, which selects the subtype.
        match, match_offset     Only management frames with these bytes
                                (hex) at this offset.
        frequency               Only management frames on this frequency
                                in MHz. Zero matches all frequencies.
        match_times             Number of management frames left to match.
        ack_only                Match the return ACK of a management frame.
        status_delay            Hold back the TX status (ms), including
                                for broadcasts which have no ACK.
        enabled
    '''
    _softmac = ('priority',)

    def __init__(self, rules):
        self.__dict__['_rules'] = rules
        self.__dict__['_undo'] = []
        self.__dict__['_applied'] = {}
        self.__dict__['_values'] = dict(source=None, destination=None,
                bidirectional=False, signal=0, drop=False, delay=0,
                ack_only=False, drop_ack=True, frequency=0, status_delay=0,
                prefix=None, match=None, match_offset=0, match_times=-1,
                enabled=False)

    def __getattr__(self, name):
        if name == 'match_times' and self._undo and self._values[name] > 0:
            # The clear command names the same selector, with count 0.
            # Reopen debugfs for each poll to get a fresh snapshot.
            key = self._undo[0].split()
            with open(CONTROL) as f:
                for line in f:
                    fields = line.partition(' action=')[0].split()
                    if fields[:4] == key[:4] and fields[5:] == key[5:]:
                        return int(fields[4])

            raise RuntimeError('Missing vwifi rule: ' + self._undo[0])

        try:
            return self._values[name]
        except KeyError:
            raise AttributeError(name)

    def __setattr__(self, name, value):
        if name in self._softmac:
            _unsupported('The rule property "%s"' % name)

        if name not in self._values:
            raise AttributeError(name)

        old = dict(self._values)

        # Editing or disabling a rule must not rearm a spent counter.
        if name != 'match_times':
            self._values['match_times'] = self.match_times
        elif value is None or value < 0:
            value = -1

        self._values[name] = value
        try:
            self._apply(rearm=name == 'match_times')
        except Exception:
            # Nothing was written. The rule is as it was.
            self.__dict__['_values'] = old
            raise

    def _pairs(self):
        '''
            (source, destination) wiphy names of every pair of radios the
            rule covers.
        '''
        phys = [radio.phy for radio in _radios()]
        src = _phy(self.source)
        dst = _phy(self.destination)
        pairs = [(a, b) for a in ([src] if src else phys)
                    for b in ([dst] if dst else phys) if a != b]

        if self.bidirectional:
            pairs += [(b, a) for a, b in pairs]

        return list(dict.fromkeys(pairs))

    def _wildcards(self):
        '''
            As _pairs, with "*" for a side the rule leaves open. The frame
            filter takes it, and a limited count then applies to the rule
            as a whole and not to each pair of radios.
        '''
        src = _phy(self.source) or '*'
        dst = _phy(self.destination) or '*'

        if self.bidirectional and src != dst:
            return [(src, dst), (dst, src)]

        return [(src, dst)]

    def _frames(self):
        '''
            The frames the rule is limited to: None for no limit, "data"
            for data frames, or (subtype, pattern) for management frames.
        '''
        prefix = (self.prefix or '').replace(' ', '').lower()
        match = (self.match or '').replace(' ', '').lower()
        if not prefix and not match:
            return None

        if not prefix:
            return '*', ' %d %s' % (self.match_offset, match)

        # Bits 2 and 3 of the frame control byte are the frame type
        kind = int(prefix[:2], 16) & 0x0c
        if kind == 0x08:
            if match or len(prefix) > 2:
                _unsupported('Matching the contents of data frames')

            return 'data'

        if kind:
            _unsupported('Matching control frames (prefix %s)' % prefix)

        if match and len(prefix) > 2:
            _unsupported('A rule with both a match and a prefix longer than '
                                'the frame control byte')

        if match:
            return prefix[:2], ' %d %s' % (self.match_offset, match)

        return prefix[:2], ' 1 ' + prefix[2:] if len(prefix) > 2 else ''

    def _commands(self):
        '''
            The control commands which put the rule into effect, each
            keyed by the command which takes it back.
        '''
        commands = {}

        if not self.drop_ack:
            _unsupported('Exempting ACKs from a drop rule')

        count = self._values['match_times']
        frames = self._frames()

        # Only scan results and RSSI reports have a signal strength here,
        # so the signal of Beacons or Probe Responses is that of the pair.
        if frames in (('80', ''), ('50', '')) and self.signal and \
                    not self.drop and not self.delay and count < 0:
            frames = None

        if (self.frequency or self.status_delay) and \
                    (not frames or frames == 'data'):
            _unsupported('Frequency or TX status delay without a '
                            'management frame selector')

        if frames == 'data':
            if self.signal or self.ack_only or count >= 0:
                _unsupported('Signal, ACK loss or counting for data frames')
            if not self.drop and not self.delay:
                return commands

            for a, b in self._pairs():
                for ethertype in DATA:
                    commands['filter %s %s %s 0' % (a, b, ethertype)] = \
                            'filter %s %s %s %d' % (a, b, ethertype,
                                    -1 if self.drop else self.delay)

            return commands

        if frames:
            subtype, pattern = frames
            if self.frequency:
                # The frequency also identifies the counter and the rule
                # to remove when the test disables it.
                pattern += ' freq=%d' % self.frequency

            pairs = self._wildcards()
            if self.signal or (self.drop and (self.delay or self.status_delay)):
                _unsupported('Per-frame signal or delayed drops')
            if count > 0 and len(pairs) > 1:
                _unsupported('Sharing a counter across two directions')
            if self.ack_only and not (self.drop or self.delay):
                _unsupported('Matching an ACK without dropping or delaying it')
            if self.ack_only and self.status_delay:
                _unsupported('Combining an ACK rule with a TX status delay')
            if not count:
                return commands

            options = '' if self.drop else ' action=pass'
            status_delay = self.status_delay
            if self.ack_only:
                # hwsim tests the original frame bytes on the reverse
                # hop. vwifi changes the sender's TX status instead.
                pairs = [(b, a) for a, b in pairs]
                if self.drop:
                    options = ' action=drop_ack'
                else:
                    status_delay = self.delay
            elif self.delay:
                options += ' delay=%d' % self.delay
            if status_delay:
                options += ' status_delay=%d' % status_delay

            for a, b in pairs:
                commands['mgmt_filter %s %s %s 0%s' %
                                (a, b, subtype, pattern)] = \
                        'mgmt_filter %s %s %s %d%s%s' % \
                                (a, b, subtype, count, pattern, options)

            return commands

        if self.ack_only or count >= 0:
            _unsupported('Matching ACKs or counting without a '
                            'management frame selector')

        for a, b in self._pairs():
            if self.signal:
                dbm = max(-127, min(-1, self.signal // 100))
                # hwsim sets the strength at which b hears a. vwifi keeps
                # one value per station and AP, so set it whichever of the
                # two is the station.
                for sta, ap in ((b, a), (a, b)):
                    commands['signal %s %s -50' % (sta, ap)] = \
                            'signal %s %s %d' % (sta, ap, dbm)

            if self.drop:
                commands['filter %s %s 0 0' % (a, b)] = \
                        'filter %s %s 0 -1' % (a, b)
            elif self.delay:
                commands['filter %s %s 0 0' % (a, b)] = \
                        'filter %s %s 0 %d' % (a, b, self.delay)

        return commands

    def _apply(self, rearm=False):
        '''
            Bring the driver in line with the rule. Overwrite what changed
            in place: taking a setting back to its default on the way to a
            new value would be an event of its own, such as a signal level
            which neither the old nor the new value stands for. @rearm
            writes frame rules again even if unchanged, to reset the count.
        '''
        wanted = self._commands() if self.enabled else {}
        applied = self.__dict__['_applied']

        changed = { undo: command for undo, command in wanted.items()
                        if applied.get(undo) != command or
                        (rearm and command.startswith('mgmt_filter')) }

        # Look at everything before writing anything, so that a rule which
        # is turned down has no part of it in effect
        for undo, command in changed.items():
            others = [c for rule, c in _owners.get(undo, {}).items()
                        if rule != id(self)]
            # The driver has one counter for a selector. It could not
            # tell whose frames it has counted.
            if others and any(map(_counted, others + [command])):
                _unsupported('Two rules on the same frames, one of which '
                                'counts them')

        for undo, command in changed.items():
            owners = _owners.setdefault(undo, {})
            control(command)
            applied[undo] = command
            # Last to write
            owners.pop(id(self), None)
            owners[id(self)] = command

        for undo in [u for u in applied if u not in wanted]:
            del applied[undo]
            owners = _owners.get(undo, {})
            effective = list(owners)[-1:] == [id(self)]
            mine = owners.pop(id(self), None)
            if not owners:
                _owners.pop(undo, None)

            # Another rule may still want this. If the driver has what
            # this rule wrote, hand it what the other one asked for. If
            # not, or if they asked for the same, there is nothing to do.
            if owners:
                command = list(owners.values())[-1]
                if not effective or command == mine:
                    continue
            else:
                command = undo

            try:
                control(command)
            except OSError:
                # The radio may be gone already
                pass

        self.__dict__['_undo'] = list(applied)

    def remove(self):
        self._values['enabled'] = False
        self._apply()
        self._rules._remove(self)

class Rules:
    '''Mirrors hwsim.RuleSet.'''
    def __init__(self):
        self._rules = {}
        self._next = 0

    def create(self):
        rule = Rule(self)
        self._rules[self._next] = rule
        self._next += 1
        return rule

    def remove_all(self):
        for rule in list(self._rules.values()):
            rule.remove()

    def _remove(self, rule):
        for key, value in list(self._rules.items()):
            if value is rule:
                del self._rules[key]

    def __getitem__(self, key):
        return self._rules[key]

    def __delitem__(self, key):
        self._rules[key].remove()

    def __iter__(self):
        return iter(self._rules)

    def __len__(self):
        return len(self._rules)

    def keys(self):
        return self._rules.keys()

    def values(self):
        return self._rules.values()

class Vwifi:
    # Rules outlive the Medium object a test happened to create them with
    rules = Rules()

    @property
    def radios(self):
        return {radio.phy: Radio(radio) for radio in _radios()}

    def get_radio(self, name):
        radio = ctx.get_radio(name)
        return Radio(radio) if radio else None

    def spoof_frame(self, radio, freq, station, frame):
        # The sender is already in address 2. vwifi takes the receiving
        # wiphy, even when the radio has moved to another test namespace.
        dst = _phy(station)
        if not dst:
            raise ValueError('Frame injection needs a destination')

        control('inject %s %d %s signal=-30' % (dst, freq, frame.hex()))

    def roam(self, station, bssid, handshake_delay):
        if handshake_delay is None:
            handshake_delay = -1

        control('roam %s %s %d' % (station.name, bssid, handshake_delay))
