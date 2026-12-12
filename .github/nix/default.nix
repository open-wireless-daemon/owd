{ owdSrc, ellSrc, system ? builtins.currentSystem, cc ? "gcc",
  libc ? "glibc", sanitizers ? false, series ? "7.3", suite ? "unit" }:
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
  vmModules = [
    "virtio_pci" "virtio_blk" "virtio_net" "virtio_console"
    "9p" "9pnet_virtio" "virtiofs"
  ];
  python = if !integration then pkgs.python312 else
    pkgs.python312.withPackages (p: with p; [
    dbus-python pygobject3 prettytable termcolor pyroute2 scapy pycryptodome
  ]);
  peers = import ./peers.nix { inherit pkgs; owdSrc = packages.owd.src; };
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
    ];
    pathsToLink = [ "/bin" "/sbin" ];
  };
  execute = pkgs.writeShellScript "owd-ci-test" ''
    set -euo pipefail
    export PATH=${runtime}/bin:${runtime}/sbin
    export DBUS_BROKER=${pkgs.dbus-broker}/bin/dbus-broker
    export CI_PYTHON=${python}/bin/python3
    export CI_INTEGRATION_RUNNER=${./integration.py}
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
    ${lib.optionalString integration ''
      ip link add eth0 type veth peer name eth1
    ''}
    exec ${python}/bin/python3 ${./run-tests.py} ${suite} \
      ${packages.ell.tests} ${packages.owd.tests}
  '';
  test = pkgs.testers.runNixOSTest {
    name = "owd-ell-${suite}-${series}-${cc}-${libc}"
      + lib.optionalString sanitizers "-sanitizers";
    globalTimeout = 3 * 60 * 60;
    nodes.machine = { ... }: {
      boot.kernelPackages = pkgs.linuxPackagesFor kernels.kernel;
      # Older kernel packages lack the metadata used by current NixOS.
      system.boot.loader.kernelFile = if pkgs.stdenv.hostPlatform.isx86
        then "bzImage" else "Image";
      boot.kernelModules = [
        "af_alg" "algif_hash" "algif_skcipher" "algif_aead"
        "pkcs8_key_parser"
      ] ++ lib.optionals integration [ "mac80211_hwsim" "veth" ];
      boot.extraModprobeConfig = "options mac80211_hwsim radios=0";
      hardware.firmware = lib.optional integration pkgs.wireless-regdb;
      # QEMU supplies the VM's device tree, including with historical kernels.
      hardware.deviceTree.enable = false;
      networking.useDHCP = false;
      networking.firewall.enable = false;
      # Load the drivers used by these VMs, not generic PC/GPU drivers.
      boot.initrd.availableKernelModules = lib.mkForce vmModules;
      boot.initrd.kernelModules = lib.mkForce vmModules;
      virtualisation = {
        memorySize = 4096;
        cores = 2;
        diskSize = 8192;
        writableStore = false;
        # The driver uses a serial channel. Tests own all network devices.
        qemu.networkingOptions = lib.mkForce [];
        vlans = lib.mkForce [];
      };
      services.udev.enable = true;
      systemd.tmpfiles.rules = [
        "d /usr/share/dbus-1 0755 0 0 -"
        "d /var/lib/iwd 0755 0 0 -"
        "d /var/lib/dhcp 0755 0 0 -"
        "d /var/run/hostapd 0755 0 0 -"
      ] ++ lib.optional integration
        "L /usr/share/phonesim - - - - ${pkgs.ofono-phonesim}/share/phonesim";
      environment.systemPackages = [ runtime ];
      system.stateVersion = "26.05";
    };
    testScript = ''
      machine.start()
      machine.wait_for_unit("multi-user.target")
      status = 1
      try:
          status, output = machine.execute("${execute}", timeout=7500)
          print(output)
      finally:
          machine.execute("mkdir -p /ci/logs")
          machine.execute("journalctl -b > /ci/logs/journal.log")
          machine.copy_from_machine("/ci/logs", "test-logs")
      assert status == 0, "Upstream tests failed; see test-logs"
    '';
  };
in
assert builtins.elem cc [ "gcc" "clang" ];
assert builtins.elem libc [ "glibc" "musl" ];
assert builtins.elem suite [ "unit" "integration" ];
assert !sanitizers || (cc == "clang" && libc == "glibc");
{
  inherit (packages) ell owd;
  inherit kernels test;
  # Query the actual VM kernel after NixOS applies its module options.
  kernelInputs = let
    kernel = test.nodes.machine.boot.kernelPackages.kernel;
  in assert kernel.outPath == kernels.kernel.outPath;
    lib.unique (map toString [
      kernel (kernel.modules or kernel.out) kernel.configfile
    ]);
  driver = test.driver;
}
