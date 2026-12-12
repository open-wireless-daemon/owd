{ pkgs }:
# The integration fixtures require ISC dhcpd and dhclient.
# ISC DHCP is no longer in Nixpkgs; keep it confined to the test guest.
pkgs.gcc13Stdenv.mkDerivation rec {
  pname = "owd-test-dhcp";
  version = "4.4.3-P1";
  src = pkgs.fetchurl {
    url = "https://ftp.isc.org/isc/dhcp/${version}/dhcp-${version}.tar.gz";
    hash = "sha256-CsQWu1WZfKhjIXT9EHN/1hzbjbonUhYKM1d1vCHcc8c=";
  };
  nativeBuildInputs = [ pkgs.perl pkgs.file ];
  # Keep const-qualification diagnostics from newer libc headers as warnings.
  env.NIX_CFLAGS_COMPILE = "-Wno-error=discarded-qualifiers";
  configureFlags = [
    "--enable-dhcpv6" "--enable-execute" "--enable-failover"
    "--sysconfdir=/etc" "--localstatedir=/var"
    "--with-randomdev=/dev/urandom"
  ];
  enableParallelBuilding = true;
  # Tests provide their own dhclient script and configuration files.
  installPhase = ''
    runHook preInstall
    mkdir -p "$out/sbin"
    cp server/dhcpd client/dhclient "$out/sbin/"
    runHook postInstall
  '';
}
