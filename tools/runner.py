#!/usr/bin/python3

from argparse import ArgumentParser, ArgumentTypeError, Namespace, SUPPRESS
from configparser import ConfigParser
from collections import namedtuple
from shutil import copy, copytree, which, rmtree
from pathlib import Path
from tempfile import mkdtemp
from glob import glob

import os
import ctypes
import fcntl
import sys
import subprocess

libc = ctypes.CDLL('libc.so.6', use_errno=True)
libc.mount.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, \
			ctypes.c_ulong, ctypes.c_char_p)

# Using ctypes to load the libc library is somewhat low level. Because of this
# we need to define our own flags/options for use with mounting.
MS_NOSUID = 2
MS_NODEV = 4
MS_NOEXEC = 8
MS_BIND = 1 << 12
MS_REC = 1 << 14
MS_PRIVATE = 1 << 18
MS_STRICTATIME = 1 << 24
CLONE_NEWNS = 0x00020000
CLONE_NEWUTS = 0x04000000
CLONE_NEWIPC = 0x08000000
CLONE_NEWNET = 0x40000000
STDIN_FILENO = 0
TIOCSTTY = 0x540E

MountInfo = namedtuple('MountInfo', 'fstype source target options flags')
DevInfo = namedtuple('DevInfo', 'target linkpath')

mounts_network = [
	MountInfo('sysfs', 'sysfs', '/sys', '', MS_NOSUID|MS_NOEXEC|MS_NODEV),
	MountInfo('cgroup2', 'none', '/sys/fs/cgroup', '', 0),
]

mounts_runtime = [
	MountInfo('tmpfs', 'tmpfs', '/dev/shm', 'mode=1777',
					MS_NOSUID|MS_NODEV|MS_STRICTATIME),
	MountInfo('tmpfs', 'tmpfs', '/run', 'mode=0755',
					MS_NOSUID|MS_NODEV|MS_STRICTATIME),
	MountInfo('tmpfs', 'tmpfs', '/tmp', '', 0),
]

mounts_common = mounts_network + mounts_runtime + [
	MountInfo('proc', 'proc', '/proc', '', MS_NOSUID|MS_NOEXEC|MS_NODEV),
	MountInfo('devpts', 'devpts', '/dev/pts', 'mode=0620',
							MS_NOSUID|MS_NOEXEC),
	MountInfo('tmpfs', 'tmpfs', '/etc', '', 0),
	MountInfo('tmpfs', 'tmpfs', '/usr/share/dbus-1', 'mode=0755',
					MS_NOSUID|MS_NOEXEC|MS_NODEV|MS_STRICTATIME),
]

dev_table = [
	DevInfo('/proc/self/fd', '/dev/fd'),
	DevInfo('/proc/self/fd/0', '/dev/stdin'),
	DevInfo('/proc/self/fd/1', '/dev/stdout'),
	DevInfo('/proc/self/fd/2', '/dev/stderr')
]

def mount(source, target, fs, flags, options=''):
	'''
		Python wrapper for libc mount()
	'''
	ret = libc.mount(source.encode(), target.encode(), fs.encode(), flags,
				options.encode())
	if ret < 0:
		errno = ctypes.get_errno()
		raise Exception("Could not mount %s (%d)" % (target, errno))

def test_path(name):
	return 'external' + name if os.path.isabs(name) else name

def unit_workdir(root, home, name):
	# The worker has a private tmpfs. Keep relative writes off the checkout.
	workdir = Path(root) / test_path(name)
	fixtures = workdir / 'unit'
	fixtures.mkdir(parents=True)

	# The build sets CERTDIR to ./unit/ for in-tree builds.
	for pattern in ('cert-*.pem', '*-settings.8021x'):
		for src in (Path(home) / 'unit').glob(pattern):
			copy(src, fixtures)

	return workdir

def job_count(value):
	jobs = int(value)
	if jobs < 1:
		raise ArgumentTypeError('job count must be positive')

	return jobs

