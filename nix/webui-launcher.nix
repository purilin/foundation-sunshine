{
  lib,
  stdenvNoCC,
  coreutils,
  xdg-utils,
  icon ? ../assets/brand/sunshine.svg,
  url ? "https://localhost:47990",
  version ? "0-unstable",
}:
stdenvNoCC.mkDerivation {
  pname = "foundation-sunshine-webui";
  inherit version;

  strictDeps = true;
  dontUnpack = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall

    mkdir -p "$out/bin" \
             "$out/share/applications" \
             "$out/share/icons/hicolor/scalable/apps"

    cat > "$out/bin/foundation-sunshine-webui" <<'SCRIPT_EOF'
    #!${stdenvNoCC.shell}
    set -eu

    DEFAULT_URL=${lib.escapeShellArg url}
    URL="''${SUNSHINE_WEBUI_URL:-$DEFAULT_URL}"
    case "$URL" in
      http://*|https://*) ;;
      *)
        printf 'foundation-sunshine-webui: refusing non-HTTP(S) URL: %s\n' "$URL" >&2
        exit 1
        ;;
    esac

    FALLBACK_PATH="${lib.makeBinPath [ coreutils xdg-utils ]}"
    PATH="''${PATH:+''${PATH}:}''${FALLBACK_PATH}"
    export PATH

    OPEN_DEFAULT=0
    if [ "''${1:-}" = "--open-default" ]; then
      OPEN_DEFAULT=1
      shift
    fi

    # Ensure the user service is running before opening the WebUI.
    WAIT_FOR_PORT=0
    if command -v systemctl >/dev/null 2>&1; then
      if ! systemctl --user is-active --quiet foundation-sunshine.service 2>/dev/null; then
        if systemctl --user start foundation-sunshine.service >/dev/null 2>&1; then
          WAIT_FOR_PORT=1
        fi
      fi
    fi

    # Bounded readiness wait (~8s) when we just started the service, avoiding ERR_CONNECTION_REFUSED.
    if [ "$WAIT_FOR_PORT" -eq 1 ]; then
      port="''${URL##*:}"
      port="''${port%%[/?#]*}"
      case "$port" in
        *[!0-9]*|"") port=47990 ;;
      esac
      i=0
      while [ "$i" -lt 40 ]; do
        if (exec 3<>/dev/tcp/127.0.0.1/"$port") 2>/dev/null; then
          break
        fi
        sleep 0.2
        i=$((i + 1))
      done
    fi

    if [ "$OPEN_DEFAULT" -eq 1 ]; then
      exec xdg-open "$URL"
    fi

    # Prefer Chrome / Chromium in standalone --app mode (reuses normal profile cookies & Remember-Me).
    # SUNSHINE_WEBUI_BROWSER accepts an executable name or path (without extra arguments).
    for candidate in \
      "''${SUNSHINE_WEBUI_BROWSER:-}" \
      google-chrome-stable \
      google-chrome \
      chromium \
      chromium-browser \
      brave \
      microsoft-edge
    do
      [ -n "$candidate" ] || continue
      if browser_bin="$(command -v "$candidate" 2>/dev/null)"; then
        case "$(basename "$browser_bin")" in
          *chrome*|*chromium*|*brave*|*edge*)
            exec "$browser_bin" "--app=$URL" "--class=foundation-sunshine-webui" "--ozone-platform-hint=auto" "$@"
            ;;
          *)
            exec "$browser_bin" "$URL" "$@"
            ;;
        esac
      fi
    done

    exec xdg-open "$URL"
    SCRIPT_EOF
    chmod 755 "$out/bin/foundation-sunshine-webui"

    cp "${icon}" "$out/share/icons/hicolor/scalable/apps/foundation-sunshine-webui.svg"

    cat > "$out/share/applications/foundation-sunshine-webui.desktop" <<DESKTOP_EOF
    [Desktop Entry]
    Type=Application
    Version=1.0
    Name=Foundation Sunshine WebUI
    Name[zh_CN]=Foundation Sunshine 控制台
    GenericName=Game Streaming Web Console
    GenericName[zh_CN]=串流网页控制台
    Comment=Open Foundation Sunshine WebUI in Chrome app mode
    Comment[zh_CN]=在 Chrome 独立应用窗口中打开 Foundation Sunshine 控制台
    Exec=$out/bin/foundation-sunshine-webui
    Icon=foundation-sunshine-webui
    Terminal=false
    Categories=AudioVideo;Network;RemoteAccess;
    Keywords=sunshine;foundation;moonlight;gamestream;stream;webui;
    StartupWMClass=foundation-sunshine-webui
    Actions=RestartService;OpenInBrowser;

    [Desktop Action RestartService]
    Name=Restart Sunshine Service
    Name[zh_CN]=重启 Sunshine 服务
    Exec=systemctl --user restart foundation-sunshine.service

    [Desktop Action OpenInBrowser]
    Name=Open in Default Browser
    Name[zh_CN]=在默认浏览器中打开
    Exec=$out/bin/foundation-sunshine-webui --open-default
    DESKTOP_EOF

    runHook postInstall
  '';

  meta = {
    description = "Lightweight Chrome app-mode desktop launcher for Foundation Sunshine WebUI";
    homepage = "https://github.com/AlkaidLab/foundation-sunshine";
    license = lib.licenses.gpl3Only;
    mainProgram = "foundation-sunshine-webui";
    platforms = lib.platforms.linux;
  };
}
