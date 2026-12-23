{
  lib,
  buildNpmPackage,
  fetchNpmDeps,
  nodejs_22,
  src,
  version,
  foundation-ui,
  enableLinuxUiUnavailablePatch ? true,
  # First build prints the real SRI hashes; replace lib.fakeHash with them.
  foundationUiNpmDepsHash ? lib.fakeHash,
  npmDepsHash ? lib.fakeHash,
}:
let
  foundationUiDeps = fetchNpmDeps {
    pname = "foundation-ui-npm-deps";
    version = foundation-ui.shortRev or "unstable";
    src = foundation-ui;
    hash = foundationUiNpmDepsHash;
  };
in
buildNpmPackage {
  pname = "foundation-sunshine-ui";
  inherit version src npmDepsHash;

  nodejs = nodejs_22;

  # package.json references `"foundation-ui": "file:../ds5-ui-m3e"`.
  # foundation-ui has its own dependencies (@material/web, etc.) that are NOT in
  # foundation-sunshine's package-lock.json, so we hydrate its node_modules too.
  postUnpack = ''
    cp -r ${foundation-ui} "$NIX_BUILD_TOP/ds5-ui-m3e"
    chmod -R u+w "$NIX_BUILD_TOP/ds5-ui-m3e"
    pushd "$NIX_BUILD_TOP/ds5-ui-m3e" >/dev/null
    npmDeps=${foundationUiDeps} npm_config_offline=true npmConfigHook
    popd >/dev/null
  '';

  patches = lib.optionals enableLinuxUiUnavailablePatch [
    ./patches/webui-linux-unavailable.patch
  ];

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
