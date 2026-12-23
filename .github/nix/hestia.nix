let
  system = builtins.currentSystem;
  hashes = {
    aarch64-linux = "ee02ea56e589bce2bd41928b7c2072479a7e43cd7b5cd2062952b70f22a6cb90";
    x86_64-linux = "43f4f3b2096c69a2533bf0abe6fe12914f744bba747c1b56fc0f2754bb803f66";
  };
in builtins.fetchurl {
  url = "https://github.com/Mic92/hestia/releases/download/v3.1.0/hestia-${system}";
  sha256 = hashes.${system};
}
