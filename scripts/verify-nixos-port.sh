#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "${repo_root}"

echo "=== [Gate 1] Security & Repository Hygiene ==="
if grep -rnE '(github_pat_|ghp_[A-Za-z0-9]{20,}|AUTHORIZATION:[[:space:]]*basic)' \
  flake.nix nix/ scripts/verify-nixos-port.sh nix/ci/nixos-wayland-ci.yml README-NIXOS.md 2>/dev/null; then
  echo "FAIL: Potential secret detected in tracked NixOS port files!" >&2
  exit 1
fi
if grep -qE '(@github\.com|extraHeader|github_pat_|ghp_)' .git/config 2>/dev/null; then
  echo "FAIL: Credentials found in .git/config!" >&2
  exit 1
fi
echo "PASS: Gate 1 clean."

echo "=== [Gate 2] Patch & CMake Contract Check ==="
for patch in nix/patches/*.patch; do
  echo "Checking patch: ${patch}"
  git apply --check "${patch}"
done
grep -qF 'find_package(Systemd)' cmake/packaging/linux.cmake
grep -qF 'find_package(Udev)' cmake/packaging/linux.cmake
grep -qF 'set(BOOST_VERSION "1.92.0")' cmake/dependencies/Boost_Sunshine.cmake
grep -qF 'set(BOOST_RELEASE_VERSION "1.92.0")' cmake/dependencies/Boost_Sunshine.cmake
grep -qF 'find_package(nlohmann_json 3.12 QUIET GLOBAL)' cmake/dependencies/nlohmann_json.cmake
echo "PASS: Gate 2 patches & CMake targets verified."

echo "=== [Gate 3] Static Structure & Optional Linters ==="
python3 - << 'PYEOF'
from pathlib import Path

for f in ["flake.nix", "nix/ui.nix", "nix/package.nix", "nix/module.nix"]:
    txt = Path(f).read_text(encoding="utf-8")
    assert txt.count("{") == txt.count("}"), f"Unbalanced braces in {f}"
    assert txt.count("[") == txt.count("]"), f"Unbalanced brackets in {f}"

patch_txt = Path("nix/patches/webui-linux-unavailable.patch").read_text(encoding="utf-8")
for required in ['id="hdr"', 'id="quality"', 'id="virtual"', 'v-if="platform === \'windows\'"', '<MBanner v-else']:
    assert required in patch_txt, f"Missing {required} in webui-linux-unavailable.patch"

print("PASS: Gate 3 static Nix & WebUI patch checks verified.")
PYEOF

if command -v shellcheck >/dev/null 2>&1; then
  shellcheck scripts/verify-nixos-port.sh
fi
if command -v nixfmt >/dev/null 2>&1; then
  nixfmt --check flake.nix nix/ui.nix nix/package.nix nix/module.nix
fi
if command -v statix >/dev/null 2>&1; then
  statix check flake.nix nix/
fi
if command -v deadnix >/dev/null 2>&1; then
  deadnix --fail flake.nix nix/
fi
if command -v actionlint >/dev/null 2>&1; then
  actionlint nix/ci/nixos-wayland-ci.yml
fi

echo "=== ALL LOCAL GATES (1-3) PASSED ==="
