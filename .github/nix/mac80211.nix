{ pkgs, kernel }:
# Keep the cached kernel and rebuild just the module used by mac80211_hwsim.
pkgs.stdenv.mkDerivation {
  name = "mac80211-${kernel.version}-revert-32d0b58079ed";
  src = kernel.src;
  nativeBuildInputs = kernel.moduleBuildDependencies;
  hardeningDisable = [ "all" ];
  unpackPhase = ''
    tar xf "$src" --strip-components=1 linux-${kernel.version}/net/mac80211
    chmod -R u+w net
  '';
  patches = [ ./revert-32d0b58079ed.patch ];
  buildPhase = ''
    make -j "$NIX_BUILD_CORES" -C ${kernel.dev}/lib/modules/${kernel.modDirVersion}/build \
      M="$PWD/net/mac80211" modules
  '';
  installPhase = ''
    # depmod gives updates/ priority over the in-tree module.
    install -Dm644 net/mac80211/mac80211.ko \
      "$out/lib/modules/${kernel.modDirVersion}/updates/mac80211.ko"
  '';
}
