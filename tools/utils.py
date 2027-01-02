import os
import subprocess
import signal
import fcntl
import sys
import shutil
import dbus

from contextlib import contextmanager, ExitStack
from datetime import datetime
from gi.repository import GLib
from pathlib import Path
from re import fullmatch
from socket import AF_UNIX, SOCK_DGRAM, socket
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from runner import RunnerCoreArgParse

def timeout(seconds):
	"""Override the runner's timeout for one test method, in seconds."""
	if not isinstance(seconds, int) or seconds <= 0:
		raise ValueError("timeout must be a positive number of seconds")

	def decorate(method):
		method._test_timeout = seconds
		return method

	return decorate

def _raise_error(error):
	raise error

@contextmanager
def cgroup(name):
	entries = Path('/proc/self/cgroup').read_text().splitlines()
	path = next(line[3:] for line in entries if line.startswith('0::'))
	parent = Path('/sys/fs/cgroup' + path)
	group = parent / name
	group.mkdir()
	try:
		yield group
	finally:
		# A crashed worker may leave nested groups and untracked children.
		# Older kernels lack cgroup.kill. Never reuse a dirty guest.
		kill = group / 'cgroup.kill'
		if kill.exists():
			kill.write_text('1')

		deadline = monotonic() + 5
		while 'populated 1' in (group / 'cgroup.events').read_text():
			if monotonic() >= deadline:
				raise RuntimeError("Processes left in %s" % group)
			sleep(0.01)

		for path, _, _ in os.walk(group, topdown=False):
			os.rmdir(path)

@contextmanager
def process_scope(name):
	# Children inherit our cgroup at fork, even if they later daemonize.
	with cgroup(name) as group:
		previous = Process.cleanup_stack
		(group / 'cgroup.procs').write_text('0')
		try:
			with ExitStack() as stack:
				Process.cleanup_stack = stack
				yield
		finally:
			Process.cleanup_stack = previous
			(group.parent / 'cgroup.procs').write_text('0')

def open_log(path, mode='a'):
	gid = int(os.environ.get('SUDO_GID', os.getgid()))
	uid = int(os.environ.get('SUDO_UID', os.getuid()))
	directory = os.path.dirname(path)
	if not os.path.isdir(directory):
		os.makedirs(directory, exist_ok=True)
		os.chown(directory, uid, gid)

	f = open(path, mode)
	os.fchown(f.fileno(), uid, gid)
	return f

def terminate_via_ctrl(path):
	# SIGTERM can arrive between eloop's signal check and select().
	# A control request stays readable until the daemon handles it.
	try:
		with TemporaryDirectory(dir='/tmp') as tmp, \
				socket(AF_UNIX, SOCK_DGRAM) as ctrl:
			# Use a pathname to cross network namespaces.
			ctrl.bind(tmp + '/ctrl')
			ctrl.settimeout(1)
			ctrl.connect(path)
			ctrl.send(b'TERMINATE')
			return ctrl.recv(16) == b'OK\n'
	except OSError:
		return False

