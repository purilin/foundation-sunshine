# Foundation Sunshine — NixOS + Umbriel (Wayland) + NVIDIA

本分支（`nixos-wayland`）基于社区 Linux 移植分支 `QiE2035/foundation-sunshine` (`linux-migration`, `16a99c5`)，补充了 NixOS Flake、NixOS 系统模块、轻量 Chrome 独立窗口 WebUI 启动器与 Linux/NVIDIA 关键修复补丁。

## 已包含的修复与特性

1. **纯净 Flake 接入（零 `?submodules=1`、零手工 `npmDepsHash`）**：
   - 将 Linux 构建所需的 10 个子模块固定为 `flake.nix` 的 `inputs` 并在 `postUnpack` 注入，消费者直接写 `github:purilin/foundation-sunshine/nixos-wayland` 即可。
   - `nix/ui.nix` 使用 `pkgs.importNpmLock` + `importNpmLock.buildNodeModules` 直接从补齐 `resolved`/`integrity` 的 `nix/ui-package-lock.json` 解析前端依赖，**无需手工算 Hash**。
2. **轻量 Chrome 独立窗口 WebUI 启动器 (`nix/webui-launcher.nix`)**：
   - 默认随模块安装（`enableWebUILauncher = true`），提供 **Foundation Sunshine 控制台** `.desktop` 入口与图标，零 GTK/Python 额外闭包。
   - 点击自动确保 `foundation-sunshine.service` 已启动，并以 Chrome `--app=https://localhost:47990` 独立应用窗口打开（复用日常 Chrome Profile 的 Cookie 与 Foundation Sunshine 内置 30 天 Remember-Me 会话，勾一次「记住我」即可长期免登录）。
   - 右键应用图标支持一键「重启 Sunshine 服务」或「在默认浏览器中打开」。
3. **WebUI 不可用状态占位（零无效轮询）**：`nix/patches/webui-linux-unavailable.patch`
   - 在 `WebShell.vue` 中向 Linux 侧边栏开放「HDR」「基地虚拟显示器」入口。
   - 在 `Display.vue` 中改用 `v-if="platform === 'windows'"` + `v-else` 静态占位横幅，避免挂载 Windows 组件触发 `/api/vdd/status` 与 `/api/vulkan-hdr-bridge` 报错。
   - 在 `DisplayAdvanced.vue` 中屏蔽 Linux 下无意义的 `MatLiveSettings`（每 3s 轮询 `/api/mat/status`）与 `NvidiaVsyncCard` 监听器。
4. **NixOS + NVIDIA C++ 兼容性补丁**：
   - `nix/patches/nvenc-linux-version-check.patch`：修复上游 `nvenc_cuda.cpp` 误把 `NvEncodeAPIGetMaxSupportedVersion()` 返回的 `(major<<4)|minor` 当作 `NVENCAPI_VERSION` 比较导致 Linux NVENC 必败并退回花屏 `av1_vulkan` 的严重 Bug。
   - `nix/patches/linux-path-lookup.patch`：修复 `wlr_randr.cpp` 与 `compositor_output.cpp` 硬编码 `/usr/bin` 导致 NixOS 上永远检测不到合成器工具的问题。
   - `nix/patches/cuda-cstdint.patch`：为 `cuda.cu` 补齐 `<cstdint>` 头文件（GCC 13/14 兼容），并在 `nix/package.nix` 中兼容系统 Boost 下的 `Boost::asio`/`Boost::beast` header-only 目标。
5. **NixOS + Umbriel + NVIDIA 模块 (`nix/module.nix`)**：
   - 通过 `overlays.default` 复用宿主 `nixpkgs`，避免双份闭包。
   - 使用 `autoAddDriverRunpath` 将 `/run/opengl-driver/lib` 写入 ELF `DT_RUNPATH`（兼容 `AT_SECURE=1` 且不污染子进程 `LD_LIBRARY_PATH`）。
   - `capSysAdmin` 默认为 `true`（Umbriel 未暴露 `wlr-export-dmabuf`，需要 KMS 抓屏；wrapper 自动指向真实 ELF `.sunshine-wrapped`，同时在 systemd `path` 中暴露 `wlr-randr` 与 `xdg-utils`）。
   - 自动启用 `services.avahi`（Moonlight mDNS 发现）、`hardware.uinput.enable` 与 `uhid` 规则，并检查 `services.sunshine` 端口冲突。

## 直接试构建

```bash
# 构建主程序（含 CUDA/NVENC）
nix build github:purilin/foundation-sunshine/nixos-wayland

# 单独试跑 Chrome WebUI 独立窗口启动器
nix run github:purilin/foundation-sunshine/nixos-wayland#foundation-sunshine-webui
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
    enableWebUILauncher = true; # 默认 true，安装 Chrome 独立窗口 .desktop 入口
    autoStart = true;
    capSysAdmin = true;         # 默认 true，Umbriel 走 KMS 抓屏必需
    # cudaArchitectures = [ "89" ]; # 可选：填本机显卡 SM 架构（30系=86 / 40系=89 / 50系=120）大幅缩短编译时间
    openFirewall = true;
    openWebUI = false;          # 默认仅本机访问 https://localhost:47990
    users = [ "purilin" ];
  };
}
```

> 在应用启动器中搜索 **Foundation Sunshine 控制台** 即可直接以 Chrome 独立窗口打开；首次登录时勾选「记住我」即可持久化会话（服务重启不掉登录）。
