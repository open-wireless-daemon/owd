{ pkgs, series }:
let
  inherit (pkgs) lib;
  pin = (builtins.fromJSON (builtins.readFile ./kernels.json)).${series};
  kernelPkgs = if !(pin ? nixpkgs) then pkgs else import
    (builtins.fetchTarball (builtins.fromJSON
      (builtins.readFile (./. + "/${pin.nixpkgs}")))) {
      inherit (pkgs.stdenv.hostPlatform) system;
      config = {};
      overlays = [];
    };
  kernel = kernelPkgs.linuxKernel.kernels.${pin.package};
  required = [
    "KEYS" "KEY_DH_OPERATIONS" "ASYMMETRIC_KEY_TYPE"
    "ASYMMETRIC_PUBLIC_KEY_SUBTYPE" "X509_CERTIFICATE_PARSER"
    "PKCS7_MESSAGE_PARSER" "PKCS8_PRIVATE_KEY_PARSER"
    "CRYPTO_USER_API_HASH" "CRYPTO_USER_API_SKCIPHER"
    "CRYPTO_USER_API_AEAD" "CRYPTO_RSA" "CRYPTO_AES" "CRYPTO_DES"
    "CRYPTO_CBC" "CRYPTO_ECB" "CRYPTO_CTR" "CRYPTO_CCM" "CRYPTO_GCM"
    "CRYPTO_CMAC" "CRYPTO_HMAC" "CRYPTO_MD4" "CRYPTO_MD5"
    "CRYPTO_SHA1" "CRYPTO_SHA256" "CRYPTO_SHA512" "CRYPTO_SHA3"
    "INET" "IPV6" "NET_NS" "VETH" "BRIDGE" "FUSE_FS" "VIRTIO_FS"
    "CFG80211" "MAC80211" "MAC80211_HWSIM" "NLMON" "VLAN_8021Q"
    "RFKILL" "SECURITYFS"
  ];
in
assert kernel.version == pin.version;
{
  inherit kernel;
  config = pkgs.runCommand "checked-linux-config-${pin.version}" {} ''
    cp ${kernel.configfile} .config
    ${lib.concatMapStringsSep "\n" (option: ''
      if ! grep -Eq '^CONFIG_${option}=[ym]$' .config; then
        echo 'Missing kernel feature: CONFIG_${option}' >&2
        exit 1
      fi
    '') required}
    cp .config "$out"
  '';
}
