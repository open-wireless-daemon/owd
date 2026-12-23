# Guidance for coding agents

This file is for AI coding agents working in this repository.

OWD is an independently maintained fork of IWD, the Linux wireless daemon. It
deliberately preserves IWD's interfaces and configuration, so binaries
(`iwd`, `iwctl`, `iwmon`), the D-Bus name (`net.connman.iwd`), paths
(`/etc/iwd`, `/var/lib/iwd`) and code identifiers keep the `iwd` name. Do not
rename them.

## Build

The Embedded Linux Library (ELL) source must be checked out next to this
repository, as `../ell` (https://github.com/open-wireless-daemon/ell). The
build symlinks its sources into `ell/`, which is generated and gitignored: make
ELL changes in the ELL repository. `--enable-external-ell` uses an installed
ELL instead.

	./bootstrap-configure	# autoreconf + configure for development
	make

`bootstrap-configure` enables maintainer mode, debug info, `ead`, `hwsim`, the
tools and oFono. It passes extra arguments on to `configure`, e.g.
`--enable-asan --enable-ubsan` or `--disable-optimization`. It needs autoconf,
automake, libtool, pkg-config, the readline and D-Bus development files,
rst2man and openssl.

## Test

	make check				# all unit tests
	make check TESTS=unit/test-ie		# one unit test program
	unit/test-ie				# run it directly (TAP output)
	unit/test-sae --all			# include expensive tests

Check the `SKIP` count, not just the result: crypto tests skip themselves when
the environment lacks support, so `make check` can pass without running, for
example, any SAE test.

Integration tests in `autotests/test*` run the daemon against hostapd on
simulated `mac80211_hwsim` radios in a UML or QEMU guest. They need root, a
suitable kernel image and the packages listed in `doc/test-runner.txt`:

	cd tools
	sudo ./test-runner -k <kernel>				# everything
	sudo ./test-runner -k <kernel> -A testWPA2		# one directory
	sudo ./test-runner -k <kernel> -A testWPA2 \
		-S connection_test.test_ccmp			# one method

`-v iwd,hostapd` shows the output of those processes and `-l <dir>` saves logs.
`doc/test-runner.txt` also describes the `hw.conf` format for new tests.

CI runs both suites in a NixOS VM across several kernels and toolchains. To
reproduce it locally with Nix and KVM, see `doc/ci.txt`.

## Lint

CI runs gitlint and checkpatch on every new commit, and checkpatch on the full
diff. To run the same checks on committed work:

	nix-shell .github/nix/lint.nix --run 'bash .github/scripts/lint.sh'

This compares `HEAD` with its merge base on `origin/master`. Set `BASE_SHA` to
use a different base.

## Commits

- Do not add `Signed-off-by` lines. CI rejects them.
- Subject up to 50 characters, body wrapped at 72. Use a component prefix
  matching the history, e.g. `station: ...`, `netdev: ...`, `unit: ...`,
  `doc: ...`; `auto-t:` is for `autotests/`.
- Split commits by top-level directory: a change touching `src/`, `unit/` and
  `doc/` becomes three commits, ordered so that each one builds if possible.
- Recent history credits AI assistance with an `Assisted-by: <model>` trailer.

## Architecture

Everything is single-threaded and callback-driven on ELL's main loop. Kernel
communication is nl80211 over generic netlink plus rtnl; the user-facing API is
D-Bus, documented per interface in `doc/*-api.txt`.

**Modules.** Subsystems register with `IWD_MODULE(name, init, exit)` and order
themselves with `IWD_MODULE_DEPENDS` (`src/module.h`). Descriptors are collected
through a linker section and initialized in topological order, so there is no
central list of init calls. `src/main.c` starts them only once the D-Bus name is
acquired and nl80211 is available. EAP methods use the same technique through
`EAP_METHOD_BUILTIN` (`src/eap-private.h`).

**Layers**, from the kernel up:

- `wiphy.c`: a physical radio, its capabilities, and the radio work queue.
  Operations that need the radio exclusively (connect, scan, off-channel, FT,
  frame exchange) are queued by priority with `wiphy_radio_work_insert()` and
  must finish with `wiphy_radio_work_done()`.
- `netdev.c`: a network interface. Drives the connect, reassociate and
  disconnect sequences and translates nl80211 events.
- `station.c`: client-mode policy: autoconnect, BSS selection, roaming and the
  connection state machine (`enum station_state` in `station.h`). `ap.c`,
  `adhoc.c` and `p2p.c` are the counterparts for other modes.
- `network.c` and `knownnetworks.c`: visible networks and their credentials, and
  saved profiles. `scan.c` supplies the BSS list.

Per-interface subsystems follow interfaces appearing and disappearing through
`netdev_watch_add()` rather than being called by `netdev.c`.

**Connecting.** The caller, usually `station.c`, fills in a
`struct handshake_state` (`handshake.h`) with the keys, IEs and AKM, and passes
it to `netdev_connect()`. SAE and FILS implement `struct auth_proto`
(`auth-proto.h`), whose return-code conventions matter and are documented there.
`eapol.c` runs the 4-way and group handshakes, on top of `eap.c` for 802.1X.
`netconfig.c` then handles optional built-in IP configuration, and `resolve.c`
passes DNS settings to the system resolver.

**Shared sources.** `client/` (`iwctl`) is a D-Bus client and `monitor/`
(`iwmon`) decodes nl80211 traces. `wired/` (`ead`) does wired 802.1X and reuses
the EAP code from `src/`. These programs and each unit test compile an explicit
list of `src/` files in `Makefile.am`. If a source file gains a dependency on
another, update every target that lists it.

## Coding style

Linux kernel style with tabs and 80 columns, plus the project rules in
`doc/coding-style.txt`. Those most easily missed:

- Blank line before and after `if`/`for`/`while`/`do` blocks, except where an
  assignment is immediately followed by its check.
- Space after a cast: `(int *) b`.
- No `default` in a `switch` over an enum, so the compiler reports missing
  cases.
- No include guards in internal headers.
- Do not forward-declare static functions unless there is a circular dependency.
- Allocate with ELL's `l_new`/`l_malloc`. They abort when out of memory, so do
  not check for NULL.
- Do not initialize variables unnecessarily. Test pointers with `!ptr`.
- Keep `l_info` rare, and use `iwd_notice()` rather than `l_notice`.