#
# Custom argparse.Namespace class to stringify arguments in a way that can be
# directly passed to the test environment as kernel arguments. This also removes
# any None, False, or [] arguments.
#
class RunnerNamespace(Namespace):
	def worker_count(self, cpus):
		if self.hw or self.start:
			return 1

		if self.monitor and not self.log:
			return 1

		if self.unit_tests is not None:
			return self.jobs or 1

		return self.jobs or cpus

	def unit_paths(self):
		root = os.path.join(self.testhome, 'unit')
		tests = {}
		for selector in self.unit_tests.split(','):
			path = os.path.join(root, selector)
			matches = [path] if os.path.isfile(path) else glob(path)
			executables = [p for p in matches if os.path.isfile(p)
							and os.access(p, os.X_OK)]
			if not executables:
				raise ValueError("No executable test for " + selector)

			for path in sorted(executables):
				path = os.path.abspath(path)
				name = path
				if os.path.commonpath((root, path)) == root:
					name = os.path.relpath(path, self.testhome)
				tests[name] = path

		return tests

	def to_cmd(self):
		ret = ''
		for k, v in self.__dict__.items():
			if v in [None, False, [], '']:
				continue

			if type(v) is list:
				ret += '%s=%s ' % (k, ','.join(v))
			else:
				ret += '%s=%s ' % (k, str(v))

		return ret.strip()

#
# The core arguments needed both inside and outside the test environment
#
class RunnerCoreArgParse(ArgumentParser):
	def __init__(self, *args, **kwargs):
		ArgumentParser.__init__(self, *args, **kwargs)

		self.add_argument('--start', '-s',
				help='Custom init process in virtual environment',
				dest='start',
				default=None,
				type=os.path.abspath)
		self.add_argument('--verbose', '-v', metavar='<list>',
				type=lambda x: x.split(','),
				help='Comma separated list of applications',
				dest='verbose',
				default=[])
		self.add_argument('--debug', '--dbg', '-d',
				action='store_true',
				help='Enable test-runner debugging',
				dest='dbg')
		self.add_argument('--log', '-l',
				type=os.path.abspath,
				help='Directory for log files')
		self.add_argument('--compress-iwmon', action='store_true',
				help='Stream iwmon output to zstd with --log')
		self.add_argument('--monitor', '-m',
				type=os.path.abspath,
				help='Enables iwmon output to file')
		self.add_argument('--jobs', '-j', type=job_count,
				help='Number of parallel modules or unit tests')
		self.add_argument('--sub-tests', '-S',
				metavar='<subtests>',
				type=str, help='List of subtests to run',
				default=None, dest='sub_tests')
		self.add_argument('--result', '-e',
				type=os.path.abspath,
				help='Write results to this file')
		self.add_argument('--result-format', choices=('text', 'json'),
				default='text', help='Format for --result')
		self.add_argument('--hw', '-w',
				type=str,
				nargs='?',
				const=True,
				action='store',
				help='Use physical adapters for tests (passthrough)')
		self.add_argument('--medium', choices=('softmac', 'fullmac'),
				default='softmac',
				help='Kind of simulated radio to run the '
				'autotests on: mac80211_hwsim (softmac) or '
				'vwifi (fullmac)')

		# Hidden options only meant to be passed to the kernel
		self.add_argument('--testhome', help=SUPPRESS)
		self.add_argument('--monitor-parent', help=SUPPRESS)
		self.add_argument('--result-parent', help=SUPPRESS)
		self.add_argument('--status-dir', help=SUPPRESS)
		self.add_argument('--timeout', type=int, default=600,
								help=SUPPRESS)

		# Prevent --autotest/--unittest from being used together
		auto_unit_group = self.add_mutually_exclusive_group()
		auto_unit_group.add_argument('--autotests', '-A',
				metavar='<tests>',
				type=str,
				help='List of tests to run',
				default=None,
				dest='autotests')
		auto_unit_group.add_argument('--unit-tests', '-U',
				metavar='<tests>',
				type=str,
				help='List of unit tests to run',
				dest='unit_tests')

		# Prevent --valgrind/--gdb from being used together
		valgrind_gdb_group = self.add_mutually_exclusive_group()
		valgrind_gdb_group.add_argument('--gdb', '-g',
				metavar='<exec>',
				type=str,
				help='Run gdb on specified executable',
				dest='gdb')
		valgrind_gdb_group.add_argument('--valgrind', '-V',
				action='store_true',
				help='Run valgrind on IWD',
				dest='valgrind')

	# Overwrite to use a custom namespace class and parse from env
	def parse_args(self, *args):
		if len(sys.argv) > 1:
			options = super().parse_args(*args,
						namespace=RunnerNamespace())
		else:
			env = []
			for k, v in os.environ.items():
				env.append('--' + k.replace('_', '-'))
				env.append(v)

			options, _ = self.parse_known_args(env, RunnerNamespace())

		if options.hw and options.jobs and options.jobs > 1:
			self.error('--hw requires a single worker')

		return options

