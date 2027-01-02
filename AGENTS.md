# KanaMemory builder

把 `app` 和 `corelib` 的指定版本组合起来，做验证和打包。三个仓库必须同级放置。

## 开始前

1. 以用户当前的指令和 `main` 为准。文档里的旧状态描述不代表现状。
2. 先读 `WORKFLOW.md` 的“当前阶段”，按它开工。任务在 `workspace.py new` 建的工作区里做，一次只做一件事。
3. 普通任务实现后，启动一个没参与过的子会话（subagent）复核，做法见 `WORKFLOW.md`。留言、汇报和提交都要署名，例如 `From: Codex - 实现 #38`。
4. 不要自己找活干，没有明确的任务就先问用户。
5. 每次回复用户，结尾都按 `WORKFLOW.md` 的“随时告诉用户下一步”写，只给一件事。用户说“推进”时，按“自动推进”一节做。

## 命令

```powershell
$py = 'E:\KanaMemory-Build\.venv\Scripts\python.exe'   # 缺少，或上次准备没有成功时，按 BUILD.md 第 2 步重跑，不用先删除
& $py -B -X utf8 verify.py                  # 日常：结构检查和三仓测试，Windows 约 6 分钟，Linux 约 3 分钟
& $py -B -X utf8 verify.py --full           # 另外组装内容包并深度校验
& $py -B -X utf8 verify.py --release        # 发布候选：再要求三仓干净且与 west.yml 一致
```

Linux（云端 agent）用下面的环境，只能跑检查，不能打包。`--full` 的输出写到 `KM_BUILD_ROOT`，它必须在三仓的父目录之外，也不能在任何 Git 仓库里。不设时用父目录旁的 `KanaMemory-Build`。

```bash
export KM_BUILD_ROOT=/tmp/km-build
python3.13 -m venv ../km-venv
../km-venv/bin/python -m pip install -r config/verify-linux.txt
TOGA_BACKEND=toga_dummy ../km-venv/bin/python -B -X utf8 verify.py
```

打包步骤见 `BUILD.md`。`verify.py` 不生成 APK，也不签名、装机或发布。

## 文件地图

| 文件 | 用途 |
|---|---|
| `west.yml` | 锁定 `app` 和 `corelib` 的提交，是组合版本的唯一依据 |
| `verify.py`、`config/verify-baseline.json` | 三仓统一检查，以及测试数量下限 |
| `workspace.py` | 创建、列出和清理任务工作区，清理先进回收区，7 天后才删 |
| `build.py` | `prepare` 组装内容包，`verify` 组装并深度校验，`check-repo` 查本仓配置和隐私信息 |
| `build_android.ps1` | 组装并打包 APK。它不运行 `build.py verify` |
| `assemble_cached.ps1` | 用已有的校验报告和本地缓存离线打包 |
| `clean/` | 在 Linux/GKE 上从零构建 |
| `config/release.json`、`build_identity.json` | 内容版本和应用身份 |
| `WORKFLOW.md` | 任务流程和复核规则，三仓共用 |

## 规则

- 更新 `west.yml` 前，先让两仓的提交通过检查，并确认提交已进入各自的 `main`。同时提交测试数量下限的变化。
- 测试数量下限只许升，不许降。例外只按 `WORKFLOW.md` 的“合并”一节处理。
- 所有文件只放 `WORKFLOW.md` 的“文件放哪里”规定的三处。构建输出只放在 `KM_BUILD_ROOT` 下，每次构建用新目录，用完运行 `workspace.py tidy`。
- 一个版本号只对应一组源码提交。内容有变就换新的构建号。
- 某份报告只能证明它检查过的那一份产物，不能用来证明重新打包后的文件。
- 检查失败时停下来看日志，不要用别的目录里的文件补齐。

## 旧历史

重启前的代码、编排系统和看板登记都在分支 `archive/main-before-restart` 和 `archive/main-20261230`。只用来查旧内容，不要从那里恢复工作流，也不要按其中的文件派工。

## 红区：由用户决定

- 签名、密钥、应用身份和 `application_id`。
- 装机、发布。
- 删除别人的工作区或分支，以及来历不明的文件。自己的工作区用 `workspace.py finish` 清理，不用问。

## 完成标准

`verify.py` 显示 PASS；说明改动、未验证的部分，以及使用的三仓提交。
