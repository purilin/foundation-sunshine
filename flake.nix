{
  description = "Foundation Sunshine (NixOS + Wayland + NVIDIA experimental flake)";

  inputs = {
    self.submodules = true;
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    foundation-ui = {
      url = "github:AlkaidLab/foundation-ui";
      flake = false;
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      foundation-ui,
    }:
    let
      inherit (nixpkgs) lib;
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
      rev = self.shortRev or self.dirtyShortRev or "dirty";
      lastModifiedDate = self.lastModifiedDate or "19700101";
    in
    {
      overlays.default = final: _prev: {
        foundation-sunshine-nocuda = final.callPackage ./nix/package.nix {
          src = self;
          inherit foundation-ui rev lastModifiedDate;
          cudaSupport = false;
        };
        foundation-sunshine = final.callPackage ./nix/package.nix {
          src = self;
          inherit foundation-ui rev lastModifiedDate;
          cudaSupport = final.config.cudaSupport or true;
        };
      };

      packages = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          foundation-sunshine-nocuda = pkgs.callPackage ./nix/package.nix {
            src = self;
            inherit foundation-ui rev lastModifiedDate;
            cudaSupport = false;
          };
          default =
            if system == "x86_64-linux" then
              self.packages.${system}.foundation-sunshine
            else
              self.packages.${system}.foundation-sunshine-nocuda;
        }
        // lib.optionalAttrs (system == "x86_64-linux") {
          foundation-sunshine = (pkgsUnfreeFor system).callPackage ./nix/package.nix {
            src = self;
            inherit foundation-ui rev lastModifiedDate;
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
