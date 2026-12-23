{
  lib,
  stdenvNoCC,
  python3,
  wrapGAppsHook4,
  gobject-introspection,
  gtk4,
  libadwaita,
  librsvg,
  adwaita-icon-theme,
  libsecret,
  xdg-utils,
  icon ? ../assets/brand/sunshine.svg,
  version ? "0-unstable",
}:
let
  pythonEnv = python3.withPackages (ps: [ ps.pygobject3 ]);
in
stdenvNoCC.mkDerivation {
  pname = "foundation-sunshine-panel";
  inherit version;

  strictDeps = true;
  dontUnpack = true;
  dontBuild = true;
  dontWrapGApps = true;

  nativeBuildInputs = [
    wrapGAppsHook4
    gobject-introspection
  ];

  buildInputs = [
    gtk4
    libadwaita
    librsvg
    adwaita-icon-theme
    libsecret
    pythonEnv
  ];

  installPhase = ''
    runHook preInstall

    mkdir -p "$out/libexec/foundation-sunshine-panel" \
             "$out/bin" \
             "$out/share/applications" \
             "$out/share/icons/hicolor/scalable/apps"

    cp ${./panel/api.py} "$out/libexec/foundation-sunshine-panel/api.py"
    cp ${./panel/system_info.py} "$out/libexec/foundation-sunshine-panel/system_info.py"
    cp ${./panel/umbriel.py} "$out/libexec/foundation-sunshine-panel/umbriel.py"
    cp ${./panel/keyring_store.py} "$out/libexec/foundation-sunshine-panel/keyring_store.py"
    cp ${./panel/app.py} "$out/libexec/foundation-sunshine-panel/app.py"
    chmod 644 "$out/libexec/foundation-sunshine-panel/"*.py

    cat > "$out/bin/foundation-sunshine-panel" <<EOF
    #!${stdenvNoCC.shell}
    exec ${pythonEnv}/bin/python3 "$out/libexec/foundation-sunshine-panel/app.py" "\$@"
    EOF
    chmod 755 "$out/bin/foundation-sunshine-panel"

    cp ${icon} "$out/share/icons/hicolor/scalable/apps/foundation-sunshine-panel.svg"

    cat > "$out/share/applications/dev.purilin.FoundationSunshinePanel.desktop" <<'DESKTOP_EOF'
    [Desktop Entry]
    Type=Application
    Name=Foundation Sunshine Panel
    Name[zh_CN]=Foundation Sunshine 控制面板
    GenericName=Game Streaming Control Panel
    GenericName[zh_CN]=串流控制面板
    Comment=Native GTK4/Libadwaita control panel for Foundation Sunshine on Linux/Wayland
    Comment[zh_CN]=Foundation Sunshine 原生 Linux / Wayland 控制面板
    Exec=foundation-sunshine-panel
    Icon=foundation-sunshine-panel
    Terminal=false
    Categories=AudioVideo;Network;RemoteAccess;
    Keywords=sunshine;foundation;moonlight;gamestream;stream;panel;
    StartupWMClass=dev.purilin.FoundationSunshinePanel
    DESKTOP_EOF

    runHook postInstall
  '';

  preFixup = ''
    gappsWrapperArgs+=(
      --prefix PATH : "${lib.makeBinPath [ xdg-utils ]}"
    )
  '';

  postFixup = ''
    wrapGApp "$out/bin/foundation-sunshine-panel"
  '';

  meta = {
    description = "Native GTK4 + Libadwaita control panel for Foundation Sunshine on Linux/Wayland";
    homepage = "https://github.com/AlkaidLab/foundation-sunshine";
    license = lib.licenses.gpl3Only;
    mainProgram = "foundation-sunshine-panel";
    platforms = lib.platforms.linux;
  };
}
