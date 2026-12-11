# kana_memory_build — Full-Content Integration Wrapper for KanaMemory

[中文](README.md) · **English**

This repository ([`ElectronSpark/kana_memory_build`](https://github.com/ElectronSpark/kana_memory_build)) is the top-level public integration wrapper for **KanaMemory**. Using Git submodules, it combines the two upstream open repositories to assemble runtime resources, offline `.kmlib` content packs, desktop previews, and full-content Android APKs without modifying the app engine source tree:

1. **Application Engine (MIT)**: [`ElectronSpark/Kana_memory`](https://github.com/ElectronSpark/Kana_memory) (`Kana_memory/`)
2. **Core Learning Content & 6-Volume Textbook (CC BY-SA 4.0 + open media)**: [`ElectronSpark/kana_memory_corelib`](https://github.com/ElectronSpark/kana_memory_corelib) (`kana_memory_corelib/`)

---

## Requirements

- **`.kmlib` assembly & verification**: Python **3.13.16** with `Kana_memory/environment/windows-py313.lock.txt`
- **Full-content Android APK build**: Windows x86-64, Python **3.13.16**, Briefcase `0.4.5` (see [`Kana_memory/docs/build-environment.txt`](https://github.com/ElectronSpark/Kana_memory/blob/main/docs/build-environment.txt))

---

## Quick Start

### 1. Clone with submodules

```bash
git clone --recurse-submodules https://github.com/ElectronSpark/kana_memory_build.git
cd kana_memory_build
```

### 2. Set up the locked Python environment (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r Kana_memory\environment\windows-py313.lock.txt
```

(Or pass `-SetupVenv` to `build_android.ps1`.)

### 3. Materialize runtime resources, build `.kmlib`, and verify compatibility

```powershell
.\.venv\Scripts\python.exe -X utf8 build.py verify
```

Outputs:
- `build/resources/`: materialized full `ContentRoot` with a matching `bundled_library.json` stamp (`content.sqlite3`, `teaching_content.sqlite3`, 4 annotation/translation SQLite databases, `card_quote_readings.json`, `learning_material_review.json`, `media/`, `glyph_origins/`, `source_bundles/`, and merged `NOTICE.txt`).
- `dist/`: redistribution bundle containing `KanaMemory-<version>.<edition>-core.kmlib`, `.sha256.txt`, `NOTICE.txt`, and `chinese-audio-cantonese-ekho-source.zip` (GPL-2.0 corresponding source for the 111 Ekho Cantonese audio recordings).

### 4. Build and audit the full-content Android APK (Windows PowerShell)

```powershell
.\build_android.ps1 -Stage all -ToolchainRoot C:\km_full
```

- Automatically runs `create` on a fresh toolchain directory, then `build` and `package`, followed by `verify_distribution_apk.py`, `zipalign -c -P 16 4`, and `apksigner verify --print-certs`.
- Uses [`config/build_identity.json`](./config/build_identity.json) (`org.kanamemory.full.kanamemory` / `KanaMemory`) by default so full builds install cleanly alongside the demo edition (`org.example.demo.kanamemory`). Pass `-IdentityFile <path>` to build with a custom identity file.
- Launch a desktop preview with the full content library via `.\build_android.ps1 -Stage desktop -ToolchainRoot C:\km_full`.

---

## Licensing & Redistribution

- Wrapper scripts and configs in this repository are licensed under the **MIT License** (see [`LICENSE`](./LICENSE)).
- Combined `.kmlib` packs and full-content APKs aggregate `Kana_memory` (MIT) with `kana_memory_corelib` (CC BY-SA 4.0 plus open-licensed media, including 111 GPL-2.0-only Ekho Cantonese audio files).
- When redistributing built artifacts, always retain `NOTICE.txt` and include `dist/chinese-audio-cantonese-ekho-source.zip`.
