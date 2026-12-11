{ pkgs, owdSrc, series }:
let
  inherit (pkgs) lib;
  pin = (builtins.fromJSON (builtins.readFile ./kernels.json)).${series};
  source = pkgs.fetchurl {
    url = "https://cdn.kernel.org/pub/linux/kernel/"
      + "v${lib.versions.major pin.version}.x/linux-${pin.version}.tar.xz";
    inherit (pin) hash;
  };
  required = [
    "KEYS" "KEY_DH_OPERATIONS" "ASYMMETRIC_KEY_TYPE"
    "ASYMMETRIC_PUBLIC_KEY_SUBTYPE" "X509_CERTIFICATE_PARSER"
    "PKCS7_MESSAGE_PARSER" "PKCS8_PRIVATE_KEY_PARSER"
    "CRYPTO_USER_API_HASH" "CRYPTO_USER_API_SKCIPHER"
    "CRYPTO_USER_API_AEAD" "CRYPTO_RSA" "CRYPTO_AES" "CRYPTO_DES"
    "CRYPTO_CBC" "CRYPTO_ECB" "CRYPTO_CTR" "CRYPTO_CCM" "CRYPTO_GCM"
    "CRYPTO_CMAC" "CRYPTO_HMAC" "CRYPTO_MD4" "CRYPTO_MD5"
    "CRYPTO_SHA1" "CRYPTO_SHA256" "CRYPTO_SHA512" "CRYPTO_SHA3"
    "INET" "IPV6" "NET_NS" "VETH" "BRIDGE"
  ];
  check = options: lib.concatMapStringsSep "\n" (option:
    "grep -qx CONFIG_${option}=y .config") options;
  vmRequired = required ++ [ "FUSE_FS" "VIRTIO_FS" ];
in rec {
  vm = pkgs.buildLinux {
    inherit (pin) version;
    src = source;
    modDirVersion = pin.version;
    stdenv = pkgs.gcc14Stdenv;
    autoModules = false;
    # Nixpkgs' defaults include options absent from historical kernels.
    # Required CI options are checked independently below.
    ignoreConfigErrors = true;
    structuredExtraConfig = lib.genAttrs vmRequired (_: lib.kernel.yes);
  };
  vmConfig = pkgs.runCommand "checked-linux-config-${pin.version}" {} ''
    cp ${vm.configfile} .config
    ${check vmRequired}
    cp .config "$out"
  '';
  uml = pkgs.gcc14Stdenv.mkDerivation {
    pname = "owd-uml";
    inherit (pin) version;
    src = source;
    nativeBuildInputs = with pkgs; [ flex bison bc perl pkg-config ];
    buildInputs = with pkgs; [ elfutils openssl glibc.static ];
    hardeningDisable = [ "all" ];
    dontStrip = true;
    configurePhase = ''
      runHook preConfigure
      make ARCH=um x86_64_defconfig
      sh ${owdSrc}/tools/test_runner_kernel_config
      scripts/config ${lib.concatMapStringsSep " "
        (option: "--enable ${option}") required}
      scripts/config --disable MODULES --disable UML_NET_VECTOR \
        --enable STATIC_LINK --enable UML_NET --enable UML_NET_MCAST \
        --set-str EXTRA_FIRMWARE_DIR ${pkgs.wireless-regdb}/lib/firmware
      make ARCH=um olddefconfig
      ${check (required ++ [
        "STATIC_LINK" "HOSTFS" "UML_TIME_TRAVEL_SUPPORT" "MAC80211_HWSIM"
      ])}
      runHook postConfigure
    '';
    buildPhase = ''
      make ARCH=um -j"$NIX_BUILD_CORES" linux
    '';
    installPhase = ''
      mkdir -p "$out"
      cp linux .config "$out/"
    '';
  };
}
