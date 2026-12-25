{
  lib,
  stdenv,
  stdenvNoCC,
  callPackage,
  src,
  uiSrc ? src,
  foundation-ui,
  submodules ? { },
  rev ? "nixos-wayland",
  version ? "0-unstable",
  autoPatchelfHook,
  autoAddDriverRunpath,
  makeWrapper,
  udevCheckHook,
  cmake,
  ninja,
  avahi,
  libevdev,
  libpulseaudio,
  libxtst,
  libxrandr,
  libxi,
  libxfixes,
  libxdmcp,
  libx11,
  libxcb,
  openssl,
  libopus,
  boost,
  pkg-config,
  libdrm,
  wayland,
  wayland-scanner,
  libffi,
  libcap,
  libgbm,
  curl,
  zlib,
  pcre2,
  python3,
  libuuid,
  libselinux,
  libsepol,
  libthai,
  libdatrie,
  libxkbcommon,
  libepoxy,
  libva,
  libvdpau,
  libglvnd,
  numactl,
  amf-headers,
  svt-av1,
  shaderc,
  vulkan-loader,
  qt6 ? null,
  libnotify ? null,
  pipewire,
  miniupnpc,
  nlohmann_json,
  systemdLibs,
  libsecret,
  libwebp,
  coreutils,
  wlr-randr,
  xdg-utils,
  cudaSupport ? true,
  cudaPackages ? { },
  # Turing -> Hopper; override via `.override { cudaArchitectures = [ "89" ]; }` (or `["120"]` for RTX 50) if desired.
  cudaArchitectures ? [
    "75"
    "80"
    "86"
    "89"
    "90"
  ],
  enableTray ? false,
  enableLinuxUiUnavailablePatch ? true,
}:
let
  stdenv' = if cudaSupport then cudaPackages.backendStdenv else stdenv;

  ui = callPackage ./ui.nix {
    src = uiSrc;
    inherit
      version
      foundation-ui
      enableLinuxUiUnavailablePatch
      ;
  };

  # Heavy C++/CUDA derivation — deliberately has ZERO dependency on `ui`, so WebUI
  # edits or patch tweaks rebuild only Vite (~5s) + the thin wrapper below (~1s).
  unwrapped = stdenv'.mkDerivation (finalAttrs: {
    pname = "foundation-sunshine-unwrapped";
    inherit version src;

    __structuredAttrs = true;
    strictDeps = true;
    dontWrapQtApps = true;

    # Stage Linux-required submodules supplied via flake inputs so `github:` consumers
    # never need `?submodules=1` in their flake URL.
    postUnpack = lib.optionalString (submodules != { }) ''
      stageSubmodule() {
        local srcPath="$1"
        local dstPath="$sourceRoot/$2"
        rm -rf "$dstPath"
        mkdir -p "$(dirname "$dstPath")"
        cp -r --no-preserve=mode,ownership "$srcPath" "$dstPath"
      }

      stageSubmodule ${submodules.build-deps} third-party/build-deps
      stageSubmodule ${submodules.inputtino} third-party/inputtino
      stageSubmodule ${submodules.moonlight-audio-haptics} third-party/moonlight-audio-haptics
      stageSubmodule ${submodules.moonlight-common-c} third-party/moonlight-common-c
      stageSubmodule ${submodules.enet} third-party/moonlight-common-c/enet
      stageSubmodule ${submodules.nanors} third-party/nanors
      stageSubmodule ${submodules.nvenc-headers} third-party/nvenc-headers/1301
      stageSubmodule ${submodules.tray} third-party/tray
      stageSubmodule ${submodules.wayland-protocols} third-party/wayland-protocols
      stageSubmodule ${submodules.wlr-protocols} third-party/wlr-protocols
    '';

    patches = [
      ./patches/linux-path-lookup.patch
      ./patches/cuda-cstdint.patch
      ./patches/nvenc-linux-version-check.patch
      ./patches/linux-web-dir-env.patch
      ./patches/linux-display-layout-api.patch
      ./patches/linux-backend-fixes.patch
      ./patches/linux-vdd-wayland-fixes.patch
    ];

    postPatch = ''
      # Use system Boost from nixpkgs instead of FetchContent network download.
      # System Boost CONFIG mode does not export separate targets for header-only libs (asio, beast, etc.),
      # so find compiled components and alias header-only Boost::* targets to Boost::headers.
      substituteInPlace cmake/dependencies/Boost_Sunshine.cmake \
        --replace-fail 'set(BOOST_VERSION "1.92.0")' 'set(BOOST_VERSION "${boost.version}")' \
        --replace-fail 'set(BOOST_RELEASE_VERSION "1.92.0")' 'set(BOOST_RELEASE_VERSION "${boost.version}")' \
        --replace-fail 'find_package(Boost CONFIG ''${BOOST_VERSION} EXACT COMPONENTS ''${BOOST_COMPONENTS})' \
          'find_package(Boost CONFIG ''${BOOST_VERSION} EXACT REQUIRED COMPONENTS atomic filesystem locale log process program_options regex thread OPTIONAL_COMPONENTS system)' \
        --replace-fail 'foreach(_boost_header_only format optional random)' \
          'foreach(_boost_header_only asio beast crc format function math optional property_tree random system uuid)'
      echo 'set(FETCH_CONTENT_BOOST_USED TRUE)' >> cmake/dependencies/Boost_Sunshine.cmake

      # Require system nlohmann_json instead of falling back to FetchContent.
      substituteInPlace cmake/dependencies/nlohmann_json.cmake \
        --replace-fail 'find_package(nlohmann_json 3.12 QUIET GLOBAL)' 'find_package(nlohmann_json REQUIRED GLOBAL)'

      # Skip host FHS systemd/udev path discovery; explicit install dirs are passed via cmakeFlags.
      substituteInPlace cmake/packaging/linux.cmake \
        --replace-fail 'find_package(Systemd)' "" \
        --replace-fail 'find_package(Udev)' ""

      if [ -f packaging/linux/sunshine.service.in ]; then
        substituteInPlace packaging/linux/sunshine.service.in \
          --replace-warn '/bin/sleep' '${lib.getExe' coreutils "sleep"}'
      fi

    '';

    nativeBuildInputs = [
      cmake
      ninja
      pkg-config
      (python3.withPackages (ps: [
        ps.jinja2
        ps.setuptools
      ]))
      wayland-scanner
      shaderc
      autoPatchelfHook
    ]
    ++ lib.optionals cudaSupport [
      autoAddDriverRunpath
      cudaPackages.cuda_nvcc
      (lib.getDev cudaPackages.cuda_cudart)
    ];

    buildInputs = [
      boost
      curl
      zlib
      miniupnpc
      nlohmann_json
      openssl
      libopus
      avahi
      libevdev
      libpulseaudio
      libx11
      libxcb
      libxfixes
      libxrandr
      libxtst
      libxi
      libdrm
      wayland
      libffi
      libcap
      pcre2
      libuuid
      libselinux
      libsepol
      libthai
      libdatrie
      libxdmcp
      libxkbcommon
      libepoxy
      libva
      libvdpau
      numactl
      libgbm
      amf-headers
      svt-av1
      vulkan-loader
      pipewire
      systemdLibs
      libsecret
      libwebp
    ]
    ++ lib.optionals enableTray [
      qt6.qtbase
      qt6.qtsvg
      libnotify
    ]
    ++ lib.optionals cudaSupport [
      cudaPackages.cuda_cudart
    ];

    runtimeDependencies = [
      avahi
      libgbm
      libxrandr
      libxcb
      libglvnd
      vulkan-loader
    ];

    cmakeFlags = [
      "-Wno-dev"
      (lib.cmakeBool "BUILD_WEB_UI" false)
      (lib.cmakeBool "BOOST_USE_STATIC" false)
      (lib.cmakeBool "BUILD_DOCS" false)
      (lib.cmakeBool "BUILD_TESTS" false)
      (lib.cmakeBool "SUNSHINE_ENABLE_TRAY" enableTray)
      (lib.cmakeBool "SUNSHINE_REQUIRE_TRAY" false)
      (lib.cmakeBool "SUNSHINE_SYSTEM_WAYLAND_PROTOCOLS" false)
      (lib.cmakeBool "GLAD_SKIP_PIP_INSTALL" true)
      (lib.cmakeBool "UDEV_FOUND" true)
      (lib.cmakeBool "SYSTEMD_FOUND" true)
      (lib.cmakeFeature "UDEV_RULES_INSTALL_DIR" "lib/udev/rules.d")
      (lib.cmakeFeature "SYSTEMD_USER_UNIT_INSTALL_DIR" "lib/systemd/user")
      (lib.cmakeFeature "SYSTEMD_MODULES_LOAD_DIR" "lib/modules-load.d")
      (lib.cmakeFeature "SUNSHINE_EXECUTABLE_PATH" "${placeholder "out"}/bin/sunshine")
      (lib.cmakeFeature "SUNSHINE_PUBLISHER_NAME" "purilin-nixos")
      (lib.cmakeBool "SUNSHINE_ENABLE_CUDA" cudaSupport)
    ]
    ++ lib.optionals (cudaSupport && cudaArchitectures != null) [
      (lib.cmakeFeature "CMAKE_CUDA_ARCHITECTURES" (lib.concatStringsSep ";" cudaArchitectures))
    ];

    env = {
      BUILD_VERSION = finalAttrs.version;
      BRANCH = "master";
      COMMIT = rev;
    };

    # Provide an empty placeholder directory so CMake's `install(DIRECTORY assets/web)`
    # succeeds without coupling the heavy C++/CUDA derivation to the Vite `ui` derivation.
    preBuild = ''
      mkdir -p assets/web
    '';

    buildFlags = [ "sunshine" ];

    # autoAddDriverRunpath bakes /run/opengl-driver/lib into DT_RUNPATH (survives AT_SECURE=1
    # and avoids polluting child processes with LD_LIBRARY_PATH).
    postInstall = ''
      # Avoid duplicate headless launcher entries in desktop menus; systemd auto-starts the service
      # and `foundation-sunshine-webui` provides the Chrome app-mode launcher + restart action.
      rm -f "$out/share/applications/sunshine.desktop" \
            "$out/share/applications/sunshine_terminal.desktop" \
            "$out/lib/systemd/user/sunshine.service" \
            "$out/share/systemd/user/sunshine.service"
    '';

    doInstallCheck = true;
    nativeInstallCheckInputs = [ udevCheckHook ];

    meta = {
      description = "Foundation Sunshine (Linux / Wayland / NVIDIA experimental NixOS build)";
      homepage = "https://github.com/AlkaidLab/foundation-sunshine";
      license = lib.licenses.gpl3Only;
      mainProgram = "sunshine";
      platforms = lib.platforms.linux;
    };
  });
