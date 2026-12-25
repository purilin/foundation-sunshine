{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.foundation-sunshine;
  basePkg = cfg.package;
  pkgOverrides =
    lib.optionalAttrs (cfg.cudaArchitectures != null && (basePkg.cudaSupport or false)) {
      inherit (cfg) cudaArchitectures;
    }
    // lib.optionalAttrs (cfg.enableTray != (basePkg.enableTray or false)) {
      inherit (cfg) enableTray;
    };
  pkg = if pkgOverrides != { } && (basePkg ? override) then basePkg.override pkgOverrides else basePkg;
  usingNvidia = lib.elem "nvidia" (config.services.xserver.videoDrivers or [ ]);
  hasPipeWire = config.services.pipewire.enable or false;
  hasPipeWirePulse = hasPipeWire && (config.services.pipewire.pulse.enable or false);
  hasPulseAudio = config.services.pulseaudio.enable or false;
  needsWrapper = cfg.capSysAdmin || cfg.enableVirtualDisplay;
  wrapperCaps =
    if cfg.enableVirtualDisplay then
      "cap_sys_admin,cap_dac_read_search,cap_dac_override,cap_sys_ptrace+p"
    else
      "cap_sys_admin+p";
  # When capabilities are needed, point security.wrappers at the real ELF binary
  # (unwrapped/bin/sunshine, or .sunshine-wrapped for legacy single-layer packages),
  # because Linux ignores file capabilities on `#!` shell scripts created by makeWrapper.
  wrapperSource =
    if pkg ? unwrapped then
      "${pkg.unwrapped}/bin/sunshine"
    else
      "${pkg}/bin/.sunshine-wrapped";
  sunshineBin =
    if needsWrapper then
      "${config.security.wrapperDir}/foundation-sunshine"
    else
      lib.getExe pkg;
