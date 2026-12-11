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
  kernels = import ./kernels.nix {
    inherit pkgs series;
    owdSrc = packages.owd.src;
  };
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
  # Enable the full crypto API in the disposable inner guest too.
  uml = pkgs.writeShellScript "owd-ci-uml" ''
    exec ${kernels.uml}/linux sysctl.crypto.af_alg_restrict=0 "$@"
  '';
  phonesim = pkgs.writeShellScriptBin "phonesim" ''
    export QT_QPA_PLATFORM=offscreen
    exec ${pkgs.ofono-phonesim}/bin/phonesim "$@"
  '';
  # A short store PATH survives the UML guest mounting a new /run.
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
    ${lib.optionalString sanitizers ''
      export ASAN_SYMBOLIZER_PATH=${pkgs.llvmPackages_18.llvm}/bin/llvm-symbolizer
      export UBSAN_OPTIONS=external_symbolizer_path=$ASAN_SYMBOLIZER_PATH
    ''}
    mkdir -p /ci
    cp ${if integration then "${kernels.uml}/.config" else kernels.vmConfig} \
      /ci/kernel.config
    exec ${python}/bin/python3 ${./run-tests.py} ${suite} \
      ${packages.ell.tests} ${packages.owd.tests} \
      ${if integration then uml else "unused"}
  '';
  test = pkgs.testers.runNixOSTest {
    name = "owd-ell-${suite}-${series}-${cc}-${libc}"
      + lib.optionalString sanitizers "-sanitizers";
    globalTimeout = 3 * 60 * 60;
    nodes.machine = { ... }: {
      # Integration runs in UML; keep its outer VM kernel cached by Nixpkgs.
      boot.kernelPackages = if integration then pkgs.linuxPackages
        else pkgs.linuxPackagesFor kernels.vm;
      boot.kernelParams = [ "sysctl.crypto.af_alg_restrict=0" ];
      # Load the drivers used by these VMs, not generic PC/GPU drivers.
      boot.initrd.availableKernelModules = lib.mkForce vmModules;
      boot.initrd.kernelModules = lib.mkForce vmModules;
      virtualisation = {
        memorySize = 4096;
        cores = 2;
        diskSize = 8192;
        writableStore = false;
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
assert !integration || system == "x86_64-linux";
{
  inherit (packages) ell owd;
  inherit kernels test;
  driver = test.driver;
}