in
stdenvNoCC.mkDerivation {
  pname = "foundation-sunshine";
  inherit version;

  strictDeps = true;
  dontUnpack = true;
  dontBuild = true;
  dontWrapQtApps = true;

  nativeBuildInputs = [
    makeWrapper
  ]
  ++ lib.optionals enableTray [
    qt6.wrapQtAppsHook
  ];

  buildInputs = lib.optionals enableTray [
    qt6.qtbase
    qt6.qtsvg
  ];

  installPhase = ''
    runHook preInstall

    mkdir -p "$out/bin" "$out/share/sunshine"
    for dir in lib share; do
      if [ -d "${unwrapped}/$dir" ]; then
        mkdir -p "$out/$dir"
        cp -rs --no-preserve=mode "${unwrapped}/$dir/." "$out/$dir/"
        chmod -R u+w "$out/$dir"
      fi
    done
    # unwrapped's fixupPhase already moved lib/systemd/user -> share/systemd/user and left a symlink;
    # drop that symlink so our own fixupPhase doesn't try to mv files out of the read-only unwrapped store path.
    if [ -L "$out/lib/systemd/user" ]; then
      rm -f "$out/lib/systemd/user"
      rmdir "$out/lib/systemd" 2>/dev/null || true
    fi

    # Wire the decoupled Vite WebUI output into share/sunshine/web.
    rm -rf "$out/share/sunshine/web"
    ln -s "${ui}/build/assets/web" "$out/share/sunshine/web"

    runHook postInstall
  '';

  postFixup = ''
    wrapperArgs=(
      --prefix PATH : "${lib.makeBinPath [ wlr-randr xdg-utils ]}"
      --set-default SUNSHINE_WEB_DIR "${ui}/build/assets/web/"
    )
    ${lib.optionalString enableTray ''wrapperArgs+=("''${qtWrapperArgs[@]}")''}
    makeWrapper "${unwrapped}/bin/sunshine" "$out/bin/sunshine" "''${wrapperArgs[@]}"
  '';

  passthru = {
    inherit ui unwrapped cudaSupport enableTray;
  };

  meta = unwrapped.meta;
}