in
{
  imports = [
    (lib.mkRemovedOptionModule
      [ "services" "foundation-sunshine" "enablePanel" ]
      "The GTK4 panel was replaced by `services.foundation-sunshine.enableWebUILauncher` (lightweight Chrome app-mode WebUI launcher)."
    )
    (lib.mkRemovedOptionModule
      [ "services" "foundation-sunshine" "panelPackage" ]
      "The GTK4 panel was replaced by `services.foundation-sunshine.webUILauncherPackage`."
    )
  ];

  options.services.foundation-sunshine = {
    enable = lib.mkEnableOption "Foundation Sunshine game streaming host (Wayland + NVIDIA)";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.foundation-sunshine;
      defaultText = lib.literalExpression "pkgs.foundation-sunshine";
      description = ''
        Foundation Sunshine package to use. Add `foundation-sunshine.overlays.default`
        to `nixpkgs.overlays` or set this option explicitly.
      '';
    };

    cudaArchitectures = lib.mkOption {
      type = lib.types.nullOr (lib.types.listOf lib.types.str);
      default = null;
      example = [ "89" ];
      description = ''
        Optional list of NVIDIA CUDA SM architectures to compile for (e.g. `["86"]` for RTX 30,
        `["89"]` for RTX 40, `["120"]` for RTX 50). Setting this to your single GPU architecture
        significantly reduces CUDA compilation time compared to the multi-arch default.
      '';
    };

    enableTray = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Build and link the Qt6 system tray icon (`SUNSHINE_ENABLE_TRAY`).
        Disabled by default on NixOS Wayland to drop the Qt6/libnotify closure and avoid
        `AT_SECURE=1` Qt plugin path issues under capability wrappers; `/api/tray/action`
        and the Chrome WebUI launcher remain fully functional without it.
      '';
    };

    enableWebUILauncher = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Install a lightweight Chrome app-mode `.desktop` launcher (`foundation-sunshine-webui`)
        for the local Foundation Sunshine WebUI.
      '';
    };

    webUILauncherPackage = lib.mkOption {
      type = lib.types.package;
      default = pkgs.foundation-sunshine-webui;
      defaultText = lib.literalExpression "pkgs.foundation-sunshine-webui";
      description = "WebUI desktop launcher package to install when `enableWebUILauncher` is true.";
    };

    autoStart = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Start Foundation Sunshine automatically with graphical-session.target.";
    };

    capSysAdmin = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Grant cap_sys_admin+p via security.wrappers for KMS/DRM capture.
        Enabled by default because compositors without `wlr-export-dmabuf` (such as Umbriel)
        require KMS capture on Linux.
      '';
    };

    enableVirtualDisplay = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Grant the additional Linux capabilities required by Foundation Sunshine's native
        virtual display (VDD) backend (`cap_dac_read_search`, `cap_dac_override`, `cap_sys_ptrace`
        alongside `cap_sys_admin`), allowing dynamic EDID injection onto an unused GPU connector
        to match client (phone/tablet) resolutions and refresh rates.
      '';
    };

    openFirewall = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Open TCP/UDP streaming ports required by Sunshine / Moonlight.";
    };

    openWebUI = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Also open TCP port 47990 (Web UI) in the firewall. Disabled by default for LAN safety.";
    };

    users = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "purilin" ];
      description = "Existing users to add to uinput, input, video, and render groups.";
    };

    extraPath = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
      description = "Additional packages appended to the foundation-sunshine user service PATH (e.g. steam, pulseaudio).";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = !(config.services.sunshine.enable or false);
        message = ''
          `services.foundation-sunshine.enable` conflicts with `services.sunshine.enable`
          on the default Sunshine/Moonlight ports (47984-48010). Disable one of them.
        '';
      }
      {
        assertion = lib.all (u: builtins.hasAttr u config.users.users) cfg.users;
        message = "Every user listed in `services.foundation-sunshine.users` must exist in `users.users`.";
      }
    ];

    warnings =
      lib.optional (!config.services.avahi.enable)
        "services.foundation-sunshine: `services.avahi.enable` is false; Moonlight LAN auto-discovery will not work."
      ++ lib.optional (usingNvidia && !(pkg.cudaSupport or false))
        "services.foundation-sunshine: NVIDIA driver detected but package lacks `cudaSupport`; NVENC will be unavailable."
      ++ lib.optional (cfg.cudaArchitectures != null && !(basePkg.cudaSupport or false))
        "services.foundation-sunshine: `cudaArchitectures` is set but `package` was built without `cudaSupport`; the setting has no effect."
      ++ lib.optional (!hasPipeWire && !hasPulseAudio)
        "services.foundation-sunshine: neither `services.pipewire.enable` nor `services.pulseaudio.enable` is enabled; audio streaming and virtual microphone will be unavailable."
      ++ lib.optional (hasPipeWire && !hasPipeWirePulse && !hasPulseAudio)
        "services.foundation-sunshine: `services.pipewire.pulse.enable` is false; Foundation Sunshine uses libpulse for audio capture and virtual microphone. Enable `services.pipewire.pulse.enable = true`."
      ++ lib.optional (cfg.users == [ ])
        "services.foundation-sunshine: `users` is empty; ensure your desktop user belongs to `uinput`, `input`, `video`, and `render` groups for virtual input and KMS capture."
      ++ lib.optional (cfg.enableTray && needsWrapper)
        "services.foundation-sunshine: `enableTray = true` with `capSysAdmin` or `enableVirtualDisplay` executes the unwrapped ELF via `security.wrappers` (`AT_SECURE=1`), bypassing Qt6 wrapper environment variables; the tray icon may fail to load.";

    environment.systemPackages = [ pkg ] ++ lib.optional cfg.enableWebUILauncher cfg.webUILauncherPackage;

    # Enable Avahi mDNS publishing by default for Moonlight client discovery.
    services.avahi = {
      enable = lib.mkDefault true;
      openFirewall = lib.mkDefault cfg.openFirewall;
      settings.publish = {
        disable-publishing = lib.mkDefault false;
        disable-user-service-publishing = lib.mkDefault false;
        publish-addresses = lib.mkDefault true;
      };
    };

    # Virtual input (uinput) + DualSense/DualShock uhid udev rule.
    hardware.uinput.enable = true;
    boot.kernelModules = [ "uhid" ];
    services.udev.packages = [ (pkg.unwrapped or pkg) ];
    services.udev.extraRules = ''
      KERNEL=="uhid", GROUP="input", MODE="0660", OPTIONS+="static_node=uhid", TAG+="uaccess"
    '';

    users.users = lib.genAttrs cfg.users (_: {
      extraGroups = [
        "uinput"
        "input"
        "video"
        "render"
      ];
    });

    security.wrappers.foundation-sunshine = lib.mkIf needsWrapper {
      owner = "root";
      group = "video";
      permissions = "0550";
      capabilities = wrapperCaps;
      source = wrapperSource;
    };

    networking.firewall = lib.mkIf cfg.openFirewall {
      allowedTCPPorts = [
        47984
        47989
        48010
      ]
      ++ lib.optional cfg.openWebUI 47990;
      allowedUDPPorts = [
        47998
        47999
        48000
        48001
        48002
        48010
      ];
    };

    systemd.user.services.foundation-sunshine = {
      description = "Foundation Sunshine self-hosted game stream host";
      environment = lib.optionalAttrs (pkg ? ui) {
        SUNSHINE_WEB_DIR = "${pkg.ui}/build/assets/web/";
      };
      wantedBy = lib.optionals cfg.autoStart [ "graphical-session.target" ];
      wants = lib.optionals hasPipeWirePulse [ "pipewire-pulse.service" ];
      partOf = [ "graphical-session.target" ];
      after = [
        "graphical-session.target"
        "pipewire.service"
        "pipewire-pulse.service"
      ];
      unitConfig = {
        StartLimitIntervalSec = 60;
        StartLimitBurst = 5;
      };
      serviceConfig = {
        # Keep NixOS user/system profile directories on PATH alongside Sunshine's own
        # tools (wlr-randr, xdg-utils, setsid/util-linux, coreutils) so launched apps
        # such as Steam, games, and prep-cmd scripts resolve normally.
        Environment = [
          "PATH=${lib.makeBinPath ([ pkgs.wlr-randr pkgs.xdg-utils pkgs.util-linux pkgs.coreutils ] ++ cfg.extraPath)}:%h/.nix-profile/bin:%h/.local/bin:/etc/profiles/per-user/%u/bin:/run/wrappers/bin:/run/current-system/sw/bin"
        ];
        ExecStart = sunshineBin;
        Restart = "on-failure";
        RestartSec = "5s";
      };
    };
  };
}
