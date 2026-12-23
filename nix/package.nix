{
  lib,
  stdenv,
  callPackage,
  src,
  foundation-ui,
  submodules ? { },
  rev ? "dirty",
  lastModifiedDate ? "19700101",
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
  qt6,
  libnotify,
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
  # Turing -> Blackwell; override via `.override { cudaArchitectures = [ "89" ]; }` if desired.
  cudaArchitectures ? [
    "75"
    "80"
    "86"
    "89"
    "90"
  ],
  enableLinuxUiUnavailablePatch ? true,
}:
let
  stdenv' = if cudaSupport then cudaPackages.backendStdenv else stdenv;

  mkDate =
    d:
    lib.concatStringsSep "-" [
      (builtins.substring 0 4 d)
      (builtins.substring 4 2 d)
      (builtins.substring 6 2 d)
    ];

  version = "0-unstable-${mkDate lastModifiedDate}";

  ui = callPackage ./ui.nix {
    inherit
      src
      version
      foundation-ui
      enableLinuxUiUnavailablePatch
      ;
  };
in
stdenv'.mkDerivation (finalAttrs: {
  pname = "foundation-sunshine";
  inherit version src;

  __structuredAttrs = true;
  strictDeps = true;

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
  ]
  ++ lib.optionals enableLinuxUiUnavailablePatch [
    ./patches/webui-linux-unavailable.patch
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

    if [ -f packaging/linux/sunshine.desktop ]; then
      substituteInPlace packaging/linux/sunshine.desktop \
        --replace-warn 'Exec=systemctl --user start sunshine' 'Exec=systemctl --user start foundation-sunshine.service'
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
    makeWrapper
    qt6.wrapQtAppsHook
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
    qt6.qtbase
    qt6.qtsvg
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
    libnotify
    systemdLibs
    libsecret
    libwebp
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
    (lib.cmakeBool "SUNSHINE_ENABLE_TRAY" true)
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

  # cmakeConfigurePhase enters `build/`, so `pwd` is ${CMAKE_CURRENT_BINARY_DIR}.
  preBuild = ''
    mkdir -p assets
    cp -r ${ui}/build/assets/web assets/web
  '';

  buildFlags = [ "sunshine" ];

  dontWrapQtApps = true;

  # autoAddDriverRunpath bakes /run/opengl-driver/lib into DT_RUNPATH (survives AT_SECURE=1
  # and avoids polluting child processes with LD_LIBRARY_PATH).
  postInstall = ''
    # Avoid duplicate headless launcher entries in desktop menus; systemd auto-starts the service
    # and `foundation-sunshine-webui` provides the Chrome app-mode launcher + restart action.
    rm -f "$out/share/applications/sunshine.desktop"           "$out/share/applications/sunshine_terminal.desktop"
  '';

  postFixup = ''
    wrapProgram "$out/bin/sunshine" "''${qtWrapperArgs[@]}" --prefix PATH : "${lib.makeBinPath [ wlr-randr xdg-utils ]}"
  '';

  doInstallCheck = true;
  nativeInstallCheckInputs = [ udevCheckHook ];

  passthru = {
    inherit ui cudaSupport;
  };

  meta = {
    description = "Foundation Sunshine (Linux / Wayland / NVIDIA experimental NixOS build)";
    homepage = "https://github.com/AlkaidLab/foundation-sunshine";
    license = lib.licenses.gpl3Only;
    mainProgram = "sunshine";
    platforms = lib.platforms.linux;
  };
})
