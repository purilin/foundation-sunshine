{
  description = "Foundation Sunshine (NixOS + Wayland + NVIDIA experimental flake)";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    foundation-ui = {
      url = "github:AlkaidLab/foundation-ui";
      flake = false;
    };

    # Linux-required git submodules pinned as flake inputs so consumers can use plain
    # `github:purilin/foundation-sunshine/nixos-wayland` without `?submodules=1`.
    sub-build-deps = {
      url = "github:AlkaidLab/foundation-build-deps/1b6a3546f48a1771b295d24de9f1fef8d174e16d";
      flake = false;
    };
    sub-inputtino = {
      url = "github:games-on-whales/inputtino/d28ec79eb63324e68d73a7de22bcb5ff0a6f6bf8";
      flake = false;
    };
    sub-moonlight-audio-haptics = {
      url = "github:AlkaidLab/moonlight-audio-haptics/c4f1b8c4b978129a96fdacd5249b2c5ddf7bd467";
      flake = false;
    };
    sub-moonlight-common-c = {
      url = "github:qiin2333/moonlight-common-c/0bebe7a182f68e9d1722136d5144c14afc46702e";
      flake = false;
    };
    sub-enet = {
      url = "github:cgutman/enet/aca87840b57f045a1f7f9299e4b1b9b8e2a5e2f1";
      flake = false;
    };
    sub-nanors = {
      url = "github:sleepybishop/nanors/57ee5e921bd5047bca7ad377b181b7c28ea09731";
      flake = false;
    };
    sub-nvenc-headers = {
      url = "github:FFmpeg/nv-codec-headers/0a6fba9a2820628b8103464f4c8753ee05838baa";
      flake = false;
    };
    sub-tray = {
      url = "github:LizardByte/tray/9a1c9540f10f3847c54af30d5060345e8e7634ed";
      flake = false;
    };
    sub-wayland-protocols = {
      url = "github:LizardByte-infrastructure/wayland-protocols/1f5f2b50ea2d88a9cc307902de2c8ed6b6d86f7d";
      flake = false;
    };
    sub-wlr-protocols = {
      url = "gitlab:wlroots/wlr-protocols/a741f0ac5d655338a5100fc34bc8cec87d237346?host=gitlab.freedesktop.org";
      flake = false;
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      foundation-ui,
      sub-build-deps,
      sub-inputtino,
      sub-moonlight-audio-haptics,
      sub-moonlight-common-c,
      sub-enet,
      sub-nanors,
      sub-nvenc-headers,
      sub-tray,
      sub-wayland-protocols,
      sub-wlr-protocols,
    }:
    let
      inherit (nixpkgs) lib;
      fs = lib.fileset;
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = lib.genAttrs systems;
      pkgsFor = system: import nixpkgs { inherit system; };
      pkgsUnfreeFor =
        system:
        import nixpkgs {
          inherit system;
          config.allowUnfree = true;
        };

      # Narrow filesets so editing README-NIXOS.md, nix/module.nix, nix/webui-launcher.nix,
      # or flake.nix NEVER invalidates the heavy C++/CUDA or Vite WebUI build cache.
      uiSrc = fs.toSource {
        root = ./.;
        fileset = fs.unions [
          ./package.json
          ./scripts/vite
          ./src_assets/common/assets/web
        ];
      };

      cppSrc = fs.toSource {
        root = ./.;
        fileset = fs.difference ./. (
          fs.unions (
            [
              (fs.difference ./src_assets/common/assets/web ./src_assets/common/assets/web/public/images)
            ]
            ++ map fs.maybeMissing [
              ./.github
              ./docs
              ./gamebar-widget
              ./nix
              ./tests
              ./flake.nix
              ./flake.lock
              ./AGENTS.md
              ./LINUX_MIGRATION_REPORT.md
              ./LINUX_PORT_GAPS.md
              ./README.md
              ./README-NIXOS.md
              ./package.json
              ./package-lock.json
              ./scripts/vite
            ]
          )
        );
      };

      submodules = {
        build-deps = sub-build-deps;
        inputtino = sub-inputtino;
        moonlight-audio-haptics = sub-moonlight-audio-haptics;
        moonlight-common-c = sub-moonlight-common-c;
        enet = sub-enet;
        nanors = sub-nanors;
        nvenc-headers = sub-nvenc-headers;
        tray = sub-tray;
        wayland-protocols = sub-wayland-protocols;
        wlr-protocols = sub-wlr-protocols;
      };
    in
    {
      overlays.default = final: _prev: {
        foundation-sunshine-nocuda = final.callPackage ./nix/package.nix {
          src = cppSrc;
          inherit
            uiSrc
            foundation-ui
            submodules
            ;
          cudaSupport = false;
        };
        foundation-sunshine = final.callPackage ./nix/package.nix {
          src = cppSrc;
          inherit
            uiSrc
            foundation-ui
            submodules
            ;
          cudaSupport = final.config.cudaSupport or final.stdenv.hostPlatform.isx86_64;
        };
        foundation-sunshine-webui = final.callPackage ./nix/webui-launcher.nix { };
      };

      packages = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          foundation-sunshine-nocuda = pkgs.callPackage ./nix/package.nix {
            src = cppSrc;
            inherit
              uiSrc
              foundation-ui
              submodules
              ;
            cudaSupport = false;
          };
          foundation-sunshine-webui = pkgs.callPackage ./nix/webui-launcher.nix { };
          default =
            if system == "x86_64-linux" then
              self.packages.${system}.foundation-sunshine
            else
              self.packages.${system}.foundation-sunshine-nocuda;
        }
        // lib.optionalAttrs (system == "x86_64-linux") {
          foundation-sunshine = (pkgsUnfreeFor system).callPackage ./nix/package.nix {
            src = cppSrc;
            inherit
              uiSrc
              foundation-ui
              submodules
              ;
            cudaSupport = true;
          };
        }
      );

      nixosModules.default = import ./nix/module.nix;

      formatter = forAllSystems (system: (pkgsFor system).nixfmt);

      devShells = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          default = pkgs.mkShell {
            packages = with pkgs; [
              nixfmt
              statix
              deadnix
              shellcheck
              actionlint
              nodejs_22
              git
              ninja
            ];
          };
        }
      );
    };
}