#
# Arguments only needed outside the test environment
#
class RunnerArgParse(RunnerCoreArgParse):
	def __init__(self, *args, **kwargs):
		RunnerCoreArgParse.__init__(self, *args, **kwargs)

		self.add_argument('--runner', '-r',
				metavar='<runner type>',
				type=str,
				help='Type of runner to use (qemu, uml, host)',
				dest='runner',
				default=None)
		self.add_argument('--kernel', '-k',
				metavar='<kernel>',
				type=os.path.abspath,
				help='Path to kernel/uml image',
				dest='kernel',
				default=None)

#
# Class to sort out what type of runner this is, returns the RunnerAbstract
# implementation.
#
class Runner:
	def __new__(self, status_dir=None):
		parser = RunnerArgParse(description='IWD Test Runner')

		args = parser.parse_args()
		if status_dir:
			args.status_dir = status_dir

		# Common options
		args.PATH = os.environ['PATH']

		if not args.testhome:
			args.testhome = os.getcwd()
			if os.path.basename(args.testhome) == 'tools':
				args.testhome = os.path.dirname(args.testhome)

		# If no runner is specified but we have a kernel image assume
		# if the kernel is executable its UML, otherwise qemu
		if not args.runner:
			if not args.kernel:
				raise Exception("Please specify --runner/--kernel")

			if os.access(args.kernel, os.X_OK):
				args.runner = 'uml'
			else:
				args.runner = 'qemu'

		if args.runner == 'uml':
			return UmlRunner(args)
		elif args.runner == 'qemu':
			return QemuRunner(args)
		else:
			raise Exception("Unknown runner %s" % args.runner)