class Process(subprocess.Popen):
	processes = set()
	cleanup_stack = None
	service_exit = None
	testargs = RunnerCoreArgParse().parse_args()

	def __init__(self, args, namespace=None, outfile=None, env=None,
			check=False, cleanup=None, service=False, logfile=None,
			log_pipe=None, request_stop=None):
		self.write_fds = []
		self.io_watch = None
		self.cleanup = cleanup
		self.verbose = False
		self.out = ''
		self.hup = False
		self.killed = False
		self.namespace = namespace
		self.request_stop = request_stop
		self.expected_exits = ()

		if logfile is None:
			logfile = args[0]
			if os.path.dirname(logfile):
				logfile = 'commands' + os.path.abspath(logfile)

		if not shutil.which(args[0]):
			raise Exception("%s is not found on system" % args[0])

		if Process.is_verbose(args[0], log=False):
			self.verbose = True

		# iwctl may wait for a full scan before connecting.
		wait_timeout = 30 if os.path.basename(args[0]) == 'iwctl' else 10

		if namespace:
			args = ['ip', 'netns', 'exec', namespace] + args
			logfile += '-%s' % namespace

		self.service = logfile if service else None
		if outfile:
			self.write_fds.append(open_log(outfile))

		# Let the monitor write directly to zstd. Keep watching stderr
		# for errors and hangup so service supervision is unchanged.
		if log_pipe is not None:
			self.write_fds.append(log_pipe)
			stdout = log_pipe
			stderr = subprocess.PIPE
		else:
			if self.testargs.log:
				path = os.path.join(self.testargs.log, logfile)
				self.write_fds.append(open_log(path))
			stdout = subprocess.PIPE
			stderr = subprocess.STDOUT

		super().__init__(args, stdout=stdout, stderr=stderr, env=env,
							cwd=os.getcwd())
		self.pipe = self.stderr if log_pipe is not None else self.stdout
		self.processes.add(self)
		if self.cleanup_stack is not None:
			self.cleanup_stack.callback(self.kill)

		# Set as non-blocking so read() in the IO callback doesn't block forever
		fl = fcntl.fcntl(self.pipe, fcntl.F_GETFL)
		fcntl.fcntl(self.pipe, fcntl.F_SETFL, fl | os.O_NONBLOCK)

		self.io_watch = GLib.io_add_watch(self.pipe, GLib.IO_IN |
						GLib.IO_HUP | GLib.IO_ERR, self.process_io)

		print("Starting process {}".format(self.args))

		if check:
			self.wait(wait_timeout)
			self.killed = True
			if self.returncode != 0:
				raise subprocess.CalledProcessError(returncode=self.returncode,
									cmd=args)

	@staticmethod
	def is_verbose(process, log=True):
		exclude = ['iwd-rtnl']
		process = os.path.basename(process)

		if Process.testargs is None:
			return False

		# every process is verbose when logging is enabled
		if log and Process.testargs.log and process not in exclude:
			return True

		if process in Process.testargs.verbose:
			return True

		# Special case here to enable verbose output with valgrind running
		if process == 'valgrind' and 'iwd' in Process.testargs.verbose:
			return True

		# Handle any regex matches
		for item in Process.testargs.verbose:
			try:
				if fullmatch(item, process):
					return True
			except Exception as e:
				print("%s is not a valid regex" % item)

		return False

	@staticmethod
	def _write_io(instance, data, stdout=True):
		for f in instance.write_fds:
			for c in data:
				f.write(c)
				if c == '\n':
					stamp = datetime.strftime(datetime.now(), "%Y-%m-%d %H:%M:%S.%f")
					f.write(stamp + ': ')

			# Write out a separator so multiple process calls per
			# test are easier to read.
			if instance.hup:
				f.write("Terminated: {}\n\n".format(instance.args))

			f.flush()

		if instance.verbose and stdout:
			sys.__stdout__.write(data)
			sys.__stdout__.flush()

	@classmethod
	def write_separators(cls, sep):
		written = set()
		for proc in cls.processes:
			cls._write_io(proc, sep, stdout=False)
			written.update(Path(f.name) for f in proc.write_fds
							if isinstance(f.name, str))

		# Include logs from commands that have already exited.
		if cls.testargs.log:
			for path in Path(cls.testargs.log).rglob('*'):
				# Only the compressor can write to a zstd frame.
				if path.suffix == '.zst':
					continue
				if path.is_file() and path not in written:
					with path.open('a') as f:
						f.write(sep)

	def process_io(self, source, condition):
		self.hup = bool(condition & GLib.IO_HUP)
		data = source.read()
		if data:
			data = data.decode('utf-8', errors='replace')
			self.out += data
			self._write_io(self, data)

		if not self.hup:
			return True

		try:
			self.wait()
			bt = self.out.partition("++++++++ backtrace ++++++++")
			if bt[1]:
				raise RuntimeError(f"Process {self.args[0]} crashed!\n{bt[1] + bt[2]}")
		except Exception as e:
			# GLib swallows callback exceptions. Report them at scope exit.
			if self.cleanup_stack is None:
				raise
			self.cleanup_stack.callback(_raise_error, e)

		return False

	def _check_running(self, target):
		# A process that has exited will never provide the target, so
		# report that now rather than waiting for the timeout.
		code = self.poll()
		if code is None:
			return

		name = self.args[4 if self.namespace else 0]
		reason = 'signal %d' % -code if code < 0 else 'status %d' % code
		raise RuntimeError("%s exited (%s) before providing %s" %
						(name, reason, target))

	def wait_for_socket(self, socket, wait):
		def _wait(socket):
			self._check_running(socket)
			if not os.path.exists(socket):
				sleep(0.1)
				return False
			return True

		# Creating the socket does not wake the main loop, so check at
		# least once a second.
		poll = GLib.timeout_add(1000, lambda: True)

		try:
			Namespace.non_block_wait(_wait, wait, socket,
					exception=Exception("Timed out waiting for %s" % socket))
		finally:
			GLib.source_remove(poll)

	def wait_for_service(self, ns, service, wait):
		def _wait(ns, service):
			self._check_running(service)
			if not ns._bus.name_has_owner(service):
				sleep(0.1)
				return False
			return True

		Namespace.non_block_wait(_wait, wait, ns, service,
				exception=Exception("Timed out waiting for %s" % service))

	# Wait for both process termination and HUP signal
	def __wait(self, timeout):
		try:
			super().wait(timeout)
			if not self.hup:
				return False

			return True
		except:
			return False

	# Override wait() so it can do so non-blocking
	def wait(self, timeout=10):
		if timeout == None:
			super().wait()
			return

		Namespace.non_block_wait(self.__wait, timeout, 1)
		self._cleanup()

	def _cleanup(self):
		if self.killed:
			return

		self.killed = True
		self.processes.discard(self)
		if self.service and Process.service_exit and \
				self.returncode not in self.expected_exits:
			Process.service_exit(self.service, self.returncode)
		self.write_fds = []

		if self.io_watch:
			GLib.source_remove(self.io_watch)
			self.io_watch = None

		self.pipe.close()
		if self.cleanup:
			cleanup = self.cleanup
			self.cleanup = None
			cleanup()

	def _stop(self, sig):
		# A descendant may keep stdout open after the service exits.
		if self.poll() is not None:
			return

		if sig == signal.SIGTERM and self.request_stop and \
							self.request_stop():
			self.expected_exits = (0,)
			return

		self.send_signal(sig)
		if self.returncode is None:
			# haveged reports signals as shell exit statuses.
			self.expected_exits = (0, -sig, 128 + sig)

	# Override kill()
	def kill(self, force=False):
		if self.killed:
			return

		print("Killing process {}".format(self.args))
		self._stop(signal.SIGKILL if force else signal.SIGTERM)

		try:
			self.wait(timeout=15)
		except TimeoutError:
			print("Process %s did not complete in 15 seconds!" % self.args[0])
			self._stop(signal.SIGKILL)
			super().wait(timeout=5)

		self._cleanup()

	def __str__(self):
		return str(self.args) + '\n'

