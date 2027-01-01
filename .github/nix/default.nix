{ owdSrc, ellSrc, system ? builtins.currentSystem, cc ? "gcc",
  libc ? "glibc", sanitizers ? false, series ? "7.3", suite ? "unit",
  medium ? "softmac" }:
let
  nixpkgs = builtins.fetchTarball
    (builtins.fromJSON (builtins.readFile ./nixpkgs.json));
  pkgs = import nixpkgs { inherit system; config = {}; overlays = []; };
  inherit (pkgs) lib;
  packages = import ./packages.nix {
    inherit pkgs owdSrc ellSrc cc libc sanitizers;
  };
  kernels = import ./kernels.nix { inherit pkgs series; };
  integration = suite == "integration";
  fullmac = medium == "fullmac";
  # The 6.6.97 backport of 32d0b58079ed broke channel switching.
  # Recheck this workaround when moving off the affected kernel pin.
  fixChannelSwitch = integration && !fullmac
    && kernels.kernel.version == "6.6.164";
  radios = if fullmac then "vwifi" else "mac80211_hwsim";
  suiteTimeout = 2 * 60 * 60;
  python = if !integration then pkgs.python312 else
    pkgs.python312.withPackages (p: with p; [
      dbus-python pygobject3 prettytable termcolor pyroute2 scapy pycryptodome
      packaging
    ]);
  peers = import ./peers.nix {
    inherit pkgs;
    hostapdConfig = builtins.path { path = "${owdSrc}/doc/hostapd.config"; };
  };
  vwifi = import ./vwifi.nix { inherit pkgs; inherit (kernels) kernel; };
  # Use the peer's hostap checkout for the station-side SAE implementation.
  firmware = pkgs.stdenv.mkDerivation {
    name = "vwifi-sae";
    inherit (vwifi) src;
    buildInputs = [ pkgs.openssl ];
    makeFlags = [ "-C" "sae" "HOSTAP=${peers.src}" ];
    installPhase = ''
      install -Dm755 sae/vwifi-sae "$out/bin/vwifi-sae"
    '';
  };
  dhcp = import ./dhcp.nix { inherit pkgs; };
  phonesim = pkgs.writeShellScriptBin "phonesim" ''
    export QT_QPA_PLATFORM=offscreen
    exec ${pkgs.ofono-phonesim}/bin/phonesim "$@"
  '';
  # Use only the declared test tools inside the guest.
  runtime = pkgs.buildEnv {
    name = "owd-ci-runtime";
    paths = with pkgs; [
      bash coreutils findutils gnugrep gnused gawk diffutils gnumake
      openssl sysctl dbus dbus-broker iproute2 kmod util-linux python
      packages.ell packages.owd
    ] ++ lib.optionals integration [
      peers ofono phonesim haveged iw dhcp radvd iputils nettools
      (lib.getBin zstd)
    ] ++ lib.optional fullmac firmware;
    pathsToLink = [ "/bin" "/sbin" ];
  };
  scope = lib.optionalString integration
    "${pkgs.systemd}/bin/systemd-run --scope --quiet -p Delegate=yes";
  execute = pkgs.writeShellScript "owd-ci-test" ''
    set -euo pipefail
    export PATH=${runtime}/bin:${runtime}/sbin
    export DBUS_BROKER=${pkgs.dbus-broker}/bin/dbus-broker
    export CI_PYTHON=${python}/bin/python3
    export CI_INTEGRATION_RUNNER=${./integration.py}
    export CI_SUITE_TIMEOUT=${toString suiteTimeout}
    export CI_MEDIUM=${medium}
    ${lib.optionalString sanitizers ''
      export ASAN_SYMBOLIZER_PATH=${pkgs.llvmPackages_18.llvm}/bin/llvm-symbolizer
      export UBSAN_OPTIONS=external_symbolizer_path=$ASAN_SYMBOLIZER_PATH
    ''}
    mkdir -p /ci
    cp ${kernels.config} /ci/kernel.config
    # AF_ALG may be modular, so set this after systemd loads the modules.
    if [[ -e /proc/sys/crypto/af_alg_restrict ]]; then
      sysctl -w crypto.af_alg_restrict=0
    fi
    exec ${scope} ${python}/bin/python3 ${./run-tests.py} ${suite} \
      ${packages.ell.tests} ${packages.owd.tests}
  '';
  test = pkgs.testers.runNixOSTest {
    name = "owd-ell-${suite}"
      + lib.optionalString integration "-${medium}"
      + "-${series}-${cc}-${libc}"
      + lib.optionalString sanitizers "-sanitizers";
    # Leave time for boot and copying logs even if the tests time out.
    globalTimeout = suiteTimeout + 30 * 60;
    nodes.machine = { ... }: {
      boot.kernelPackages = pkgs.linuxPackagesFor kernels.kernel;
      boot.extraModulePackages = lib.optional fixChannelSwitch
        (import ./mac80211.nix { inherit pkgs; inherit (kernels) kernel; })
        ++ lib.optional fullmac vwifi;
      boot.kernelParams = lib.optional integration "rcupdate.rcu_expedited=1";
      boot.kernelModules = [
        "af_alg" "algif_hash" "algif_skcipher" "algif_aead"
        "pkcs8_key_parser"
      ] ++ lib.optionals integration [ radios "veth" ];
      # Tests create the radios they need.
      boot.extraModprobeConfig = ''
        options mac80211_hwsim radios=0
        options vwifi station=0
      '';
      hardware.firmware = lib.optional integration pkgs.wireless-regdb;
      networking.useDHCP = false;
      networking.firewall.enable = false;
      virtualisation = {
        memorySize = 4096;
        cores = 2;
        diskSize = 8192;
        writableStore = false;
        # The driver uses a serial channel. Tests own all network devices.
        # An empty list lets QEMU create its default NIC.
        qemu.networkingOptions = lib.mkForce [ "-nic none" ];
        vlans = lib.mkForce [];
      };
      services.udev.enable = true;
      systemd.tmpfiles.rules = [
        "d /usr/share/dbus-1 0755 0 0 -"
        "d /var/lib/iwd 0755 0 0 -"
        "d /var/lib/dhcp 0755 0 0 -"
        "d /var/run/hostapd 0755 0 0 -"
      ] ++ lib.optionals integration [
        "L /usr/share/phonesim - - - - ${pkgs.ofono-phonesim}/share/phonesim"
        # autotests/testP2P/dhclient-script calls /sbin/ip directly.
        "L /sbin/ip - - - - ${pkgs.iproute2}/bin/ip"
      ];
      environment.systemPackages = [ runtime ];
      system.stateVersion = "26.05";
    };
    testScript = ''
      machine.start()
      machine.wait_for_unit("multi-user.target")
      status = 1
      try:
          status, output = machine.execute("${execute}", timeout=${toString (suiteTimeout + 300)})
          print(output)
      finally:
          machine.execute("mkdir -p /ci/logs")
          machine.execute("journalctl -b > /ci/logs/journal.log")
          machine.copy_from_machine("/ci/logs", "test-logs")
      assert status == 0, "Tests failed; see test-logs"
    '';
  };
in
assert builtins.elem cc [ "gcc" "clang" ];
assert builtins.elem libc [ "glibc" "musl" ];
assert builtins.elem suite [ "unit" "integration" ];
assert builtins.elem medium [ "softmac" "fullmac" ];
assert !fullmac || integration;
assert !sanitizers || (cc == "clang" && libc == "glibc");
{
  inherit (packages) ell owd;
  inherit kernels test;
  # Require cached kernels and toolchains before building the test packages.
  cachedInputs = let
    kernel = test.nodes.machine.boot.kernelPackages.kernel;
    toolchains = [ packages.ell.stdenv ]
      ++ lib.optionals integration [ peers.stdenv dhcp.stdenv ];
  in assert kernel.outPath == kernels.kernel.outPath;
    lib.unique (map toString ([
      kernel (kernel.modules or kernel.out) kernel.configfile
    ] ++ lib.optional (fixChannelSwitch || fullmac) kernel.dev
      ++ lib.concatMap (stdenv: [ stdenv.cc stdenv ]) toolchains));
  driver = test.driver;
}
