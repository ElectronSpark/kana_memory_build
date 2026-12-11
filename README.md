# kana_memory_build — KanaMemory 完整版集成构建仓库

**中文** · [English](README.en.md)

本仓库（[`ElectronSpark/kana_memory_build`](https://github.com/ElectronSpark/kana_memory_build)）是 **KanaMemory** 的顶层公开集成构建封装仓（Wrapper），通过 Git Submodules 组合以下两个上游开源仓库，在不修改应用引擎源码的前提下，一键组装内置完整核心教学内容库的运行时资源、`.kmlib` 离线内容包、桌面端预览以及完整版 Android APK：

1. **应用引擎代码仓（MIT）**：[`ElectronSpark/Kana_memory`](https://github.com/ElectronSpark/Kana_memory)（子模块路径：`Kana_memory/`）
2. **核心学习内容与六册教材仓（CC BY-SA 4.0 + 开源媒体聚合）**：[`ElectronSpark/kana_memory_corelib`](https://github.com/ElectronSpark/kana_memory_corelib)（子模块路径：`kana_memory_corelib/`）

---

## 环境要求

- **`.kmlib` 组装与校验**：Python **3.13.16**（安装 `Kana_memory/environment/windows-py313.lock.txt` 锁定依赖）
- **完整版 Android APK 构建**：Windows x86-64 + Python **3.13.16** + Briefcase `0.4.5`（详细锁定环境见 [`Kana_memory/docs/build-environment.txt`](https://github.com/ElectronSpark/Kana_memory/blob/main/docs/build-environment.txt)）

---

## 快速开始

### 1. 克隆仓库（含子模块）

```bash
git clone --recurse-submodules https://github.com/ElectronSpark/kana_memory_build.git
cd kana_memory_build
```

若已普通克隆，可补拉子模块：

```bash
git submodule update --init --recursive
```

### 2. 安装锁定依赖（Windows PowerShell）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r Kana_memory\environment\windows-py313.lock.txt
```

（也可以在下一步直接加 `-SetupVenv` 由 `build_android.ps1` 自动初始化 `.venv`。）

### 3. 组装完整内容资源、校验兼容性并生成 `.kmlib` 内容包

```powershell
.\.venv\Scripts\python.exe -X utf8 build.py verify
```

执行完成后：
- `build/resources/`：生成已盖好 `bundled_library.json` 版本印章的完整运行时 `ContentRoot`（含 `content.sqlite3`、`teaching_content.sqlite3`、4 个注音/译文/审校副库、`card_quote_readings.json`、`learning_material_review.json`、`media/`、`glyph_origins/`、`source_bundles/` 与合并版 `NOTICE.txt`）；
- `dist/`：输出完整分发所需文件：
  - `KanaMemory-<version>.<edition>-core.kmlib` 与 `.sha256.txt`
  - `NOTICE.txt`（全部上游署名、变更说明与许可证全文）
  - `chinese-audio-cantonese-ekho-source.zip` 与 `.sha256.txt`（`media/` 中 111 个 `GPL-2.0-only` Ekho 粤语单字音频的完整对应源码包）
- 自动执行引擎深校验：`validate_pack(..., deep=True)`、`bundled_stamp()`、`validate_library_pack()`、词库与音频政策校验、非开源来源清零复查，以及 `NOTICE.txt` / GPL 源码包一致性核对。

### 4. 构建并审计内置完整内容库的 Android APK（Windows PowerShell）

通过 `Kana_memory` 原生支持的外部 `-IdentityFile` 与 `-ContentRoot` 覆盖机制构建（完全不改动 `Kana_memory` 子模块源码）：

```powershell
.\build_android.ps1 -Stage all -ToolchainRoot C:\km_full
```

- 首次构建会自动按序执行 `prepare → create → build → package`；已有生成工程时自动增量执行 `prepare → build → package`。
- 默认使用 [`config/build_identity.json`](./config/build_identity.json)（包名 `org.kanamemory.full.kanamemory`，应用名 `KanaMemory`），与 Demo 版包名（`org.example.demo.kanamemory`）隔离并可并存安装；也可通过 `-IdentityFile <path>` 传入自定义构建身份 JSON。
- 打包完成后自动执行 `verify_distribution_apk.py` 字节码/资源完整性审计、`zipalign -c -P 16 4` 16KB 页对齐检查与 `apksigner verify --print-certs` 签名校验（如需跳过可传 `-SkipAudit`），并将 APK 与 `.sha256.txt` 输出至 `dist/`。
- 如需在桌面端以完整内容库预览运行：

```powershell
.\build_android.ps1 -Stage desktop -ToolchainRoot C:\km_full
```

---

## 目录说明

| 路径 | 说明 |
|---|---|
| `Kana_memory/` | 应用引擎子模块（MIT） |
| `kana_memory_corelib/` | 核心学习内容、词典、注音、媒体与六册教材子模块（CC BY-SA 4.0 + 开源组件聚合） |
| `config/build_identity.json` | 公开完整版默认构建身份（`org.kanamemory.full.kanamemory`） |
| `config/release.json` | 默认核心内容库版本号（`library_version`）与 `edition` |
| `build.py` | 跨平台内容还原、`.kmlib` 打包、深校验（`verify`）与仓库自检（`check-repo`）入口 |
| `build_android.ps1` | Windows 端一站式 Android APK 构建、审计与桌面预览脚本 |
| `tests/test_wrapper.py` | 封装脚本、配置与隐私卫生自测 |
| `.github/workflows/` | CI 自动校验/打包 `.kmlib` 与按需手动构建 Android APK 工作流 |

---

## 许可证与再分发义务

- 本仓库自身的封装构建脚本与配置（`build.py`、`build_android.ps1`、`config/`、`tests/`、`.github/`）采用 **MIT License**（见 [`LICENSE`](./LICENSE)）。
- 组合构建产出的完整内容包（`.kmlib`）与内置完整内容库的 APK 同时包含 `Kana_memory`（MIT）与 `kana_memory_corelib`（`CC BY-SA 4.0` 及各独立开源许可资产，含 111 个 `GPL-2.0-only` Ekho 粤语单字音频）。
- **再分发构建产物时必须满足**：
  1. 保留完整 `NOTICE.txt`（已自动打入 APK / `.kmlib` 并同步输出至 `dist/NOTICE.txt`）；
  2. 随附 `dist/chinese-audio-cantonese-ekho-source.zip`（对应 GPL-2.0 粤语音频源码包）；
  3. 遵守 `CC BY-SA 4.0` 与 `GPL-2.0-only` 对应组件的署名与相同方式共享条款。
