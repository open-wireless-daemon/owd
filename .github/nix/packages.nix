{ pkgs, owdSrc, ellSrc, cc, libc, sanitizers }:
let
  inherit (pkgs) lib;
  target = if libc == "musl" then pkgs.pkgsMusl else pkgs;
  stdenv = if cc == "clang" then target.llvmPackages_18.stdenv
    else if libc == "musl" then target.stdenv else target.gcc15Stdenv;
  clean = path: lib.cleanSourceWith {
    src = builtins.toPath path;
    filter = path: type:
      !builtins.elem (baseNameOf path) [ ".git" ".github" "KNOWN_ISSUES" ]
      && lib.cleanSourceFilter path type;
  };
  ellSource = clean ellSrc;
  instrumented = binary: lib.optionalString sanitizers ''
    symbols=$(nm -D ${binary})
    [[ "$symbols" == *__asan_init* && "$symbols" == *__ubsan_handle_* ]]
  '';
  common = {
    outputs = [ "out" "tests" ];
    nativeBuildInputs = with pkgs; [
      autoreconfHook pkg-config openssl xxd python312Packages.docutils
    ];
    enableParallelBuilding = true;
    # Silent rules discard OpenSSL diagnostics when fixture generation fails.
    makeFlags = [ "V=1" ];
    dontStrip = sanitizers;
    configureFlags = [ "--enable-maintainer-mode" "--enable-debug" ];
    preConfigure = lib.optionalString sanitizers ''
      runtime=$($CC --print-runtime-dir)
      export CFLAGS="-g -O2 -fno-omit-frame-pointer"
      CFLAGS+=" -fsanitize=address,undefined -fno-sanitize-recover=all"
      export LDFLAGS="-fsanitize=address,undefined"
      LDFLAGS+=" -fno-sanitize-recover=all -shared-libasan"
      LDFLAGS+=" -Wl,-rpath,$runtime"
      export LIBS="$runtime/libclang_rt.asan-$(uname -m).so"
      test -r "$LIBS"
    '';
    postInstall = ''
      # Keep the Makefile, fixtures, and check-local certificate tests.
      mkdir -p "$tests"
      cp -a . "$tests/"
      make --no-print-directory \
        --eval='ci-list:;@echo $(TESTS)' ci-list > "$tests/ci-tests"
    '';
    # Privileged tests execute in the VM, never in the build sandbox.
    doCheck = false;
  };
  ell = stdenv.mkDerivation (common // {
    pname = "ell-ci";
    version = "source";
    src = ellSource;
    postBuild = instrumented "ell/.libs/libell.so";
    postInstall = common.postInstall + ''
      $CC $CFLAGS $LDFLAGS ${./capabilities.c} \
        -o "$tests/ci-capabilities" \
        -I. -L"$out/lib" -Wl,-rpath,"$out/lib" -lell $LIBS
    '';
  });
  owd = stdenv.mkDerivation (common // {
    pname = "owd-ci";
    version = "source";
    src = clean owdSrc;
    postBuild = instrumented "src/iwd";
    buildInputs = [ ell target.readline ];
    configureFlags = common.configureFlags ++ [
      "--enable-external-ell" "--enable-wired" "--enable-hwsim"
      "--enable-tools" "--enable-ofono" "--disable-systemd-service"
      "--localstatedir=/var"
    ];
    preConfigure = common.preConfigure + ''
      configureFlagsArray+=("--with-dbus-datadir=$out/share")
    '';
    postPatch = ''
      mkdir -p ell
      cp ${ellSource}/ell/{useful.h,asn1-private.h} ell/
    '';
    installPhase = ''
      runHook preInstall
      make install DESTDIR="$TMPDIR/install"
      mkdir -p "$out"
      cp -a "$TMPDIR/install/$out/." "$out/"
      runHook postInstall
    '';
  });
in {
  inherit ell owd;
}
