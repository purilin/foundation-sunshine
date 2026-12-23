# Foundation Sunshine — NixOS + Umbriel (Wayland) + NVIDIA

本分支（`nixos-wayland`）基于社区 Linux 移植分支 `QiE2035/foundation-sunshine` (`linux-migration`, `16a99c5`)，补充了 NixOS Flake、NixOS 系统模块、Linux 兼容性补丁与多阶段审查脚本。

## 已包含的修复与特性

1. **零手工 Hash 前端构建 (`nix/ui.nix`)**：
   - 使用 `pkgs.importNpmLock` + `importNpmLock.buildNodeModules` 直接从 `package-lock.json` 解析依赖，**无需维护 `npmDepsHash`**。
2. **WebUI 不可用状态占位（零无效轮询）**：`nix/patches/webui-linux-unavailable.patch`
   - 在 `WebShell.vue` 中向 Linux 侧边栏开放「HDR」「基地虚拟显示器」入口。
   - 在 `Display.vue` 中改用 `v-if="platform === 'windows'"` + `v-else` 静态占位横幅，避免挂载 Windows 组件触发 `/api/vdd/status` 与 `/api/vulkan-hdr-bridge` 报错。
   - 在 `DisplayAdvanced.vue` 中屏蔽 Linux 下无意义的 `MatLiveSettings`（每 3s 轮询 `/api/mat/status`）与 `NvidiaVsyncCard` 监听器。
3. **NixOS C++ 兼容性补丁**：
   - `nix/patches/linux-path-lookup.patch`：修复 `wlr_randr.cpp` 与 `compositor_output.cpp` 硬编码 `/usr/bin` 导致 NixOS 上永远检测不到合成器工具的问题。
   - `nix/patches/cuda-cstdint.patch`：为 `cuda.cu` 补齐 `<cstdint>` 头文件（GCC 13/14 兼容）。
4. **NixOS + Umbriel + NVIDIA 模块 (`nix/module.nix`)**：
   - 通过 `overlays.default` 复用宿主 `nixpkgs`，避免双份闭包。
   - 使用 `autoAddDriverRunpath` 将 `/run/opengl-driver/lib` 写入 ELF `DT_RUNPATH`（兼容 `AT_SECURE=1` 且不污染子进程 `LD_LIBRARY_PATH`）。
   - `capSysAdmin` 默认为 `false`（Umbriel 走 `wlr` / `xdg-desktop-portal-umbriel` 抓屏无需 root 权限，避免 Steam/PipeWire 异常；若需 KMS 抓屏可设为 `true`，wrapper 自动指向真实 ELF `.sunshine-wrapped`）。
   - 自动启用 `services.avahi`（Moonlight mDNS 发现）、`hardware.uinput.enable` 与 `uhid` 规则，并检查 `services.sunshine` 端口冲突。

## 直接试构建

```bash
nix build "git+https://github.com/purilin/foundation-sunshine.git?ref=nixos-wayland&submodules=1#default"
```

## 直接接入 `/etc/nixos/flake.nix`

```nix
inputs = {
  foundation-sunshine.url = "git+https://github.com/purilin/foundation-sunshine.git?ref=nixos-wayland&submodules=1";
};
```

```nix
{ inputs, ... }:
{
  imports = [ inputs.foundation-sunshine.nixosModules.default ];
  nixpkgs.overlays = [ inputs.foundation-sunshine.overlays.default ];

  services.foundation-sunshine = {
    enable = true;
    autoStart = true;
    capSysAdmin = false; # Umbriel wlroots/portal 抓屏默认 false；需要 KMS 时再改 true
    openFirewall = true;
    openWebUI = false;   # 默认仅本机访问 https://localhost:47990
    users = [ "purilin" ];
  };
}
```

> 首次启用 `systemd.user` 服务并 `nixos-rebuild switch` 后，注销重新登录一次即可随 Umbriel 的 `graphical-session.target` 自动拉起，浏览器访问 `https://localhost:47990`。
