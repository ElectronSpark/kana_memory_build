# 三仓干净构建

面向 x86_64 Linux 和一次性 GKE 构建。宿主需要 Python 3.12 及以上、Git、已获准访问隔离区的 kubectl 和读取三仓对象的权限。云端使用固定摘要的公开 Temurin 17 JDK 镜像，计算容器禁止网络进出。从宿主重新下载所有公开依赖，无需本机 Android SDK、Gradle、Briefcase、已生成教材或用户资料。

## 输入与结果

- 从干净的 builder 提交读取 west.yml 中的 app 和 corelib 提交。脚本从 Git 对象库读取白名单内的普通文件，即使工作目录有本地修改也不会把它们带入。使用前先确认提交与目标版本。corelib 的 reference-only/learning.json 仅为防止历史材料混入而读取，原件不在构建输入中。
- 使用公开的 Google Maven、Maven Central、PyPI、Android SDK、Gradle、Astral Python 和固定提交的 BeeWare 模板。锁文件在本目录，依据公开下载的原始字节核对 SHA-256。每次必须是全新目录，不读取以前的下载、用户 Gradle 目录、构建继承层或 Git 历史。
- 编译区只接收三份源码包及一份公开下载归档。云端校验后安装工具，现场运行 build.py verify，按正式库的开放音频规则重建数据库、内容包和索引，渲染 Android 工程，运行 Gradle 离线调试编译。Windows 的宿主锁仅用于检查应用声明。Linux 不使用 Windows 版工具或二进制。
- 复核 APK 签名、ZIP 对齐、布局、身份、原生入口、完整文件清单、时区和学习日。再按 release_checks.check_pair 核实 APK 与内容包中的两库、版本、题库与路由索引。每个结果的字节摘要在云端和下载后各核对一次。
- 结果位于本轮目录的 result 下，另有时间线 timeline.jsonl、构建日志 build.log、提交 commits.json、输入摘要 hashes.json 和申请清单 job.json。验证报告含构建时临时路径，仅用于追溯。调试私钥只存在于临时卷，不适用于覆盖安装或发行。

## 一次性 GKE 运行

从 builder 根目录执行。将下方变量设为目标上下文、已配置双向隔离的空命名空间、含 app 和 corelib 的父目录、全新的仓外输出路径以及本次唯一的 km- 开头工作名。上下文和命名空间需要先经用户授权。kubectl 仅在本地使用，无需将任何云凭据装入 Pod。

```powershell
python -I -B -X utf8 clean/test_inputs.py
python -I -B -X utf8 clean/gke.py $run --siblings $sourceRoot --context $context --namespace $namespace --name $jobName --execute
```

若省略 --execute，只下载、校验、打包并做服务器准入预检。执行时另用新目录，禁止复用预检输入。每次启动都要使用独立工作名。单次最多 1 个 Job、1 个 Pod、3 vCPU、10 GiB 内存、10 GiB 临时存储，1710 秒截止，失败不自动重试。为系统进程保留余量并使用 Autopilot 的延长运行保护，仍可能因更高优先级工作而中断。不申请抢占优先级。代码没有计费权限，无法强制金额上限。启动前须核预算及已有资源。

构建期间保持宿主及 kubectl 连接，断线不要重提。先按原工作名核对 UID、状态与原回件。正常路径在收件后按 UID 检查并删除原 Job，失败也只回收本次资源。宿主退出后仍有 Job 截止与 TTL 兜底，须回查实际状态。本地归档、原始下载和验证目录只作本轮临时输入，应在确认结果和证据已保留后清理。没有发布、设备、看板或常驻调度操作。

## 各环节单独检查

使用 export.py 输出三仓，public_inputs.py 对同一新建目录下载和打包公开输入。两条命令均以 Python 隔离模式运行。将四份 tgz 解到全新 Linux 目录后，从该目录运行 bash src/builder/clean/clean.sh。须有对应 JDK 17、bash、tar、gzip、sha256sum 和标准 Linux 用户空间。切勿在源码根目录或共享用户目录执行。

更新 Android 或 Python 版本时需同时复查应用配置、模板、依赖锁、入口参数和挂接的校验器。锁内原始链接和摘要不应自动追随最新版本。只允许重新下载并验证公开制品，不能从 Gradle 的模块缓存复制二进制或索引。测试渲染可用 test_stage_android.py 的独立合成资源入口，不代替真实验包。
