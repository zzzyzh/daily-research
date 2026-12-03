---
name: daily-research-sources
description: 为 Daily Research 接入论文来源、修复来源解析，或调整 Zotero 匹配与每日归档。用于会改变某日收录哪些论文、来源标签或推荐依据的代码改动。
---

# 扩展论文来源与推荐

以下路径均相对于仓库根目录。

- **来源适配。** 在 `daily_paper/sources.py` 沿用 `fetch_hf(day, s)` 的返回形式 `(papers, report)`。每条候选给出标题、实际来源标识及可用的摘要、链接和文献标识。arXiv ID 先去版本号。区分来源的时间语义，HF 按指定日期收录，arXiv 按 UTC 投稿窗口检索，Scholar 由本地提醒文件导入。新增入口时，在报告中说明取数范围、数量及实际截断情况。
- **注册入口。** 核对 `daily_paper/config.py` 的来源校验、`daily_paper/service.py` 的来源名称与分派，以及 `daily_paper/static/app.js` 中的设置、筛选和侧栏统计。有独立来源视图时更新 `daily_paper/static/index.html`。需要在 Markdown 中展示名称或专属链接时，同时核对 `daily_paper/markdown_export.py` 的来源映射。适配器抛出的异常交给同步编排按来源记录，其余来源继续运行。
- **按日入库。** 将本次来源交给 `store.ingest(day, papers)`。同一篇论文跨日共享元数据、已读与收藏状态。`daily` 表保存它在指定日期的来源、分数与依据。读历史页、生成当日清单时使用 `store.papers_for(day)`。重跑同一天应合并重复记录。
- **调整推荐。** Zotero 主库与 WAL 通过 `library.read_local` 的临时快照读取，所选集合通过 `select_corpus` 展开子集合。`ranking.rank` 的 `score` 和 `evidence` 供列表、阈值、领域标签和模型解读使用。保留匹配文献的真实 key，AI 相关分单独展示。

在仓库根目录按改动选跑 `.venv/bin/python -m pytest -q tests/test_pipeline.py -k 'dedup or partial_failure or arxiv or scholar'` 或 `.venv/bin/python -m pytest -q tests/test_history.py`。验证新来源时可让同一论文第一天来自两个来源、次日只来自其中一个，检查两天的来源列表与收藏状态。
