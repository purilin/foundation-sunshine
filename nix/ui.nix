{
  lib,
  buildNpmPackage,
  importNpmLock,
  nodejs_22,
  writeText,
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

  # Strip the external sibling `"foundation-ui": "file:../ds5-ui-m3e"` from package.json
  # and use our hydrated lockfile (all 216 packages with verified resolved + integrity URLs).
  rawPkg = builtins.fromJSON (builtins.readFile "${src}/package.json");
  cleanPkg = rawPkg // {
    dependencies = builtins.removeAttrs (rawPkg.dependencies or { }) [ "foundation-ui" ];
  };
  cleanPkgFile = writeText "foundation-sunshine-package.json" (builtins.toJSON cleanPkg);
  cleanLock = builtins.fromJSON (builtins.readFile ./ui-package-lock.json);
in
buildNpmPackage {
  pname = "foundation-sunshine-ui";
  inherit version src;

  nodejs = nodejs_22;

  # Zero-hash lockfile import (reads resolved + integrity directly from ./ui-package-lock.json).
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

  # Keep working-tree package.json & package-lock.json in exact sync with importNpmLock for `npm ci`.
  postPatch = ''
    cp ${cleanPkgFile} package.json
    cp ${./ui-package-lock.json} package-lock.json
  '';

  # Wire node_modules/foundation-ui to our staged sibling checkout after npmConfigHook.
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
