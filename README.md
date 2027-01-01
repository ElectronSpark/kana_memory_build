# KanaMemory 联合构建

把 `app` 和 `corelib` 的指定版本组合起来，做验证和打包。三个仓库需放在同一个目录下，版本由 [west.yml](west.yml) 锁定。

| 要做的事 | 从这里开始 |
|---|---|
| 检查三个仓库 | `python -B -X utf8 verify.py`，说明见 [AGENTS.md](AGENTS.md) |
| 生成内容包或 Android 调试包 | [构建手册](BUILD.md) · [English guide](docs/README.en.md) |
| 参与开发 | [工作流](WORKFLOW.md) |
| 了解设计与验收 | [文档目录](docs/README.md) |