class RunnerAbstract:
	cmdline = []
	name = "unnamed"

	def __init__(self, args):
		self.args = args

		if len(sys.argv) <= 1:
			return

		if os.path.exists('run-tests'):
			self.init = os.path.abspath('run-tests')
		elif os.path.exists('tools/run-tests'):
			self.init = os.path.abspath('tools/run-tests')
		else:
			raise Exception("Cannot locate run-tests binary")

	def start(self):
		print("Starting %s" % self.name)
		# Powering off the guest does not convey the test exit status.
		code = subprocess.call(self.cmdline)
		return code or int(not os.path.isfile(self.args.status_dir + '/passed'))

	def prepare_environment(self):
		self.args.testhome = os.path.abspath(self.args.testhome)
		sys.path.append(self.args.testhome + '/autotests/util')

		#
		# This prevents any print() calls in this script from printing unless
		# --debug is passed. For an 'always print' option use dbg()
		#
		if not self.args.dbg:
			sys.stdout = open(os.devnull, 'w')

		# Clear out any log files from other test runs
		if self.args.log:
			log = os.path.realpath(self.args.log)
			home = os.path.realpath(self.args.testhome)
			if os.path.commonpath((log, home)) == log:
				raise ValueError('--log would delete the checkout')

			for f in [os.path.join(self.args.log, file) for file in os.listdir(self.args.log)]:
				print("removing %s" % f)

				if os.path.isdir(f):
					rmtree(f)
				else:
					os.remove(f)

		fcntl.ioctl(STDIN_FILENO, TIOCSTTY, 1)

		if self.args.start:
			os.system('ip link set dev lo up')
			self._prepare_files()

	def _prepare_files(self):
		home = self.args.testhome
		dirs = ('src', 'tools', 'client', 'monitor', 'wired')
		path = [home + '/' + d for d in dirs]
		os.environ['PATH'] = ':'.join(path + [os.environ['PATH']])

		os.makedirs('/tmp/iwd', exist_ok=True)
		misc = home + '/autotests/misc'
		for name in ('certs', 'secrets'):
			copytree(misc + '/' + name, '/tmp/' + name)
		copy(misc + '/phonesim/phonesim.conf', '/tmp')

	def prepare_test(self, test):
		# Keep PIDs unique across suites. Wireless netlink socket owners
		# are identified by port ID even across network namespaces.
		flags = CLONE_NEWNS | CLONE_NEWUTS | CLONE_NEWIPC
		if not self.args.hw:
			flags |= CLONE_NEWNET
		if libc.unshare(flags) < 0:
			raise OSError(ctypes.get_errno(), "unshare failed")

		mount('none', '/', '', MS_REC | MS_PRIVATE)

		# Keep access to inputs and logs hidden by the private mounts.
		paths = {self.args.testhome, test}
		if self.args.log:
			paths.add(self.args.log)
		if self.args.monitor:
			paths.add(os.path.dirname(self.args.monitor))
		hidden = ('/tmp/', '/run/', '/dev/shm/', '/var/lib/iwd/',
							'/var/lib/dhcp/')
		saved = {p: os.open(p, os.O_PATH) for p in sorted(paths)
						if (p + '/').startswith(hidden)}

		# Remount sysfs to show the worker's network interfaces.
		mounts = mounts_runtime
		if not self.args.hw:
			mounts = mounts_network + mounts

		for entry in mounts:
			mount(entry.source, entry.target, entry.fstype,
						entry.flags, entry.options)

		for path in ('/var/lib/iwd', '/var/lib/dhcp'):
			if os.path.isdir(path):
				mount('tmpfs', path, 'tmpfs',
					MS_NOSUID | MS_NODEV, 'mode=0755')

		# Never bind a checkout over fixture storage such as /tmp/iwd.
		if saved:
			root = mkdtemp(prefix='runner-', dir='/tmp')
			for path, fd in saved.items():
				target = root + path
				if not os.path.isdir(target):
					os.makedirs(target)
					mount('/proc/self/fd/%d' % fd, target,
							'', MS_BIND | MS_REC)
				os.close(fd)

			if self.args.testhome in saved:
				self.args.testhome = root + self.args.testhome
				sys.path.insert(0, self.args.testhome + '/tools')
				sys.path.insert(1, self.args.testhome + '/autotests/util')
			if test in saved:
				test = root + test
			if self.args.log in saved:
				self.args.log = root + self.args.log
			monitor = self.args.monitor
			if monitor and os.path.dirname(monitor) in saved:
				self.args.monitor = root + monitor

		os.makedirs('/run/hostapd', exist_ok=True)
		self._prepare_files()
		return test

	# For QEMU/UML runners
	def _prepare_mounts(self, extra=[]):
		mounted = []

		for entry in mounts_common + extra:
			if entry.target in mounted:
				print("%s already mounted, skipping" % entry.target)
				continue

			os.makedirs(entry.target, exist_ok=True)

			mount(entry.source, entry.target, entry.fstype, entry.flags,
				entry.options)

			mounted.append(entry.target)

		for entry in dev_table:
			os.symlink(entry.target, entry.linkpath)

		os.setsid()

	# For QEMU/UML --log, --monitor, --result
	def _prepare_outfiles(self):
		append_gid_uid = False

		uid = int(os.environ.get('SUDO_UID', os.getuid()))
		gid = int(os.environ.get('SUDO_GID', os.getgid()))

		if self.args.log:
			if self.args.log == '/tmp':
				raise Exception('Log directly cannot be /tmp')

			append_gid_uid = True

			if not os.path.exists(self.args.log):
				os.mkdir(self.args.log)

			if gid:
				os.chown(self.args.log, uid, gid)

		if self.args.monitor:
			append_gid_uid = True

			self.args.monitor_parent = os.path.abspath(
						os.path.join(self.args.monitor, os.pardir))
			if self.args.monitor_parent == '/tmp':
				raise Exception('--monitor cannot be directly under /tmp')

		if self.args.result:
			append_gid_uid = True

			self.args.result_parent = os.path.abspath(
						os.path.join(self.args.result, os.pardir))
			if self.args.result_parent == '/tmp':
				raise Exception('--result cannot be directly under /tmp')

		if append_gid_uid:
			self.args.SUDO_UID = uid
			self.args.SUDO_GID = gid

	def stop(self):
		exit()

