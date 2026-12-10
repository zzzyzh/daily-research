# Architecture

## 分层

`library.py` 将 Zotero SQLite 或导出文件统一为带 `key/title/abstract/added/collections` 的文献条目。集合筛选在 `select_corpus` 完成，父集合会展开其后代。

`sources.py` 将 arXiv、HF、Scholar 转换为统一论文元数据。抓取错误由 `service.py` 按来源隔离；同一次同步的其他来源可以继续完成。

`store.py` 维护三个核心对象：

- `papers`：论文标识、元数据、跨日期共享的收藏和阅读状态。
- `daily`：日期与论文关联，以及该日的来源、本地分数和匹配依据。
- `runs`：一次同步的开始／结束时间、状态和来源报告。

`kv` 存储当前 Zotero 画像。所有数据默认位于项目 `data/`，通过 `DAILY_PAPER_DATA` 可以覆盖。

`ranking.py` 计算本地排序，不依赖网络模型接口。`llm.py` 对筛选后的少量候选补充中文解读，单独保存模型评分和依据。

`service.py` 负责串行同步、进度、调度与进程锁。FastAPI 的手动同步接口启动后台线程，因此请求立即返回，前端通过状态接口轮询进度。单个用户部署应只运行一个 Web worker。

## 去重与历史

规范化 arXiv ID 去除版本号；有 DOI 时可构造 DOI 标识；其他文献使用规范化标题生成稳定标识。同标题的不同来源条目合并，链接和标签合并，阅读状态不被同步覆盖。

每日来源、分数和匹配依据独立保留；昨天进入 HF 的论文不会因此被算作今天的 HF 收录。论文元数据与 AI 解读在论文层共享，因此后来修订的摘要或新模型解读也会出现在历史论文详情中；归档不是论文内容的不可变快照。收藏列表展示该论文最近一天的分数及依据。

## 归档检索与清理

`archive.py` 按 `daily.day` 检索：日期范围在 SQL 中过滤，ASCII 关键词先用 `LIKE` 粗筛，再在标题、摘要、作者、标签、论文 ID 和中文 AI 摘要中逐词确认。同一论文跨多天只返回一次，卡片使用范围内最近一天的分数与依据，并附出现过的归档日期。结果上限 2000 篇，超出时返回 `truncated`。

清理以日期 `before` 为界，删除更早的 `daily`、`runs`、按日期命名的 `kv` 记录（`workflow:`、`ideas:`、`ideas-checkpoint:`、`workflow_usage:`）与 `exports/` 中的同日文件；不再关联任何日期且未收藏、未标精读的论文一并删除。`paper_activity` 保留，阅读统计不受影响。清理与同步共用 `service.lock` 和 `sync.lock`，流程、Idea 或导入任务运行时返回 409。完成后执行 `VACUUM` 并重新载入完整流程状态。

`retention_days` 大于 0 时，调度线程按「含今天在内保留最近 N 天」计算截止日期，并在 `kv` 记录已应用的截止日期，因此每天最多运行一次，缩短天数当天即生效。

## 同步时间

归档日期由配置时区决定。arXiv API 的日期范围按 UTC 构造，HF 按接口 date 字段获取。手动历史同步使用当前 Zotero 画像生成历史日期的候选排序，不追溯过去的收藏库状态。

定时器只在 Web 服务运行时执行。一个日期已有任何同步尝试后不会无限自动重试；用户可通过页面重试失败日期。进程文件锁防止 CLI 与 Web 同时同步。

## 模型调用

默认不开启 AI，不需要密钥。开启后仅传递一篇候选及其最多三篇相邻文献的标题和摘要。OpenAI Chat Completions 请求无工具定义，论文正文被视为数据；响应通过 Pydantic 校验后持久化。

AI 评价与本地分数分别显示，不混合成含义不清的单一概率。模型不可用时本地排序结果仍可阅读，失败信息写入同步报告。

## 前端

前端无打包依赖。所有外部论文文本转义后渲染，链接只允许 HTTP(S)。URL hash 表示当前页面；日期、来源、搜索与排序由页面状态管理。FastAPI 同源托管静态资源，默认不开放 CORS。

## 扩展点

新增来源实现返回 `(papers, report)` 的适配器，并在配置、同步编排与前端来源名称表中注册。新增排序方式保留 `score/evidence` 输出合同。邮件自动拉取、多用户、Zotero 写回、全文分析不在当前实现内。


## Idea 与 Markdown

`ideas.py` 从当日推荐列表选择最多 16 篇有领域覆盖的材料，生成稳定 P 编号。两次真实模型请求分别承担候选生成与独立审阅。Pydantic 校验结构，引用校验限制来源编号，来源清单标注摘要级或题录级阅读。结构校验不等于科学事实或新颖性核验。

检查点位于 `kv` 的 `ideas-checkpoint:<day>`，完成记录位于 `ideas:<day>`。输入、模型或推理配置变化使缓存失效；失败不会替换上一份成功结果。`idea_routes.py` 在创建后台线程前保留任务锁，避免重复点击同时发起模型请求。

