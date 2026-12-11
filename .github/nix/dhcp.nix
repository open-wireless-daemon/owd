{ pkgs }:
# The upstream integration fixtures require ISC dhcpd and dhclient.
# ISC DHCP is no longer in Nixpkgs; keep it confined to the test guest.
pkgs.gcc13Stdenv.mkDerivation rec {
  pname = "owd-test-dhcp";
  version = "4.4.3-P1";
  src = pkgs.fetchurl {
    url = "https://ftp.isc.org/isc/dhcp/${version}/dhcp-${version}.tar.gz";
    hash = "sha256-CsQWu1WZfKhjIXT9EHN/1hzbjbonUhYKM1d1vCHcc8c=";
  };
  nativeBuildInputs = [ pkgs.perl pkgs.file ];
  configureFlags = [
    "--enable-dhcpv6" "--enable-execute" "--enable-failover"
    "--sysconfdir=/etc" "--localstatedir=/var"
    "--with-randomdev=/dev/urandom"
  ];
  preConfigure = ''
    substituteInPlace configure --replace-fail /usr/bin/file ${pkgs.file}/bin/file
  '';
  enableParallelBuilding = true;
  # Tests provide their own dhclient script and configuration files.
  installPhase = ''
    runHook preInstall
    mkdir -p "$out/sbin"
    cp server/dhcpd client/dhclient "$out/sbin/"
    runHook postInstall
  '';
}