class QemuRunner(RunnerAbstract):
	name = "Qemu Runner"

	def __init__(self, args):
		def mount_options(id):
			return 'mount_tag=%s,security_model=passthrough,id=%s' % (id, id)

		usb_adapters = None
		pci_adapters = None
		cpus = 2
		ram = 256 * args.worker_count(cpus)

		super().__init__(args)

		if len(sys.argv) <= 1:
			return

		if not which('qemu-system-x86_64'):
			raise Exception('Cannot locate qemu binary')

		if not args.kernel or not os.path.exists(args.kernel):
			raise Exception('Cannot locate kernel image %s' % args.kernel)

		self._prepare_outfiles()

		if args.hw:
			if os.path.isfile(args.hw):
				hw_conf = ConfigParser()
				hw_conf.read(args.hw)

				if hw_conf.has_section('USBAdapters'):
					# The actual key name of the adapter
					# doesn't matter since all we need is the
					# bus/address. This gets named by the kernel
					# anyways once in the VM.
					usb_adapters = [v for v in hw_conf['USBAdapters'].values()]

			pci_adapters = self._find_pci_adapters()

		kern_log = "ignore_loglevel" if "kernel" in args.verbose else "quiet"

		if args.valgrind:
			ram *= 2

		qemu_cmdline = [
			'qemu-system-x86_64',
			'-machine', 'type=q35,accel=kvm:tcg',
			'-nodefaults', '-no-user-config', '-monitor', 'none',
			'-display', 'none', '-m', '%dM' % ram, '-nographic', '-vga',
			'none',
			'-no-reboot', '-fsdev',
			'local,id=fsdev-root,path=/,readonly=on,security_model=none,multidevs=remap',
			'-device',
			'virtio-9p-pci,fsdev=fsdev-root,mount_tag=/dev/root',
			'-chardev', 'stdio,id=chardev-serial0,signal=off',
			'-device', 'pci-serial,chardev=chardev-serial0',
			'-device', 'virtio-rng-pci',
			'-kernel', args.kernel,
			'-smp', str(cpus),
			'-append',
			'console=ttyS0,115200n8 earlyprintk=serial \
				rootfstype=9p root=/dev/root \
				rootflags=trans=virtio \
				acpi=off pci=noacpi %s ro \
				mac80211_hwsim.radios=0 init=%s %s' %
						(kern_log, self.init, args.to_cmd()),
		]

		# Add two ethernet devices for testing EAD
		qemu_cmdline.extend([
				'-net', 'nic,model=virtio',
				'-net', 'nic,model=virtio',
				'-net', 'user'
		])

		if usb_adapters:
			for bus, addr in [s.split(',') for s in usb_adapters]:
				qemu_cmdline.extend(['-usb',
							'-device',
							'usb-host,hostbus=%s,hostaddr=%s' % \
							(bus, addr)])
		if pci_adapters:
			qemu_cmdline.extend(['-enable-kvm'])
			for addr in pci_adapters:
				qemu_cmdline.extend(['-device', 'vfio-pci,host=%s' % addr])

		qemu_cmdline.extend([
			'-virtfs',
			'local,path=%s,%s' % (args.testhome, mount_options('homedir'))
		])

		if args.log:
			#
			# Creates a virtfs device that can be mounted. This mount
			# will point back to the provided log directory and is
			# writable unlike the rest of the mounted file system.
			#
			qemu_cmdline.extend([
				'-virtfs',
				'local,path=%s,%s' % (args.log,
							mount_options('logdir'))
			])

		if args.monitor:
			qemu_cmdline.extend([
				'-virtfs',
				'local,path=%s,%s' % (self.args.monitor_parent,
							mount_options('mondir'))
			])

		if args.result:
			qemu_cmdline.extend([
				'-virtfs',
				'local,path=%s,%s' % (self.args.result_parent,
							mount_options('resultdir'))
			])


		qemu_cmdline.extend(['-virtfs', 'local,path=%s,%s' %
				(args.status_dir, mount_options('statusdir'))])
		self.cmdline = qemu_cmdline

	def _find_pci_adapters(self):
		adapters = []

		try:
			files = os.listdir('/sys/module/vfio_pci/drivers/pci:vfio-pci')
		except:
			return None

		for bus_addr in files:
			if not bus_addr.startswith('0000:'):
				continue

			adapters.append(bus_addr.replace('0000:', ''))

		if len(adapters) == 0:
			return None

		return adapters

	def prepare_environment(self):
		mounts = [ MountInfo('debugfs', 'debugfs', '/sys/kernel/debug', '', 0) ]

		mounts.append(MountInfo('9p', 'homedir', self.args.testhome,
					'trans=virtio,version=9p2000.L,msize=10240', 0))

		if self.args.log:
			mounts.append(MountInfo('9p', 'logdir', self.args.log,
					'trans=virtio,version=9p2000.L,msize=10240', 0))

		if self.args.monitor:
			mounts.append(MountInfo('9p', 'mondir', self.args.monitor_parent,
					'trans=virtio,version=9p2000.L,msize=10240', 0))

		if self.args.result:
			mounts.append(MountInfo('9p', 'resultdir', self.args.result_parent,
					'trans=virtio,version=9p2000.L,msize=10240', 0))

		mounts.append(MountInfo('9p', 'statusdir', self.args.status_dir,
					'trans=virtio,version=9p2000.L,msize=10240', 0))
		self._prepare_mounts(extra=mounts)

		super().prepare_environment()

	def stop(self):
		RB_AUTOBOOT = 0x01234567
		#
		# Killing init() results in a kernel panic. For QEMU a graceful
		# exit is achieved with RB_AUTOBOOT
		#
		libc.reboot(RB_AUTOBOOT)

