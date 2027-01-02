#!/usr/bin/python3
import os
import re
import socket
import shutil
from gi.repository import GLib
from config import ctx
from unittest import SkipTest

import binascii

from utils import Process, terminate_via_ctrl

ctrl_count = 0

class Wpas:
    def _start_wpas(self, config_name=None, p2p=False):
        if not shutil.which('wpa_supplicant'):
            print('wpa_supplicant not found, skipping test')
            raise SkipTest

        main_interface = None
        for interface in ctx.wpas_interfaces:
            if config_name is None or interface.config == config_name:
                if main_interface is not None:
                    raise Exception('More than one wpa_supplicant interface matches given config')
                main_interface = interface

        if main_interface is None:
            raise Exception('No matching wpa_supplicant interface')

        ifname = main_interface.name
        if p2p:
            ifname = 'p2p-dev-' + ifname

        self.interface = main_interface
        self.ifname = ifname
        self.config_path = '/tmp/' + self.interface.config
        self.config = self._get_config()
        self.socket_path = self.config['ctrl_interface']

        cmd = ['wpa_supplicant', '-i', self.interface.name, '-c', self.config_path]
        if Process.is_verbose('wpa_supplicant-dbg'):
            cmd += ['-d']

        ctrl = self.socket_path + '/' + ifname
        self._remove_stale_socket(ctrl)
        self.wpa_supplicant = ctx.start_service(cmd,
                        cleanup=self._cleanup_sockets,
                        request_stop=lambda: terminate_via_ctrl(ctrl))

        self.p2p_peers = {}
        self.p2p_go_neg_requests = {}
        self.p2p_clients = {}
        self.p2p_group = None

        self._rx_data = []
        self._ctrl_request('ATTACH')

    def __init__(self, *args, **kwargs):
        self.io_watches = []
        self._replies = {}
        self.sockets = {}
        self.wpa_supplicant = None
        self.cleanup_paths = []
        self._start_wpas(*args, **kwargs)

    def _remove_stale_socket(self, path):
        # A wpa_supplicant killed during startup leaves its socket behind.
        # The path would then exist before the new instance has replaced it.
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            sock.connect(path)
        except ConnectionRefusedError:
            os.remove(path)
        except FileNotFoundError:
            pass
        finally:
            sock.close()

    def _get_config(self):
        f = open(self.config_path)
        lines = f.readlines()
        f.close()
        return dict([[v.strip() for v in kv] for kv in [l.split('#', 1)[0].split('=', 1) for l in lines] if len(kv) == 2])

    def _check_event(self, events):
        for i, data in enumerate(self._rx_data):
            if not events or any(event in data for event in events):
                # Keep later events for the next wait.
                del self._rx_data[:i + 1]
                return data

        return False

    def wait_for_event(self, event, timeout=10):
        if isinstance(event, str):
            event = (event,)
        return ctx.non_block_wait(self._check_event, timeout, event)

    def _event_parse(self, line):
        # Unescape event parameter values in '', other escaping rules not implemented
        key = None
        value = ''
        count = 0
        quoted = False
        event = {}

        def handle_eow():
            nonlocal key, value, count, event
            if count == 0:
                key = 'event'
            elif key is None:
                if not value:
                    return
                key = 'arg' + str(count)
            event[key] = value
            key = None
            value = ''
            count += 1

        for ch in line:
            if ch == '\'':
                quoted = not quoted
            elif quoted:
                value += ch
            elif ch == '=' and key is None:
                key = value
                value = ''
            elif ch in ' \n':
                handle_eow()
            else:
                value += ch
        handle_eow()
        return event

    def _handle_data_in(self, sock, *args):
        decoded = sock.recv(4096).decode('utf-8').rstrip('\n')
        # Events carry a priority prefix and may precede the command reply.
        if not re.match(r'<[0-9]>', decoded):
            self._replies[sock] = decoded
            return True

        decoded = decoded[3:]
        self._rx_data.append(decoded)

        event = self._event_parse(decoded)
        if event['event'] == 'P2P-DEVICE-FOUND':
            event.pop('event')
            event.pop('arg1')
            self.p2p_peers[event['p2p_dev_addr']] = event
        elif event['event'] == 'P2P-DEVICE-LOST':
            del self.p2p_peers[event['p2p_dev_addr']]
        elif event['event'] == 'P2P-GO-NEG-REQUEST':
            event.pop('event')
            event['p2p_dev_addr'] = event.pop('arg1')
            self.p2p_go_neg_requests[event['p2p_dev_addr']] = event
        elif event['event'] == 'P2P-GO-NEG-SUCCESS':
            event.pop('event')
            addr = event.pop('peer_dev')
            event['success'] = True
            event['p2p_dev_addr'] = addr

            if addr in self.p2p_go_neg_requests:
                self.p2p_go_neg_requests[addr].update(event)
            else:
                self.p2p_go_neg_requests[addr] = event
        elif event['event'] == 'AP-STA-CONNECTED':
            event.pop('event')
            addr = event.pop('arg1')
            self.p2p_clients[addr] = event
        elif event['event'] == 'AP-STA-DISCONNECTED':
            addr = event.pop('arg1')
            del self.p2p_clients[addr]
        elif event['event'] == 'P2P-GROUP-STARTED':
            event.pop('event')
            event['ifname'] = event.pop('arg1')
            event['role'] = event.pop('arg2')
            self.p2p_group = event
        elif event['event'] == 'P2P-GROUP-REMOVED':
            self.p2p_group = None

        return True

    def _ctrl_request(self, command, ifname=None, *, expected='OK'):
        sock = self._get_socket(ifname)
        name, _, args = command.partition(' ')
        if name in ('SET', 'P2P_SET'):
            name += ' ' + args.partition(' ')[0]
        target = f"wpa_supplicant {name} on {ifname or self.ifname}"

        sock.send(command.encode())
        ctx.non_block_wait(lambda: sock in self._replies, 10,
                           exception=TimeoutError(f"Waiting for {target}"))
        reply = self._replies.pop(sock)
        if not re.fullmatch(expected, reply):
            raise RuntimeError(f"{target} returned {reply!r}")
        return reply

    def _get_socket(self, ifname=None):
        global ctrl_count

        if ifname is None:
            ifname = self.ifname

        if ifname in self.sockets:
            return self.sockets[ifname]

        local_path = '/tmp/wpas_' + str(os.getpid()) + '_' + str(ctrl_count)
        ctrl_count = ctrl_count + 1
        remote_path = self.socket_path + '/' + ifname

        # The socket appears once wpa_supplicant has set up the interface.
        # Allow as long as for hostapd's control sockets.
        self.wpa_supplicant.wait_for_socket(remote_path, 30)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.bind(local_path)
        self.cleanup_paths.append(local_path)
        sock.connect(remote_path)
        self.cleanup_paths.append(remote_path)

        self.sockets[ifname] = sock
        watch = GLib.io_add_watch(sock, GLib.PRIORITY_DEFAULT, GLib.IO_IN,
                                  self._handle_data_in)
        self.io_watches.append(watch)
        return sock

    # Normal find phase with listen and active scan states
    def p2p_find(self):
        self._rx_data = []
        self._ctrl_request('P2P_SET disc_int 2 3 300')
        self._ctrl_request('P2P_FIND type=social')

    # Like p2p_find but uses only listen states
    def p2p_listen(self):
        self._rx_data = []
        self._ctrl_request('P2P_LISTEN')

    # Stop a p2p_find or p2p_listen
    def p2p_stop_find_listen(self):
        self._rx_data = []
        self._ctrl_request('P2P_STOP_FIND')

    def p2p_connect(self, peer, pin=None, go_intent=None):
        self._rx_data = []
        self._ctrl_request('P2P_CONNECT ' + peer['p2p_dev_addr'] + ' ' + ('pbc' if pin is None else pin) +
                        ('' if go_intent is None else ' go_intent=' + str(go_intent)))

    def p2p_accept_go_neg_request(self, request, pin=None, go_intent=None):
        self._rx_data = []
        self._ctrl_request('P2P_CONNECT ' + request['p2p_dev_addr'] + ' ' + ('pbc' if pin is None else pin) +
                        ('' if go_intent is None else ' go_intent=' + str(go_intent)))

    # Pre-accept the next GO Negotiation Request from this peer to avoid the extra Response + Request frames
    def p2p_authorize(self, peer, pin=None, go_intent=None):
        self._rx_data = []
        self._ctrl_request('P2P_CONNECT ' + peer['p2p_dev_addr'] + ' ' + ('pbc' if pin is None else pin) +
                        ('' if go_intent is None else ' go_intent=' + str(go_intent)) + ' auth')

    def p2p_set(self, key, value, **kwargs):
        self._ctrl_request('P2P_SET ' + key + ' ' + value, **kwargs)

    def set(self, key, value, **kwargs):
        self._ctrl_request('SET ' + key + ' ' + value, **kwargs)

    def dpp_enrollee_start(self, uri=None, oper_and_channel=None):
        if not oper_and_channel:
            oper_and_channel = '81/1'

        self._rx_data = []
        self._dpp_qr_id = self._ctrl_request(
                'DPP_BOOTSTRAP_GEN type=qrcode chan=%s' % oper_and_channel,
                expected='[0-9]+')
        self._dpp_uri = self._ctrl_request(
                'DPP_BOOTSTRAP_GET_URI %s' % self._dpp_qr_id, expected='DPP:.+')

        print("DPP Enrollee QR: %s" % self._dpp_uri)

        if uri:
            self._rx_data = []
            self._dpp_qr_id = self._ctrl_request('DPP_QR_CODE ' + uri,
                                                expected='[0-9]+')
            self._rx_data = []
            self._ctrl_request('DPP_AUTH_INIT peer=%s role=enrollee' % self._dpp_qr_id)
        else:
            self._ctrl_request('DPP_CHIRP own=%s iter=100' % self._dpp_qr_id)

        return self._dpp_uri

    def dpp_configurator_create(self, uri=None):
        self._rx_data = []
        self._dpp_conf_id = self._ctrl_request('DPP_CONFIGURATOR_ADD',
                                              expected='[0-9]+')

        if not uri:
            print("DPP Configurator ID: %s" % self._dpp_conf_id)
            return

        self._rx_data = []
        self._dpp_qr_id = self._ctrl_request('DPP_QR_CODE ' + uri,
                                            expected='[0-9]+')

        print("DPP Configurator ID: %s. DPP QR ID: %s" % (self._dpp_conf_id, self._dpp_qr_id))

    def dpp_configurator_start(self, ssid, passphrase, freq=None):
        ssid = binascii.hexlify(ssid.encode()).decode()
        passphrase = binascii.hexlify(passphrase.encode()).decode()

        cmd = 'DPP_AUTH_INIT peer=%s conf=sta-psk ssid=%s pass=%s ' % (self._dpp_qr_id, ssid, passphrase)

        if freq:
            cmd += 'neg_freq=%u ' % freq

        self._rx_data = []
        self._ctrl_request(cmd)
        self.wait_for_event('DPP-AUTH-SUCCESS', timeout=30)
        self.wait_for_event('DPP-CONF-SENT')

    def dpp_bootstrap_gen(self, type='qrcode', curve=None):
        cmd = f'DPP_BOOTSTRAP_GEN type={type}'

        if curve:
            cmd += f' curve={curve}'

        self._rx_data = []
        self._dpp_id = self._ctrl_request(cmd, expected='[0-9]+')

    def dpp_pkex_add(self, code, identifier=None, version=None, initiator=False, role=None):
        cmd = f'DPP_PKEX_ADD own={self._dpp_id}'

        if identifier:
            cmd += f' identifier={identifier}'

        if initiator:
            cmd += f' init=1'

        if version:
            cmd += f' ver={version}'

        if role:
            cmd += f' role={role}'

        cmd += f' code={code}'

        self._rx_data = []
        self._ctrl_request(cmd, expected='[0-9]+')

    def dpp_pkex_remove(self):
        self._rx_data = []
        self._ctrl_request("DPP_PKEX_REMOVE *")

    def dpp_listen(self, freq):
        self._rx_data = []
        self._ctrl_request(f'DPP_LISTEN {freq}')

    def dpp_stop_listen(self):
        self._rx_data = []
        self._ctrl_request("DPP_STOP_LISTEN")

    def dpp_configurator_remove(self):
        self._ctrl_request('DPP_CONFIGURATOR_REMOVE *')
        self._ctrl_request('DPP_BOOTSTRAP_REMOVE *')

    def disconnect(self):
        self._ctrl_request('DISCONNECT')

    def _cleanup_sockets(self):
        self.wpa_supplicant = None
        for watch in self.io_watches:
            GLib.source_remove(watch)
        self.io_watches.clear()
        self._replies.clear()
        for ifname in self.sockets:
            self.sockets[ifname].close()
        self.sockets = {}
        for path in self.cleanup_paths:
            if os.path.exists(path):
                os.remove(path)
        self.cleanup_paths = []

    def clean_up(self):
        if self.wpa_supplicant is not None:
            ctx.stop_process(self.wpa_supplicant)

    def __del__(self):
        self.clean_up()