`markdown_export.py` 显式渲染允许的论文与 Idea 字段，不序列化设置或凭据。文件写入 `data/exports/<day>_papers.md` 和 `<day>_ideas.md`，通过同目录临时文件替换，日期参数必须是规范的 YYYY-MM-DD。GET 只下载已保存版本，不触发模型调用。

## 一键本地启动

`start.command` 调用 `scripts/launch.py`。启动器检查依赖、按已保存配置启动 cli2api、复用或后台启动 8787 网站，并通过 API 触发当天检索。启动进程有文件锁；正在进行的论文检索会复用。固定阅读地址为 `http://localhost:8787`，GitHub Actions 仅执行测试。


## 完整流程与用量

`workflow.py` 按论文检索、Idea、导出三个阶段串行执行，`workflow_routes.py` 对外提供 `/api/workflow`。阶段状态位于 `workflow:<day>`，页面轮询时读取真实状态，完整流程内不再并发发起独立的文献修改或 Idea 请求。失败可保留已完成阶段的结果与 Idea 检查点；重试重新检索后校验缓存输入。

`usage.py` 用上下文范围将 `llm.complete` 的调用归入唯一 run_id 和当前阶段，并将计数写入 SQLite。记录不包含提示词、密钥或响应正文。缺失 usage 的调用保持未知，缓存和推理 token 作为已有总量的细分项。

`focus_domains` 对命中领域的相关分进行一次 1.5 倍软加权，其他论文仍可进入推荐；`focus_notes` 和领域标签同时加入 Idea 选材与模型上下文，并参与缓存签名。


## 本地统计

统计接口从 SQLite 的论文、每日记录、Idea、完整流程用量和阅读活动中聚合数据。阅读／收藏的 false→true 变化在论文状态事务内记录 UTC 时间；展示时按用户时区转换，并按论文去重。同日取消后再次标记不会增加该日的独立论文活动量。

热力图的论文／Idea 数对应归档日期；token 和完整流程次数对应实际执行日期；阅读／收藏对应实际操作日期。连续活跃天数仅使用真实运行或阅读／收藏活动，避免把补跑的旧日期当成旧日使用记录。

## 批量导入 Zotero

`zotero.py` 通过本机 Connector 列出当前文献库的可写集合并逐篇调用 `saveItems`。请求只接收已归档论文 ID，题录从本地 SQLite 读取；不接受客户端提供的远程服务器地址或任意条目。浏览器请求经过应用的同源校验。

启动前以只读快照获取目标 `library_id` 下的文献，用 arXiv 标识（包括 Zotero 的 `archiveID`）、规范化 DOI 和标题检查重复。每次写入前检查所选集合仍在当前文献库内。用同一 Connector session 的 updateSession 将条目归到网页所选的集合，收到回执后才报告条目成功。目标确认失败的记录保留待核对状态，不能仅凭文献库中出现了同名论文就清除；需确认论文已在所选集合中。

`zotero:import` 在 `kv` 保存最近一次任务的逐篇状态，`zotero:uncertain` 保存已发出但未确认的写入。线程锁和 `zotero-import.lock` 防止重复启动。每次发出保存请求前持久化待核对记录；收到条目和目标确认后更新成功状态。超时、服务端错误或进程中断不会自动重发；下一次导入先检查文献库，仍未找到的未确认项需用户核对后显式允许重试。

`zotero_pdf.py` 下载公开 arXiv PDF，验证文件头后通过 Connector 的 saveAttachment 上传内容。其他来源交给 Zotero 的全文解析器查找。逐篇分开记录条目与附件的结果。

成功或已存在的论文更新 `daily.evidence.in_library`，分数与阅读状态保持不变；空闲时刷新本地 Zotero 画像。无需触发检索、Idea 生成或模型调用。只读快照与 Connector 保存分别负责读取和写入，Zotero 源数据库始终不由本应用直接写入。

## 精读与提醒事项

`papers.deep_read` 独立保存精读意向，启动时自动迁移旧数据库。`/api/papers?deep_read=true` 返回跨日期论文；批量标记在单事务内验证全部 ID 并更新，不影响收藏、已读或相关分。

`reminders.py` 把已有论文标题写入临时 UTF-8 文本，以参数数组调用已安装的 `Daily Research - Add Paper` 系统快捷指令，始终不拼接题名到 shell。快捷指令通过原生 Reminders 动作按「项目 / Paper」查找唯一未完成父任务，检查子任务标题，再只写入论文名称；创建后回读父项与列表，返回 created / existing 等明确状态。

`reminders:import` 和 `reminders:uncertain` 保存任务进度与未确认调用。成功回执、精读标记与待核对记录在同一 SQLite 事务持久化。线程锁及文件锁阻止重复任务，服务重启时恢复未完成状态。网页用同一批选择分别触发 Zotero 与提醒事项任务，两个任务各自显示结果。

`launch.py --page-only` 不启动 cli2api 或请求每日流程。新建服务通过进程变量 `DAILY_RESEARCH_DISABLE_SCHEDULER=1` 关闭调度线程，复用服务不改变其模式；手动完整流程 API 始终保留。`build_page_shortcut.py` 生成的运行路径在本机构建时确定，不把个人项目路径写入源码。
