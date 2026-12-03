---
name: daily-research-local-ops
description: 维护或排查 Daily Research 的本地一键启动、后台服务复用、当日同步和 cli2api 模型连接。适用于启动流程、端口或相关运行配置的改动。
---

# 维护本机启动与同步

从仓库根目录查看 `start.command` 和 `scripts/launch.py`。启动器设置项目工作目录、准备 `.venv`、按设置检查模型网关，复用或启动 Web 服务，然后向 `/api/workflow` 提交状态接口给出的当天日期并打开浏览器，依次运行检索、Idea 和 Markdown 导出。`--no-open` 仅略过打开浏览器，仍会触发真实同步。只需检查页面是否在线时可读取状态，无需调用启动器。

- **确认服务身份。** 用户入口为 `http://localhost:8787`。用 `curl --noproxy '*' -fsS http://127.0.0.1:8787/api/status` 检查 `today`、`job`、`settings` 和 `profile`。端口已有监听者时先确认响应属于此应用。运行中的同步或提交时返回的 409 表示已有任务可复用。完整进度与 token 用量见 `workflow`、`/api/workflow`；独立检索见 `job` 与 `/api/history`。启动锁与同步锁分别防止重复启动和 CLI／Web 同时写同一批归档。
- **定位模型故障。** 本机预设是 `http://127.0.0.1:8003/v1` 和 `gpt-6.2-sol-high`。先用 `curl --noproxy '*' -fsS http://127.0.0.1:8003/v1/models` 对照模型 ID。启动脚本通过 `CLI2API_REPO` 定位 cli2api，默认使用同级仓库的构建产物。完整流程的 Idea 阶段需要模型；使用这一网关时应确保它已启动，逐篇 AI 摘要的开关不会关闭 Idea 阶段。自定义接口沿用用户设置。模型故障时论文抓取与本地排序仍可工作。
- **区分运行数据与源码。** 应用数据目录由 `daily_paper/config.py` 的 `DATA` 决定，默认是 `data/`，可由 `DAILY_PAPER_DATA` 覆盖。默认部署的配置、密钥、日志和数据库都留在被忽略的目录内。查启动故障时优先定位 `launcher.log` 或 `server.log`，对外转述时只摘取必要错误。网关脚本另行指定本项目的 `data/cli2api/` 和 `data/llm-workspace/`。

仅检查命令行参数可运行 `python3 scripts/launch.py --help`。验证完整启动时使用 `./start.command --no-open`，再观察服务身份、任务进度及最终来源报告。
