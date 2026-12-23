{
  lib,
  buildNpmPackage,
  importNpmLock,
  nodejs_22,
  src,
  version,
  foundation-ui,
  enableLinuxUiUnavailablePatch ? true,
}:
let
  # Build foundation-ui's own node_modules directly from its package-lock.json (no manual hash!).
  foundationUiNodeModules = importNpmLock.buildNodeModules {
    npmRoot = foundation-ui;
    nodejs = nodejs_22;
  };

  # Strip the external sibling symlink `"../ds5-ui-m3e"` from the lockfile passed to importNpmLock
  # so pure-Nix evaluation never tries to read outside `src`; we wire ../ds5-ui-m3e in postUnpack.
  rawPkg = builtins.fromJSON (builtins.readFile "${src}/package.json");
  rawLock = builtins.fromJSON (builtins.readFile "${src}/package-lock.json");

  cleanPkg = rawPkg // {
    dependencies = builtins.removeAttrs (rawPkg.dependencies or { }) [ "foundation-ui" ];
  };
  cleanLock = rawLock // {
    packages =
      (builtins.removeAttrs (rawLock.packages or { }) [
        "../ds5-ui-m3e"
        "node_modules/foundation-ui"
      ])
      // {
        "" = (rawLock.packages."" or { }) // {
          dependencies = builtins.removeAttrs ((rawLock.packages."" or { }).dependencies or { }) [
            "foundation-ui"
          ];
        };
      };
  };
in
buildNpmPackage {
  pname = "foundation-sunshine-ui";
  inherit version src;

  nodejs = nodejs_22;

  # Zero-hash lockfile import (reads integrity hashes directly from package-lock.json).
  npmDeps = importNpmLock {
    package = cleanPkg;
    packageLock = cleanLock;
  };
  npmConfigHook = importNpmLock.npmConfigHook;

  # Stage foundation-ui + its hydrated node_modules at ../ds5-ui-m3e so Vite & foundationUi.js
  # resolve both `foundation-ui/*` and `@material/web/*` cleanly inside the Nix sandbox.
  postUnpack = ''
    cp -r ${foundation-ui} "$NIX_BUILD_TOP/ds5-ui-m3e"
    chmod -R u+w "$NIX_BUILD_TOP/ds5-ui-m3e"
    ln -s ${foundationUiNodeModules}/node_modules "$NIX_BUILD_TOP/ds5-ui-m3e/node_modules"
  '';

  patches = lib.optionals enableLinuxUiUnavailablePatch [
    ./patches/webui-linux-unavailable.patch
  ];

  # Ensure node_modules/foundation-ui resolves to our staged sibling checkout after npmConfigHook.
  preBuild = ''
    rm -rf node_modules/foundation-ui
    ln -s "$NIX_BUILD_TOP/ds5-ui-m3e" node_modules/foundation-ui
  '';

  env = {
    FOUNDATION_UI_DIR = "../ds5-ui-m3e";
    # package.json specifies engines.node >=26.7.0, while Vite 8 / Rolldown run on Node >=22.13.
    npm_config_engine_strict = "false";
  };

  npmBuildScript = "build";

  installPhase = ''
    runHook preInstall
    mkdir -p "$out"
    cp -a build "$out/"
    runHook postInstall
  '';
}
