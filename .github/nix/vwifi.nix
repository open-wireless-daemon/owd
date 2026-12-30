{ pkgs, kernel }:
# The FullMAC radio simulator, built against the cached kernel.
let
  pin = builtins.fromJSON (builtins.readFile ./vwifi.json);
in
pkgs.stdenv.mkDerivation {
  name = "vwifi-${builtins.substring 0 12 pin.rev}-${kernel.version}";
  src = pkgs.fetchFromGitHub { inherit (pin) owner repo rev hash; };
  nativeBuildInputs = kernel.moduleBuildDependencies;
  hardeningDisable = [ "all" ];
  makeFlags = kernel.commonMakeFlags ++ [
    "-C" "${kernel.dev}/lib/modules/${kernel.modDirVersion}/build"
    "M=$(PWD)"
  ];
  buildFlags = [ "modules" ];
  # With the kernel's own flags, kbuild writes the certificate which
  # NixOS expects next to every module from outside the kernel tree.
  installTargets = [ "modules_install" ];
  installFlags = [ "INSTALL_MOD_PATH=${placeholder "out"}" "DEPMOD=true" ];
}