class UmlRunner(RunnerAbstract):
	name = "UML Runner"

	def __init__(self, args):
		super().__init__(args)

		if len(sys.argv) <= 1:
			return

		if not which(args.kernel):
			raise Exception('Cannot locate UML binary %s' % args.kernel)

		self._prepare_outfiles()

		kern_log = "ignore_loglevel" if "kernel" in args.verbose else "quiet"

		ram = 256 * args.worker_count(1)
		if self.args.valgrind:
			ram *= 2

		cmd = [args.kernel, 'rootfstype=hostfs', 'ro', f'mem={ram}M', 'mac80211_hwsim.radios=0',
				'time-travel=inf-cpu', 'eth0=mcast', 'eth1=mcast',
				'%s' % kern_log, 'init=%s' % self.init]
		cmd.extend(args.to_cmd().split(' '))

		self.cmdline = cmd

	def prepare_environment(self):
		mounts = []

		if self.args.log:
			mounts.append(MountInfo('hostfs', 'hostfs', self.args.log,
						self.args.log, 0))

		if self.args.monitor:
			mounts.append(MountInfo('hostfs', 'hostfs', self.args.monitor_parent,
						self.args.monitor_parent, 0))

		if self.args.result:
			mounts.append(MountInfo('hostfs', 'hostfs', self.args.result_parent,
						self.args.result_parent, 0))

		mounts.append(MountInfo('hostfs', 'hostfs', self.args.status_dir,
						self.args.status_dir, 0))
		mounts.append(MountInfo('hostfs', 'hostfs', self.args.testhome,
					self.args.testhome, 0))

		self._prepare_mounts(extra=mounts)

		super().prepare_environment()

	def stop(self):
		RB_POWER_OFF = 0x4321fedc
		#
		# Killing init() results in a kernel panic. For UML a graceful
		# exit is achieved with RB_POWER_OFF
		#
		libc.reboot(RB_POWER_OFF)
