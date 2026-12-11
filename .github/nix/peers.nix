{ pkgs, owdSrc }:
pkgs.gcc14Stdenv.mkDerivation {
  pname = "owd-test-peers";
  version = "4c3c58ba96d2f7984e236d0bb25a08d3464e4243";
  src = pkgs.fetchgit {
    url = "https://git.w1.fi/hostap.git";
    rev = "4c3c58ba96d2f7984e236d0bb25a08d3464e4243";
    hash = "sha256-cexNggKwDHemyFWOce3zKBSgvhPjRvzlLnYK89HRB/Y=";
  };
  nativeBuildInputs = [ pkgs.pkg-config ];
  buildInputs = with pkgs; [ libnl openssl dbus ];
  configurePhase = ''
    cp ${owdSrc}/doc/hostapd.config hostapd/.config
    cp wpa_supplicant/defconfig wpa_supplicant/.config
    echo CONFIG_TESTING_OPTIONS=y >> wpa_supplicant/.config
    export NIX_CFLAGS_COMPILE="$NIX_CFLAGS_COMPILE \
      $(pkg-config --cflags libnl-3.0)"
  '';
  buildPhase = ''
    for project in hostapd wpa_supplicant; do
      make -C "$project" -j"$NIX_BUILD_CORES"
    done
  '';
  installPhase = ''
    mkdir -p "$out/bin"
    cp hostapd/hostapd hostapd/hostapd_cli \
      wpa_supplicant/wpa_supplicant wpa_supplicant/wpa_cli "$out/bin/"
  '';
}
