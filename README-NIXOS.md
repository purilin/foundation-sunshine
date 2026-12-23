# Foundation Sunshine — NixOS + Umbriel (Wayland) + NVIDIA

本分支（`nixos-wayland`）基于社区 Linux 移植分支 `QiE2035/foundation-sunshine` (`linux-migration`, `16a99c5`)，补充了 NixOS Flake、NixOS 系统模块、原生 GTK4/Libadwaita 控制面板与 Linux 兼容性补丁。

## 已包含的修复与特性

1. **纯净 Flake 接入（零 `?submodules=1`、零手工 `npmDepsHash`）**：
   - 将 Linux 构建所需的 10 个子模块固定为 `flake.nix` 的 `inputs` 并在 `postUnpack` 注入，消费者直接写 `github:purilin/foundation-sunshine/nixos-wayland` 即可。
   - `nix/ui.nix` 使用 `pkgs.importNpmLock` + `importNpmLock.buildNodeModules` 直接从补齐 `resolved`/`integrity` 的 `nix/ui-package-lock.json` 解析前端依赖，**无需手工算 Hash**。
2. **原生 Linux / Wayland 控制面板 (`nix/panel/` + `nix/panel.nix`)**：
   - 仿照 Foundation Panel 布局，使用 **GTK4 + Libadwaita** 原生重制（无 WebKitGTK/NVIDIA DMABUF 黑屏坑，自动跟随系统深浅色），默认随模块自动安装（`enablePanel = true`），自带 `Foundation Sunshine 控制面板` `.desktop` 入口与图标。
   - **Umbriel 原生虚拟显示器（替代 Windows VDD）**：集成 `umbriel output-create` / `output-destroy` / `outputs --json` / `msg output-enable|disable`，支持一键创建预设/自定义分辨率虚拟屏、实时启停与设为 Sunshine 目标显示器。
   - **应用列表完整 CRUD + 按次虚拟屏**：支持新增、编辑、删除串流应用，并提供一键开关，自动写入 `prep-cmd` 在串流开始时按客户端分辨率创建虚拟屏、断开后自动销毁。
   - **NVENC / HEVC / AV1 / 虚拟麦控制**：直接切换 `nvenc_preset`（P1–P7）、`hevc_mode`、`av1_mode`、`audio_sink` 与 `microphone_redirect_backend`（PipeWire 虚拟麦）。
   - **系统密钥环自动登录**：通过 `libsecret` 安全保存与清除 Sunshine 管理凭据，下次打开自动登录；同时支持服务启停/重启、Moonlight PIN 配对、实时 `journalctl` 日志过滤与一键跳转完整 WebUI。
   - Windows 专属组件（Vulkan HDR Bridge、RTSS/MAT、USB/IP）明确以「Windows 专属」占位展示。
3. **WebUI 不可用状态占位（零无效轮询）**：`nix/patches/webui-linux-unavailable.patch`
   - 在 `WebShell.vue` 中向 Linux 侧边栏开放「HDR」「基地虚拟显示器」入口。
   - 在 `Display.vue` 中改用 `v-if="platform === 'windows'"` + `v-else` 静态占位横幅，避免挂载 Windows 组件触发 `/api/vdd/status` 与 `/api/vulkan-hdr-bridge` 报错。
   - 在 `DisplayAdvanced.vue` 中屏蔽 Linux 下无意义的 `MatLiveSettings`（每 3s 轮询 `/api/mat/status`）与 `NvidiaVsyncCard` 监听器。
4. **NixOS C++ 兼容性补丁**：
   - `nix/patches/linux-path-lookup.patch`：修复 `wlr_randr.cpp` 与 `compositor_output.cpp` 硬编码 `/usr/bin` 导致 NixOS 上永远检测不到合成器工具的问题（并在包装器 PATH 中内置 `wlr-randr`）。
   - `nix/patches/cuda-cstdint.patch`：为 `cuda.cu` 补齐 `<cstdint>` 头文件（GCC 13/14 兼容），并在 `nix/package.nix` 中兼容系统 Boost 下的 `Boost::asio`/`Boost::beast` header-only 目标。
5. **NixOS + Umbriel + NVIDIA 模块 (`nix/module.nix`)**：
   - 通过 `overlays.default` 复用宿主 `nixpkgs`，避免双份闭包。
   - 使用 `autoAddDriverRunpath` 将 `/run/opengl-driver/lib` 写入 ELF `DT_RUNPATH`（兼容 `AT_SECURE=1` 且不污染子进程 `LD_LIBRARY_PATH`）。
   - `capSysAdmin` 默认为 `false`（Umbriel 走 `wlr` / `xdg-desktop-portal-umbriel` 抓屏无需 root 权限，避免 Steam/PipeWire 异常；若需 KMS 抓屏可设为 `true`，wrapper 自动指向真实 ELF `.sunshine-wrapped`）。
   - 自动启用 `services.avahi`（Moonlight mDNS 发现）、`hardware.uinput.enable` 与 `uhid` 规则，并检查 `services.sunshine` 端口冲突。

## 直接试构建

```bash
# 构建主程序（含 CUDA/NVENC）
nix build github:purilin/foundation-sunshine/nixos-wayland

# 单独试跑原生控制面板
nix run github:purilin/foundation-sunshine/nixos-wayland#foundation-sunshine-panel
```

## 直接接入 `/etc/nixos/flake.nix`

```nix
inputs = {
  foundation-sunshine.url = "github:purilin/foundation-sunshine/nixos-wayland";
};
```

```nix
{ inputs, ... }:
{
  imports = [ inputs.foundation-sunshine.nixosModules.default ];
  nixpkgs.overlays = [ inputs.foundation-sunshine.overlays.default ];

  services.foundation-sunshine = {
    enable = true;
    enablePanel = true;  # 默认 true，自动安装原生 GTK4 控制面板与 .desktop 入口
    autoStart = true;
    capSysAdmin = false; # Umbriel wlroots/portal 抓屏默认 false；需要 KMS 时再改 true
    openFirewall = true;
    openWebUI = false;   # 默认仅本机访问 https://localhost:47990
    users = [ "purilin" ];
  };
}
```

> 首次启用 `systemd.user` 服务并 `nixos-rebuild switch` 后，注销重新登录一次即可随 Umbriel 的 `graphical-session.target` 自动拉起；在应用启动器中搜索 **Foundation Sunshine 控制面板**（或浏览器访问 `https://localhost:47990`）即可打开管理界面。
