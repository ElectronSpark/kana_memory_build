# 在原生 Windows 上构建调试版

[三仓从零构建与 GKE 一次性入口](clean/README.md)只读取指定 Git 提交及本轮重新下载的公开依赖，在隔离环境内重建内容和调试 APK。

[项目入口](README.md) · [来源与环境](docs/01-来源与重建.md) · [验收](docs/04-验证与验收.md)

从 builder 根目录运行 PowerShell。构建无需个人数据、签名材料或历史工作目录。每步失败即停，先看该步错误和输出位置。

## 1　取得相匹配的三份源码

从本次选定的三仓定稿源码或可信下载位置开始，在空目录分别检出 builder、app、corelib。先定 builder，再按其 [west.yml](west.yml) 的 revision 选择另外两仓。已有同级检出可直接核对。脚本不会代为拉取、更新或清理检出。

```powershell
git rev-parse HEAD
git -C ../app rev-parse HEAD
git -C ../corelib rev-parse HEAD
Get-Content -Raw ./west.yml
git status --short
git -C ../app status --short
git -C ../corelib status --short
```

候选要求各自来源、提交和真实输入匹配。只核路径或状态不足以说明全部依赖已锁定。不要将开发中的改动带进正式候选。

## 2　准备环境

需要 Git、PowerShell（系统自带的 5.1 或 7 都可以）、可用的引导 Python、pip 和首次公共依赖下载权限。示例在源码父目录之外自动计算构建根。环境只准备一份，各任务共用。打包只在主文件夹做，用完运行 `workspace.py tidy` 清理旧输出，要留的安装包按 [工作流](WORKFLOW.md)的“文件放哪里”保存。已具备同版锁定环境时可直接指定仓外解释器。

Windows 默认禁止运行脚本文件，所以下面第一行先放行。它只对当前 PowerShell 进程有效，关掉就失效，不改系统设置。第 4、5 节的 `.ps1` 也一样，每个新进程都要先运行这一行。不要改用 `CurrentUser` 或 `LocalMachine` 范围。

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
$workspace = Split-Path -Parent (Get-Location).Path
$env:KM_BUILD_ROOT = Join-Path (Split-Path -Parent $workspace) 'KanaMemory-Build'
& ..\app\environment\bootstrap_windows.ps1
$py = Join-Path $env:KM_BUILD_ROOT '.venv\Scripts\python.exe'
& $py -B -X utf8 ..\app\tools\build_environment.py --host
& $py -I -B -X utf8 .\build.py check-repo
```

引导在专用根准备 uv、CPython、虚拟环境和缓存，按 [Windows 锁](../app/environment/windows-py313.lock.txt) 安装。check-repo 核封装语法、默认配置、身份和指定文件中的本机信息，不能证明内容包或安装包已验。

## 3　生成资源或深验

```powershell
& $py -I -B -X utf8 .\build.py verify
```

只需资源和内容包时将 verify 换成 prepare。两者各自生成一批，不用于只读检查已有成品。默认 run-* 下 resources 存运行资源，dist 存核心包、摘要、NOTICE 与对应源码。读回本次报告中的实际路径，保留整批附件。

verify 成功返回 VERIFIED，范围限本次离线核心。核对教学库、印章、归档、词库、字形、来源政策、附件和 metadata_check。来源规则见 [参考区](../corelib/reference-only/README.md) 与 [素材署名](../corelib/references/teaching-attribution.md)。字形可选重绘另需清单列出的 SVG、Node 与 sharp，只写独立目录。

如需覆盖配置，Python 用 --library-version、--edition，PowerShell 用 -LibraryVersion、-Edition。省略版次取配置，显式值必须为正整数。示例二选一，各自另起一次组装。

```powershell
& $py -I -B -X utf8 .\build.py prepare --edition 2
& .\build_android.ps1 -Python $py -Stage prepare -Edition 2
```

## 4　常规 Android 构建

```powershell
& .\build_android.ps1 -Python $py -Stage all
```

默认阶段为 prepare。all 会再次组装并完成创建、编译、打包及审计。按需使用 [其他阶段](docs/03-平台与模式.md)。工具根需满足入口的短路径限制。核本轮 dist 中的 .debug.apk、审核报告及 SHA-256。不得将第 3 步的深验直接附给重组后的新件。此路径没有正式签名、安装或发布动作。

## 5　可选的本地缓存路径

已有完整公开缓存时，可直接消费本次 verify 报告。先在独立的 local-android 下准备 t、gradle 与 wheels。下面假定该目录只存此次所需依赖，未生成应用或报告。

- t/briefcase/tools 下准备 java17 和 android_sdk，t/briefcase/templates 下提供完整的固定模板 Git 缓存。
- t/gradle/caches/modules-2 下准备公共依赖及元数据。gradle 下放声明版本的 Gradle，wheels 放 [运行锁](../app/environment/android-runtime.lock.txt) 所列全部 wheel。不要带入用户配置、初始化脚本、已有工程、密钥或任务缓存。

```powershell
$run = Join-Path $env:KM_BUILD_ROOT 'local-android'
$report = Join-Path $run 'verify.json'
if (Test-Path -LiteralPath $report) { throw '请选择全新的工作目录' }
& $py -I -B -X utf8 .\build.py verify | Out-File $report -Encoding utf8
if ($LASTEXITCODE) { throw '核心校验失败' }
$inputs = @{
    VerifiedReport = $report
    Python = $py
    ToolchainRoot = "$run\t"
    Gradle = "$run\gradle\gradle-9.5.0\bin\gradle.bat"
    Wheelhouse = "$run\wheels"
}
& .\assemble_cached.ps1 @inputs
```

该入口核报告与实物、应用身份和空输出条件，使用本地 wheel，Gradle 离线重编，核包内资源、代码、时区、对齐和签名。检查报告所指的 dist_out。宿主检查不替代设备验收。失败按 [恢复说明](docs/06-升级与恢复.md) 保留当前批次，勿拿邻区文件补齐。
