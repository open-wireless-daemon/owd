import unittest
import sys
import sys
import subprocess
from scapy.layers.dot11 import *
from scapy.arch import str2mac
try:
    from scapy.arch import get_if_raw_hwaddr
except:
    from scapy.arch.unix import get_if_raw_hwaddr
from time import time, sleep
from threading import Thread

def if_hwaddr(iff):
    return str2mac(get_if_raw_hwaddr(iff)[1])

def config_mon(iface, channel):
  """set the interface in monitor mode and then change channel using iw"""
  for command in ("ip link set dev %s down" % iface,
                  "iw dev %s set type monitor" % iface,
                  "ip link set dev %s up" % iface,
                  "iw dev %s set channel %d" % (iface, channel)):
    # Without the monitor interface no frame is sent and the test passes
    subprocess.check_call(command.split())

def beacon_frame(mac, contents):
    header = Dot11(subtype=8, addr1="ff:ff:ff:ff:ff:ff", addr2=mac, addr3=mac)
    return header / Dot11Beacon(cap=0x3101) / contents

class AP:
    def __init__(self, ssid, psk, mac=None, mode="stdio", iface="wlan0", channel=1):
        self.channel = channel
        self.iface = iface
        self.mode = mode
        if self.mode == "iface":
            if not mac:
              mac = if_hwaddr(iface)
            config_mon(iface, channel)
        if not mac:
          raise Exception("Need a mac")
        else:
          self.mac = mac
        self.boottime = time()

    def get_radiotap_header(self):
        return RadioTap()

    def dot11_beacon(self, contents):
        self.sendp(self.get_radiotap_header() / beacon_frame(self.mac, contents))

    def run(self, contents):
        interval = 0.05
        num_beacons = 100

        while num_beacons:
            self.dot11_beacon(contents)
            sleep(interval)
            num_beacons -= 1

    def start(self, contents):
       self.thread = Thread(target=self.run, args=(contents,))
       self.thread.start()

    def stop(self):
       self.thread.join()

    def sendp(self, packet, verbose=False):
        if self.mode == "stdio":
            x = packet.build()
            sys.stdout.buffer.write(struct.pack("<L", len(x)) + x)
            sys.stdout.buffer.flush()
            return
        assert self.mode == "iface"
        sendp(packet, iface=self.iface, verbose=False)
