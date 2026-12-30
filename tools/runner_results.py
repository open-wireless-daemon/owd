# SPDX-License-Identifier: LGPL-2.1-or-later
from contextlib import contextmanager
from tempfile import NamedTemporaryFile
import json
import multiprocessing
import os
import shutil
import struct
import sys
import time
import unittest


def outcome(name, status, *details):
	return dict(name=name, status=status, details=list(details))


def print_output(events, ready):
	console = sys.__stdout__
	with open(events) as reader:
		while True:
			ready.acquire()
			line = reader.readline()
			if not line:
				return

			message, path = json.loads(line)
			print(message, file=console)
			if path:
				with open(path, errors='replace') as output:
					shutil.copyfileobj(output, console)
				os.unlink(path)
				print(file=console)
			console.flush()


@contextmanager
def module_output(directory, timeout=5):
	# Spool status messages alongside the output. Even a pipe carrying
	# just filenames can fill while the serial console is blocked.
	mp = multiprocessing.get_context('fork')
	ready = mp.Semaphore(0)
	with NamedTemporaryFile(mode='w', dir=directory) as events:
		def report(message, path=None):
			print(json.dumps((message, path)), file=events, flush=True)
			ready.release()

		printer = mp.Process(target=print_output, args=(events.name, ready))
		printer.start()
		try:
			yield report
		finally:
			ready.release()		# One last read at EOF
			printer.join(timeout)
			if printer.is_alive():
				printer.kill()
				printer.join(timeout)
				raise RuntimeError("Output printer stalled")
			if printer.exitcode:
				raise RuntimeError("Failed to print test output")


class ResultWriter:
	"""Spool results in the worker. Only deadlines and completion cross
	the supervisor's pipe, in one atomic write per flushed record.
	"""
	notice = struct.Struct('dd?')

	def __init__(self, records, control, timeout):
		self.records = records
		self.control = control
		self.timeout = timeout

	def emit(self, event, data=None):
		limit = 0
		if event == 'start':
			data, override = data
			limit = override or self.timeout
		elif event in ('finish', 'done'):
			limit = self.timeout

		print(json.dumps((event, data)), file=self.records, flush=True)
		self.control.write(self.notice.pack(time.monotonic(), limit,
							event == 'done'))

	@classmethod
	def receive(cls, pipe):
		data = pipe.read(cls.notice.size)
		return cls.notice.unpack(data) if data else None


class ModuleResult:
	"""Recover every acknowledged outcome, even if a worker dies."""
	def __init__(self, name):
		self.name = name
		self.tests = {}
		self.fixtures = []
		self.duration = 0
		self.complete = False
		self.not_applicable = False

	def read(self, records, count, reason=None, status='error'):
		current = None
		# A killed writer may leave a partial line after the last notice.
		for _ in range(count):
			event, data = json.loads(records.readline())
			if self.complete:
				raise ValueError("Result after completion")
			if event == 'discover':
				self.discover(data)
			elif event == 'start':
				current = data
			elif event == 'finish':
				self.finish(data)
				current = None
			elif event == 'fixture':
				self.fixtures.append(data)
			elif event == 'abort':
				reason = data
			elif event == 'not_applicable':
				self.not_applicable = True
			elif event == 'done':
				self.complete = True
			else:
				raise ValueError("Unknown worker event " + event)

		if reason or not self.complete:
			self.abort(current, reason or "Worker exited without completion",
									status)

	def discover(self, names):
		for name in names:
			if name in self.tests:
				raise ValueError("Duplicate test " + name)
			self.tests[name] = outcome(name, 'not_run')

	def finish(self, test):
		name = test['name']
		if self.tests[name]['status'] != 'not_run':
			raise ValueError("Duplicate result for " + name)
		self.tests[name] = test

	def abort(self, test, reason, status='error'):
		if test:
			self.finish(outcome(test, status, reason))
		else:
			self.fixtures.append(outcome(self.name, status, reason))

	def counts(self):
		passed = failed = skipped = 0
		for entry in self.tests.values():
			if entry['status'] in ('pass', 'expected_failure'):
				passed += 1
			elif entry['status'] == 'skip':
				skipped += 1
			elif entry['status'] != 'not_run':
				failed += 1

		return passed, failed, skipped

	def successful(self):
		passed, _, skipped = self.counts()
		return (self.complete and bool(self.tests) and
			passed + skipped == len(self.tests)
			and all(f['status'] == 'skip' for f in self.fixtures))

	def report(self):
		status = 'pass' if self.successful() else 'fail'
		if not self.tests and not self.fixtures:
			status = 'not_run'

		return dict(name=self.name, duration=self.duration, status=status,
			complete=self.complete, discovered=len(self.tests),
			tests=list(self.tests.values()), fixtures=self.fixtures)


class ReportingResult(unittest.TextTestResult):
	"""Emit one outcome after tearDown and all method cleanups."""
	current = None
	fixture_skip = None

	def startTest(self, test):
		self.current = outcome(self.getDescription(test), 'not_run')
		super().startTest(test)

	def stopTest(self, test):
		super().stopTest(test)
		self.emit('finish', self.current)
		self.current = None

	def record(self, test, status, *details):
		if self.current is None:
			self.fixture_skip = details[0] if status == 'skip' else None
			self.emit('fixture', outcome(self.getDescription(test),
							status, *details))
			return

		# A method can fail in several subtests, its body and cleanup.
		if self.current['status'] not in ('fail', 'error'):
			self.current['status'] = status
		self.current['details'].extend(details)

	def addSuccess(self, test):
		super().addSuccess(test)
		self.record(test, 'pass')

	def addSkip(self, test, reason):
		super().addSkip(test, reason)
		self.record(test, 'skip', reason)

	def addFailure(self, test, err):
		super().addFailure(test, err)
		self.record(test, 'fail', self.failures[-1][1])

	def addError(self, test, err):
		super().addError(test, err)
		self.record(test, 'error', self.errors[-1][1])

	def addSubTest(self, test, subtest, err):
		super().addSubTest(test, subtest, err)
		if err is not None:
			if issubclass(err[0], test.failureException):
				self.record(test, 'fail', self.failures[-1][1])
			else:
				self.record(test, 'error', self.errors[-1][1])

	def addExpectedFailure(self, test, err):
		super().addExpectedFailure(test, err)
		self.record(test, 'expected_failure', self.expectedFailures[-1][1])

	def addUnexpectedSuccess(self, test):
		super().addUnexpectedSuccess(test)
		self.record(test, 'unexpected_success')