dbus_count = 0
# Partial DBus config. The remainder (<listen>) will be filled in for each
# namespace that is created so each individual dbus-daemon has its own socket
# and address.
dbus_config = '''
<!DOCTYPE busconfig PUBLIC \
"-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" \
"http://www.freedesktop.org/standards/dbus/1.0/\
busconfig.dtd\">
<busconfig>
<type>system</type>
<limit name=\"reply_timeout\">2147483647</limit>
<auth>ANONYMOUS</auth>
<allow_anonymous/>
<policy context=\"default\">
<allow user=\"*\"/>
<allow own=\"*\"/>
<allow send_type=\"method_call\"/>
<allow send_type=\"signal\"/>
<allow send_type=\"method_return\"/>
<allow send_type=\"error\"/>
<allow receive_type=\"method_call\"/>
<allow receive_type=\"signal\"/>
<allow receive_type=\"method_return\"/>
<allow receive_type=\"error\"/>
<allow send_destination=\"*\" eavesdrop=\"true\"/>
<allow eavesdrop=\"true\"/>
</policy>
'''

class Namespace:
	def __init__(self, args, name, radios):
		self.dbus_address = None
		self.name = name
		self.radios = radios
		self.args = args

		Process(['ip', 'netns', 'add', name], check=True)
		for r in radios:
			r.set_namespace(self)

		self.start_dbus()

	def get_bus(self):
		return self._bus

	def start_process(self, args, env=None, **kwargs):
		if not env:
			env = os.environ.copy()

		if hasattr(self, "dbus_address"):
			# In case this process needs DBus...
			env['DBUS_SYSTEM_BUS_ADDRESS'] = self.dbus_address

		return Process(args, namespace=self.name, env=env, **kwargs)

	def start_service(self, args, **kwargs):
		"""Start a fixture expected to stay alive until explicitly stopped."""
		return self.start_process(args, service=True, **kwargs)

	def stop_process(self, p, force=False):
		p.kill(force)

	def _is_running(self, pid):
		try:
			os.kill(pid, 0)
		except OSError:
			return False

		return True

	def is_process_running(self, process):
		for p in Process.processes:
			# Namespace processes are actually started by 'ip' where
			# the actual process name is at index 4 of the arguments.
			idx = 0 if not p.namespace else 4

			if p.namespace == self.name and p.args[idx] == process:
				# The process object exists, but make sure its
				# actually running.
				return self._is_running(p.pid)
		return False

	def start_dbus(self):
		global dbus_count

		path = '/tmp/dbus%d' % dbus_count
		self.dbus_address = 'unix:path=' + path
		cfg = path + '.conf'
		dbus_count += 1

		with open(cfg, 'w+') as f:
			f.write(dbus_config)
			f.write('<listen>%s</listen>\n' % self.dbus_address)
			f.write('</busconfig>\n')

		# The socket exists after bind(), but dbus-daemon only prints
		# its address after listen().
		def ready(proc):
			if proc.hup:
				raise RuntimeError("dbus-daemon exited early")

			return any(line.startswith(self.dbus_address)
					for line in proc.out.splitlines())

		args = ['dbus-daemon', '--print-address',
						'--config-file=%s' % cfg]
		self.dbus_process = self.start_service(args)
		timeout = TimeoutError("Timed out waiting for %s" % path)
		self.non_block_wait(ready, 5, self.dbus_process,
							exception=timeout)

		self._bus = dbus.bus.BusConnection(address_or_type=self.dbus_address)

	def start_iwd(self, config_dir = '/tmp', storage_dir = '/tmp/iwd',
				developer_mode = True):
		args = []
		iwd_radios = ','.join(r.phy for r in self.radios
							if r.use == 'iwd')

		if self.args.valgrind:
			args.extend(['valgrind', '--leak-check=full', '--track-origins=yes',
					'--show-leak-kinds=all',
					'--log-file=/tmp/valgrind.log.%p'])

		args.append('iwd')

		if developer_mode:
			args.append('-E')

		if iwd_radios != '':
			args.extend(['-p', iwd_radios])

		if Process.is_verbose(args[0]):
			args.append('-d')

		env = os.environ.copy()

		env['CONFIGURATION_DIRECTORY'] = config_dir
		env['STATE_DIRECTORY'] = storage_dir

		if Process.is_verbose('iwd-dhcp'):
			env['IWD_DHCP_DEBUG'] = '1'

		if Process.is_verbose('iwd-tls'):
			env['IWD_TLS_DEBUG'] = '1'

		if Process.is_verbose('iwd-acd'):
			env['IWD_ACD_DEBUG'] = '1'

		if Process.is_verbose('iwd-rtnl'):
			env['IWD_RTNL_DEBUG'] = '1'

		if Process.is_verbose('iwd-sae'):
			env['IWD_SAE_DEBUG'] = '1'

		proc = self.start_service(args, env=env)

		proc.wait_for_service(self, 'net.connman.iwd', 20)

		return proc

	@staticmethod
	def non_block_wait(func, timeout, *args, exception=True):
		'''
			Convenience function for waiting in a non blocking
			manor using GLibs context iteration i.e. does not block
			the main loop while waiting.

			'func' will be called at least once and repeatedly until
			either it returns success, throws an exception, or the
			'timeout' expires.

			'timeout' is the ultimate timeout in seconds

			'*args' will be passed to 'func'

			If 'exception' is an Exception type it will be raised.
			If 'exception' is True a generic TimeoutError will be raised.
			Any other value will not result in an exception.
		'''
		# Simple class for signaling the wait timeout
		class Bool:
			def __init__(self, value):
				self.value = value

		def wait_timeout_cb(done):
			done.value = True
			return False

		mainloop = GLib.MainLoop()
		done = Bool(False)

		timeout = GLib.timeout_add_seconds(timeout, wait_timeout_cb, done)
		context = mainloop.get_context()

		while True:
			try:
				ret = func(*args)
				if ret:
					if not done.value:
						GLib.source_remove(timeout)
					return ret
			except Exception as e:
				if not done.value:
					GLib.source_remove(timeout)
				raise e

			if done.value == True:
				if isinstance(exception, Exception):
					raise exception
				elif type(exception) == bool and exception:
					raise TimeoutError("Timeout on non_block_wait")
				else:
					return

			context.iteration(may_block=True)

	def __str__(self):
		ret = 'Namespace: %s\n' % self.name
		ret += 'Processes:\n'
		for p in Process.processes:
			ret += '\t%s' % str(p)

		ret += 'Radios:\n'
		if len(self.radios) > 0:
			for r in self.radios:
				ret += '\t%s\n' % str(r)
		else:
			ret += '\tNo Radios\n'

		ret += 'DBus Address: %s\n' % self.dbus_address
		ret += '===================================================\n\n'

		return ret

class BarChart():
	def __init__(self, height=10, max_width=80):
		self._height = height
		self._max_width = max_width
		self._values = []
		self._max_value = 0
		self._min_value = 0

	def add_value(self, value):
		if len(self._values) == 0:
			self._max_value = int(1.01 * value)
			self._min_value = int(0.99 * value)
		elif value > self._max_value:
			self._max_value = int(1.01 * value)
		elif value < self._min_value:
			self._min_value = int(0.99 * value)

		self._values.append(value)

	def _value_to_stars(self, value):
		# Need to scale value (range of min_value -> max_value) to
		# a range of 0 -> height
		#
		# Scaled = ((value - min_value) / ( max_value - min_value)) * (Height - 0) + 0

		return int(((value - self._min_value) /
			(self._max_value - self._min_value)) * self._height)

	def __str__(self):
		# Need to map value from range 0 - self._height
		ret = ''

		for i, value in enumerate(self._values):
			stars = self._value_to_stars(value)
			ret += '[%3u] ' % i + '%-10s' % ('*' * stars) + '\t\t\t%d\n' % value

		ret += '\n'

		return ret
