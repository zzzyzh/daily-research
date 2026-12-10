<div align="center">

# Daily Research

**基于 Zotero 研究兴趣的一键式每日科研工作台**

arXiv · Hugging Face Daily Papers · Google Scholar Alerts

[快速开始](#快速开始) · [推荐机制](#推荐机制) · [OpenAI 接口](#openai-兼容接口) · [项目结构](#项目结构) · [开发与测试](#开发与测试)

</div>

---

Daily Research 将论文发现、个性化推荐与每日阅读记录放在同一个本地页面。它读取你的 Zotero 收藏，用标题、摘要、标签和收藏时间建立研究画像，再从每日候选论文中找出相近研究。每条推荐都能展开查看对应的 Zotero 参考论文。

项目基于 [TideDra/zotero-arxiv-daily](https://github.com/TideDra/zotero-arxiv-daily) 的“文献相似度 + 最近收藏加权”思路扩展，新增本地数据库接入、多来源聚合、持久化归档、Web 工作台，以及可选的 OpenAI 兼容模型解读。原项目以邮件推送为主，本项目围绕本地阅读工作流组织。

## 功能

- **Zotero 个性化推荐**：只读读取本机数据库；支持全库或指定集合（含子集合）；支持 Zotero JSON、CSL JSON、Better BibTeX JSON、BibTeX 文件导入。
- **精读与待读任务**：跨日期保存精读清单，一键将论文名称加入 macOS 提醒事项「项目 / Paper」子任务。
- **批量导入 Zotero**：勾选论文后选择本机 Zotero 集合并保存 PDF 附件，按文献库检查重复，显示逐篇进度与结果；无需模型 API。
- **每日多来源聚合**：arXiv 分类与日期窗口检索，HF Daily Papers 按日抓取，Scholar 提醒邮件／导出文件导入。
- **逐篇领域标签**：每日推荐卡片标注大语言模型、多模态理解、具身 VLA／世界模型、图像生成、视频生成与鉴伪、视觉感知或医学影像；交叉研究最多显示两个标签。
- **可解释的推荐**：展示最近邻参考文献、共同关键词、排序方式与相关分；识别已在 Zotero 中的论文。
- **每日阅读页面**：日期切换、全文元数据搜索、来源筛选、相关性／日期／HF 热度／AI 评价排序。
- **阅读记录**：收藏、已读、隐藏已读、跨日期归档；重复同步保留阅读状态。
- **归档检索与清理**：按归档日期范围和关键词检索历史论文；可删除某日期之前的全部记录，或设置只保留最近 N 天，收藏和精读论文始终保留。页面地址会记住所选日期和检索条件，刷新后不丢失。
- **可选 AI 解读**：通过标准 OpenAI Chat Completions 接口生成中文摘要、相关性分析与单独的 AI 评价分。
- **从 Daily Research 提炼 Idea**：从当日推荐中选择最多 16 篇覆盖不同领域的论文，分「候选生成 → 独立审阅」两次模型调用，产出 3–5 个有来源与最小实验计划的研究提案。
- **一键 Markdown 导出**：完整论文记录保存为 `data/exports/YYYY-MM-DD_papers.md`，Idea 生成成功后自动保存为 `YYYY-MM-DD_ideas.md`。
- **可选本地语义模型**：在 TF-IDF 基础上使用 Sentence Transformers，文本编码在本机完成。
- **定时同步**：服务运行期间按时区每天执行；保留每次同步的来源状态、数量与错误。
- **本地数据持久化**：SQLite 存储；无前端构建步骤；默认只监听 `127.0.0.1`。

## 数据源说明

| 来源 | 接入方式 | 记录日期含义 | 准备工作 |
| --- | --- | --- | --- |
| arXiv | 官方 Atom API，按分类分页查询 | 指定日期及向前回溯窗口内的提交日期，UTC | 无需 API key |
| Hugging Face | `/api/daily_papers?date=YYYY-MM-DD` | 在 HF 当日 Daily Papers 页面收录的日期 | 无需 API key |
| Google Scholar | `.eml`、提醒 HTML、BibTeX、JSON | 导入到工作台时选择的归档日期 | 创建 Scholar Alerts，导出提醒邮件或文献 |

Google Scholar 提供邮件提醒，没有本项目可使用的官方批量 daily feed；[官方说明](https://scholar.google.com/intl/en/scholar/help.html#export)明确不提供批量记录访问。因此 Scholar 采用提醒导入，并提供按日期排序的检索入口。**未配置提醒文件时，Scholar 数量为 0，不会填充演示论文。**

arXiv 按提交日期查询，可能与网站公告日存在差异。默认回溯 2 天（包含所选日期及此前 2 个 UTC 日期），用于覆盖发布时间差；同一论文可能出现在连续几天的记录里，同一天内只展示一次。分页到达配置上限时，页面会显示截断提示。HF 当日页面在一天内仍可能更新，可手动再次同步。

## 快速开始

### 环境

- macOS 或 Linux，Python **3.9+**（建议 3.11 / 3.12）。
- 本机 Zotero 6/7 常见数据库结构，或导出的文献文件。
- 可访问 arXiv 和 Hugging Face 的网络。
- 接入 cli2api 时需要 Node.js 20+ 以及已配置好的 cli2api。

### 安装与启动

在项目目录运行：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m daily_paper serve
```

打开 **[http://127.0.0.1:8787](http://127.0.0.1:8787)**。

### 本机一键启动（推荐）

双击项目根目录的 **`start.command`**，或在项目目录执行：

```bash
./start.command
```

脚本会检查 Python 环境、按配置启动 cli2api、启动本地网站，并自动运行 **论文检索与推荐 → Idea 提取与独立审阅 → 两份 Markdown 导出**。网页显示真实阶段进度、完成／失败状态及本次模型 token 用量。已有服务和运行中的完整流程会直接复用；全部完成后无需再手动点 Idea 或导出按钮。

**固定阅读地址：[http://localhost:8787](http://localhost:8787)**。可以在 Chrome 中收藏，后续启动脚本后直接访问。网站在后台运行，脚本显示“阅读网站”后可以关闭启动终端。

只希望启动，不自动打开浏览器：

```bash
./start.command --no-open
```

Zotero 读取、模型网关和每日抓取都在本机运行，无需 GitHub Actions。仓库中的 Actions 仅运行代码测试。完整流程中的 Idea 阶段需要模型。使用本机 `http://127.0.0.1:8003/v1` 时，脚本会检查项目专用的 GPT-6.2 high 网关；使用其他 Base URL 时沿用用户配置。「启用 AI 解读」开关只控制逐篇论文摘要，不会关闭完整流程的 Idea 阶段。

网站日志保存在 `data/server.log`，模型启动日志在 `data/launcher.log`。这些本机运行文件不会进入 Git 提交。电脑重启后，再双击一次即可。

第一次使用：

1. 在「Zotero 文献库」点击「重新读取本机文献库」，或导入 `.json` / `.bib`。
2. 在「设置与同步」确认 Zotero 数据库路径、arXiv 分类、代理和推荐范围。
3. 点击「一键运行今日流程」，等待检索、Idea 提取及 Markdown 导出完成。
4. 在「每日推荐」查看候选，点标题展开摘要、参考文献和匹配依据；卡片中的「AI 相关性解读」可点击「展开完整解读／收起解读」。

默认数据库路径是 `~/Zotero/zotero.sqlite`。Zotero 运行时也可读取：程序复制数据库及 WAL 到临时目录，检查复制期间文件是否变化，再打开副本。原库和附件均不写入。

### 命令行

```bash
# 只刷新本机文献画像
.venv/bin/python -m daily_paper library

# 同步今天；单次执行完退出
.venv/bin/python -m daily_paper sync

# 补跑历史日期；不会伪造当日已经生成过的记录
.venv/bin/python -m daily_paper sync --date 2026-12-02

# 修改端口
.venv/bin/python -m daily_paper serve --port 8788
```

## OpenAI 兼容接口

所有模型请求使用：

```text
POST {base_url}/chat/completions
Authorization: Bearer {api_key}
```

请求采用标准 `model`、`messages`、`stream: false` 和可选 `reasoning_effort` 字段。Base URL 应包含 `/v1`，不要重复附加 `/chat/completions`。

在页面的「设置与同步 → OpenAI 兼容接口」设置：

| 配置 | 说明 | cli2api 示例 |
| --- | --- | --- |
| Base URL | OpenAI 兼容 API 根地址 | `http://127.0.0.1:8003/v1` |
| Model | 服务返回的模型 ID | `gpt-6.2-sol-high` |
| Reasoning effort | 推理级别；服务不支持时选“不传入” | `high` |
| API key | 服务所需的密钥 | 未开启鉴权的本机 cli2api 可留空 |
| 每天最多解读篇数 | 从达到推荐阈值的候选中选取前 N 篇 | `5` |

保存后点击「测试已保存的接口」，成功后启用 AI 解读并同步。程序缓存已完成的解读；候选摘要、匹配参考文献或模型变化时重新生成。

也可通过环境变量提供密钥：

```bash
export DAILY_PAPER_API_KEY='your-api-key'
.venv/bin/python -m daily_paper serve
```

环境变量优先于页面保存的密钥。页面保存到权限为 `0600` 的 `data/secrets.json`；状态接口不会返回密钥。对公网 OpenAI 兼容服务，使用其 Base URL、有效模型名和 API key；以服务实际支持的模型为准。

### 本机 cli2api + GPT 6.2 high

如果 `cli2api` 与本项目处于同一父目录：

```bash
./scripts/start-cli2api.sh
```

脚本为本项目创建独立服务，默认使用 `gpt-6.2-sol` + `high`，监听 `127.0.0.1:8003`。部署记录放在本项目 `data/cli2api/`，不修改其他已运行的 cli2api 部署。停止：

```bash
./scripts/stop-cli2api.sh
```

cli2api 不在相邻目录时：

```bash
export CLI2API_REPO='/absolute/path/to/cli2api'
./scripts/start-cli2api.sh
```

模型解读会把**候选论文的标题与摘要、最多 3 篇相近 Zotero 论文的标题与摘要**发送给所配置的模型服务。不会发送 Zotero 数据库文件、PDF、笔记或完整收藏列表。cli2api 是本机网关，模型计算仍由它所连接的后端完成。

## 本地研究统计

「研究统计」提供类似 GitHub contributions 的热力图，可切换 token、收录论文、阅读记录、收藏、Idea 和完整流程次数，并查看累计数量、活跃天数、连续使用天数及领域分布。支持按自然年、自然月或最近 90／180／365 天查看；当前年／月截至今天。

统计只读取和写入本机 SQLite。模型 token 按实际调用日期归集；收录论文和已保存 Idea 按归档日期统计；阅读／收藏活动按操作日期记录。卡片和图表会说明各自的统计口径。

阅读活动从启用此功能后的「标为已读」操作开始记录，历史已读状态保留在累计总量里，不会虚构过去的阅读日期。同一论文在一天内重复标记，只计入该日一次活动。

统计库、阅读记录、导出文件、模型用量和配置均位于 Git 忽略的 `data/` 目录。推送 GitHub 只包含源码和文档。

## 调研侧重与 Token 用量

在「设置与同步 → 研究方向」选择优先领域，默认是 **MLLM、Embod-VLA、Embod-WAM**。命中任一重点领域的本地相关分乘以 1.5，最高 100；推荐阈值仍作用于最终分数，其他领域不会被删除。清空全部领域表示不加权。「Idea 研究偏好」可填写更具体的问题、资源限制或方法偏好。

重点领域与研究备注会传给 Idea 的生成和审阅阶段。修改偏好会使相应 Idea 缓存失效；下一次完整流程会重新计算排序并提炼匹配新偏好的想法。

网页「每日流程」面板记录本次完整流程的输入、输出、总 token，以及论文阶段与 Idea 阶段的拆分。缓存输入与推理 token 是细分项，不重复加到总数。统计保存在本机 SQLite，刷新网页后仍可读取。

数值采用模型接口实际返回的 `usage`。若请求失败、中断或接口没有返回可用统计，会显示未报告的调用数；不会把未知消耗当作 0。完全复用 Idea 缓存时，该阶段不会发起模型请求。token 统计不等于费用账单。

Idea 失败时仍尝试导出已检索到的论文；面板会明确显示缺少哪一项，避免将部分成功显示成全部完成。服务重启时，上次未完成流程会标记为中断。

## 推荐机制

### 本地候选排序

输入文本由标题、摘要和标签组成，标题重复一次以增加权重。

1. **默认 TF-IDF**：英文停用词过滤、1–2 gram、sublinear TF，计算候选与库中文献的余弦相似度。
2. **可选 semantic**：80% 本地语义余弦相似度 + 20% TF-IDF 相似度。
3. 按 Zotero 收藏时间从新到旧排列，沿用上游权重：`w(i) ∝ 1 / (1 + log10(i + 1))`，`i` 从 0 开始。
4. 最终本地相关分：`100 × (0.55 × 最相近文献 + 0.30 × 前 5 篇平均 + 0.15 × 全库时间加权平均)`。
5. 重点关键词每命中一个加 2 分，最多加 8 分；命中排除关键词则置 0。
6. 推荐列表隐藏已在 Zotero 中的论文，按最低分和 Top K 筛选；「全部论文」可查看所有候选。

本地相关分是排序指标，**不是概率**。默认 TF-IDF 的 10 分阈值用于初步筛选；更高的阈值会缩小候选集合。不同模型的分数尺度不同，切换语义模型后应重新调整阈值。文献库越完整、摘要越充分，推荐依据越有用。

### 领域标签

卡片标题上方直接显示领域。标签结合标题／摘要关键词与相近 Zotero 文献的集合路径生成，最多显示两个领域；悬停可查看关键词或集合依据。标签用于快速浏览，可以存在跨学科归类误差。

### 模型相关性解读

AI 解读在本地排序后执行。它给出中文摘要、与最近邻参考文献的具体联系，以及单独的 0–100 AI 评价。页面可选择「按 AI 相关性」排序，已解读论文会按此评价排列，未解读论文随后按本地相关分排列。AI 评价不会覆盖本地分数，也不会声称已阅读全文。

### 启用本地语义模型

```bash
.venv/bin/python -m pip install -r requirements-semantic.txt
```

然后在设置中选择「本地语义模型」，默认模型为 `sentence-transformers/all-MiniLM-L6-v2`。首次运行需要下载模型到 `data/models/`；该可选模式依赖模型下载网络与 PyTorch 环境。核心安装默认使用 TF-IDF，可以直接运行。

模型下载使用 Hugging Face SDK 的网络环境；若需要代理，请在启动前设置 `HTTPS_PROXY`。页面的网络代理设置用于论文抓取及远程模型 HTTP 请求。

## 从每日论文提炼 Idea

进入网页左侧「研究 Idea」，选择日期，再点击「提炼当日 Idea」。模型沿用「设置与同步」中的 OpenAI 兼容接口。

流程借鉴 [ResearchGPT 2](https://github.com/Scodive/ResearchGPT) 的来源记录、研究设计、独立审阅和阶段保存，聚焦从已有每日推荐中发现研究机会：

1. 在当日 Top K 推荐内，选择最多 16 篇覆盖不同领域的论文，并固定来源编号 P01、P02 等。
2. 根据论文标题／摘要与相近 Zotero 收藏标题生成 3–5 个研究想法。
3. 通过第二次模型调用核对证据、竞争解释、简单基线、资源公平性和证伪条件，修订候选。
4. 校验字段和引用编号后保存结果，自动导出 Markdown。

每个 Idea 包含研究问题、核心假设、方法设想、逐篇来源依据、最小实验、评价指标、支持／推翻假设的判据、资源计划、风险、查新问题及审阅意见。优先级是模型给出的 1–5 级研究排序建议。

页面明确区分摘要级与题录级依据。收藏标题用于理解研究兴趣；程序不会因为收藏了一篇论文就把它视作已读全文。Idea 是尚未运行实验的提案，新颖性还需外部文献检索确认。当前功能不自动调用 Crossref、不生成完整论文或声称已经查新。

候选草案和审阅结果分阶段保存。审阅失败时点击「继续提炼」，可以复用草案；Markdown 写入失败时可以只重试导出。原有成功结果会保留。点击「重新提炼」会明确发起新的一轮模型生成。手动提炼使用已配置模型，不受「同步时启用 AI 解读」开关限制。

## 导出到项目目录

在每日推荐或其他按日论文页面点击「导出当日 .md」，将**所选日期的全部论文记录**导出到本项目：

```text
data/exports/
├── 2026-12-03_papers.md
└── 2026-12-03_ideas.md
```

论文导出保留完整摘要、领域、来源、相关分、AI 中文解读、匹配依据和链接；不受当前搜索框、来源筛选或卡片两行预览的影响。Idea 生成成功后自动写入对应文件，也可在「研究 Idea」页点击「导出 Idea .md」。

同一天再次导出会更新同名文件。网页显示完整保存路径，并提供「下载副本」。`data/` 已被 Git 忽略，个人导出记录不会随正常 Git 提交发布。导出文件不包含 API key、设置文件或运行日志。

## 精读清单与 macOS 快捷指令

论文卡片上的「标为精读」与批量操作会保存独立的精读标记，不改变已读或收藏状态。左侧「精读清单」汇集不同日期的精读论文。

选择论文后点击「加入 Paper 待读」，会在 macOS 提醒事项的「项目」列表下、现有未完成的「Paper」父提醒中创建子任务。**子任务只包含完整论文名称**，不添加链接、备注、截止日期或优先级。Paper 下已有同名子任务时跳过；找不到唯一目标时报告错误，不创建替代列表。成功项自动标为精读，所选论文仍可继续导入 Zotero。

首次使用需在本机安装以下两个系统快捷指令；后续以及新增的科研快捷指令统一放入「快捷指令」应用的 **Research** 文件夹：

| 快捷指令 | 用途 |
|---|---|
| `Daily Research - Add Paper` | 接收论文标题，创建 Paper 待读子任务；由网页调用 |
| `Daily Research - Open Page` | 启动或复用本地服务，并打开 `http://localhost:8787` |

在项目根目录生成已签名的安装文件：

```bash
python3 scripts/build_paper_shortcut.py /tmp/Research-Add-Paper.shortcut
python3 scripts/build_page_shortcut.py /tmp/Research-Open-Page.shortcut
```

打开生成的 `.shortcut` 文件，在系统「快捷指令」中添加，再将它们移入 `Research`。系统若提示访问提醒事项或允许运行脚本，按需授权。网页启动指令在生成时绑定当前项目路径；移动项目后重新生成并安装即可。签名由 macOS 自带的 `shortcuts sign` 完成，源码可用 `--unsigned` 输出检查；签名内容不包含 API 密钥或个人文献。

仅打开网页也可运行：

```bash
python3 scripts/launch.py --page-only
```

页面模式跳过模型网关和每日流程。新启动的网页服务暂停自动调度，手动「一键运行今日流程」仍可用；复用已运行服务时保留其原有调度状态。完整流程仍使用 `./start.command`，自动调度设置在以普通模式重新启动服务后生效。

提醒事项的进度与未确认记录保存在项目本地 SQLite。操作超时后先核对 Paper 下的条目，再显式重试。提醒事项本身按你的 macOS 账户配置同步；不支持 macOS 的环境仍可使用精读标记和 Zotero 导入。

## 批量导入 Zotero

1. 打开 Zotero 桌面端。如果有多个文献库，先切换到要使用的文献库。
2. 在每日推荐、全部论文、来源列表或稍后阅读中勾选论文，也可以选择“全选当前显示”。筛选、排序或切换页面后，已选论文仍会保留；每批最多 500 篇。
3. 点击“导入 Zotero”，从「保存位置」下拉框选择集合。新建集合后点击「刷新集合」。
4. 确认导入后，页面显示逐篇结果。关闭弹窗不会取消任务，重新打开或刷新页面后仍可查看进度。

导入保存标题、作者、摘要、日期、DOI、arXiv 标识、链接和标签。arXiv 论文会尝试下载 PDF 文件，其他论文可由 Zotero 查找可用全文。结果分别显示条目与 PDF 的保存状态。需要在浏览器登录的论文，可打开原文后使用 Chrome 的 Zotero Connector；已有条目可以在 Zotero 中使用「查找全文」补附件。已在目标文献库中的论文按 arXiv ID、DOI 或规范化标题跳过，不会移动已有条目到另一个集合。成功项和已存在项从勾选中移除，失败项可以重试。若请求超时导致保存结果未确认，先在 Zotero 核对，再勾选允许重试，避免重复创建。

此功能调用本机 `127.0.0.1:23119` 的 [Zotero Connector 接口](https://www.zotero.org/support/dev/client_coding/connector_http_server)，不需要 Zotero 云端密钥、Codex 或模型 token。设置中的 `zotero.sqlite` 必须对应当前打开的 Zotero 数据目录，供只读快照去重使用。所有保存操作由 Zotero 自己完成，应用不会直接修改其数据库。任务进度和未确认记录存放在本项目的本地 SQLite 中。

脚本或 Codex 也可以调用相同接口：先通过 `GET /api/zotero/status` 读取并核对目标，使用 `POST /api/zotero/import` 提交 `paper_ids` 与 `target_id`，然后轮询 `GET /api/zotero/import`。`paper_ids` 仅接受本项目已有论文的 ID。

## Scholar 提醒导入

两种使用方式：

- 页面「Google Scholar → 导入 Scholar 记录」：选择 `.eml`、提醒 `.html`、`.bib` 或 `.json`，导入当前选择的记录日期。
- 自动导入文件夹：将上述文件放到 `data/scholar-inbox/`，下次同步时读取，成功后移到 `processed/`，失败则保留并记录原因。

HTML 解析针对 Scholar 提醒的标题、链接与摘要结构。普通搜索页或邮件纯文本不保证可解析；遇到无法识别的邮件，可使用 Scholar 的 BibTeX 导出。导入文件按 arXiv ID、DOI 或规范化标题去重，并与其他来源合并。

## 配置

页面保存的配置位于 `data/settings.json`。首次运行使用默认值，无需手写配置。

| 字段 | 默认值 | 用途 |
| --- | --- | --- |
| `library_mode` | `local` | `local` 本机数据库；`import` 文件导入 |
| `collection_ids` | `[]` | 空数组表示 Zotero 全库 |
| `categories` | `cs.AI, cs.CV, cs.LG, cs.CL, cs.RO` | arXiv 分类 |
| `lookback_days` | `2` | 向前回溯的 UTC 日期数 |
| `arxiv_limit` | `1500` | 一次同步最多抓取的 arXiv 论文数 |
| `min_score` / `top_k` | `10` / `30` | 推荐最低本地分与最多篇数 |
| `ranking` | `tfidf` | `tfidf` 或 `semantic` |
| `focus_domains` | `multimodal, vla, world_model` | 优先研究领域；空数组关闭加权 |
| `focus_notes` | 空字符串 | Idea 研究偏好与约束 |
| `sources` | `arxiv, hf, scholar` | 开启的数据源 |
| `proxy` | `system` | macOS 系统代理；也可填写代理 URL |
| `auto_sync` | `true` | 服务运行时定时执行 |
| `sync_hour` / `timezone` | `9` / `Asia/Shanghai` | 每日同步时间 |
| `llm_enabled` / `llm_limit` | `false` / `5` | 默认不要求模型服务 |

`DAILY_PAPER_DATA` 环境变量可改变数据目录；建议使用绝对路径。`DAILY_PAPER_API_KEY` 设置模型密钥。

## 每日运行

服务运行时，后台调度器每 30 秒检查一次，执行与启动器相同的三阶段完整流程。到达配置时间且当天没有完整流程记录时执行；启动时若已过时间，也会补跑当天。失败记录保留，页面可重新运行。Idea 输入不变时复用已有结果或阶段检查点。服务关闭或电脑休眠期间不会执行。

若希望登录后自动运行，可在 macOS「系统设置 → 通用 → 登录项」添加 `start.command`。该操作由用户自行设置，项目安装不会修改系统登录项。

也可用自己的任务调度器调用单次 `sync` 命令。Web 服务和 CLI 通过进程文件锁避免同时同步。

## 项目结构

```text
daily-research/
├── daily_paper/
│   ├── __main__.py          # serve / sync / library CLI
│   ├── app.py               # FastAPI 路由、文件导入、阅读状态
│   ├── config.py            # 类型化配置、时区、系统代理
│   ├── library.py           # Zotero 快照与文献文件读取
│   ├── sources.py           # arXiv、HF、Scholar 适配
│   ├── domains.py           # 论文关键词与 Zotero 集合的领域标签
│   ├── ranking.py           # 相关性计算与推荐依据
│   ├── ideas.py              # 候选生成、独立审阅、缓存与检查点
│   ├── idea_routes.py        # Idea 后台任务接口
│   ├── markdown_export.py    # 完整论文与 Idea 的 Markdown 渲染
│   ├── export_routes.py      # 保存与下载接口
│   ├── llm.py               # OpenAI 兼容接口与结构化解读
│   ├── workflow.py          # 完整流程编排、持久化阶段状态
│   ├── workflow_routes.py   # 启动／查询完整流程
│   ├── stats.py             # 本地活动、热力图和累计统计
│   ├── stats_routes.py      # 统计查询接口
│   ├── usage.py             # 按运行与阶段记录模型 token
│   ├── service.py           # 同步编排、进度、每日调度
│   ├── store.py             # SQLite、跨来源去重、每日记录
│   ├── archive.py           # 归档检索、按日期清理、自动保留天数
│   ├── archive_routes.py    # 检索与清理接口
│   └── static/
│       ├── index.html       # 阅读工作台
│       ├── style.css        # 响应式布局
│       └── app.js           # 搜索、筛选、详情、收藏与设置
├── scripts/
│   ├── launch.py             # 一键启动、就绪检查、当天检索
│   ├── start-cli2api.sh      # 启动项目专用模型网关
│   └── stop-cli2api.sh       # 停止项目专用模型网关
├── tests/                   # 导入、排序、去重、API、故障隔离测试
├── docs/                    # 架构、技能索引与本机验证记录
├── .agents/skills/          # 数据源、Idea、本地运行、UI 维护技能
├── .github/workflows/ci.yml # 自动运行功能测试
├── requirements.txt        # 核心依赖
├── requirements-semantic.txt
├── pyproject.toml          # 包元数据、CLI 与测试配置
├── start.command           # macOS 一键启动
├── README.md
├── NOTICE                  # 参考出处与许可证说明
├── LICENSE                 # MIT
└── data/                    # 本机数据，已被 Git 忽略
    ├── settings.json
    ├── secrets.json         # 仅在保存模型密钥后生成
    ├── papers.sqlite
    ├── exports/             # YYYY-MM-DD_papers.md / YYYY-MM-DD_ideas.md
    ├── scholar-inbox/
    ├── models/              # 可选语义模型缓存
    └── cli2api/             # 可选模型网关部署记录
```

```mermaid
flowchart LR
    Z[Zotero 数据库 / 导出文件] --> P[研究画像]
    A[arXiv Atom API] --> D[跨来源去重]
    H[HF Daily Papers] --> D
    G[Scholar 提醒 / BibTeX] --> D
    P --> R[本地相关性排序]
    D --> R
    R --> L[可选 OpenAI 兼容解读]
    R --> S[(SQLite 每日记录)]
    L --> S
    S --> W[FastAPI + 阅读页面]
```

更多实现说明见 [docs/architecture.md](docs/architecture.md)。后续扩展可使用项目内的四个技能，入口与示例见 [项目技能](docs/skills.md)。

## 开发与测试

```bash
.venv/bin/python -m pip install 'pytest>=8,<9'
.venv/bin/python -m pytest -q
node --check daily_paper/static/app.js
```

测试使用独立临时数据库，不访问个人 Zotero，也不调用付费模型或外部论文 API。覆盖跨来源去重、历史分数保留、阅读状态、JSON/BibTeX/Scholar 导入、arXiv Atom 解析、相关性排序、集合范围、来源失败隔离和模型结果缓存。

后端修改后重启服务；前端是原生 HTML/CSS/JS，刷新页面即可加载。FastAPI 接口文档在 [http://127.0.0.1:8787/docs](http://127.0.0.1:8787/docs)。

### 主要 API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/status` | 配置、文献画像、同步进度 |
| GET | `/api/papers?day=YYYY-MM-DD` | 当日论文 |
| GET | `/api/papers?saved=true` | 收藏列表，附最近一次排序依据 |
| GET | `/api/history` | 归档、同步日志和本地数据库大小 |
| GET | `/api/archive/search?q=&start=&end=` | 按归档日期范围和关键词检索论文 |
| GET / POST | `/api/archive/cleanup` | 预览（`?before=YYYY-MM-DD`）／执行（JSON `{ "before": "YYYY-MM-DD" }`）删除该日期之前的记录 |
| POST | `/api/sync` | 仅同步论文，JSON `{ "day": "YYYY-MM-DD" }` |
| GET / POST | `/api/workflow` | 查询／启动每日流程。POST 支持 `day` 和 `repair` |
| POST | `/api/library/sync` | 刷新本机 Zotero |
| POST | `/api/library/import` | 上传 JSON / BibTeX |
| POST | `/api/scholar/import?day=YYYY-MM-DD` | 上传 Scholar 文件 |
| PATCH | `/api/paper-state?id=...` | 修改 `saved` / `read` |
| PUT | `/api/settings` | 保存配置 |
| PUT | `/api/llm/key` | 保存本机模型密钥 |
| GET | `/api/papers?deep_read=true` | 跨日期精读清单 |
| PATCH | `/api/paper-state/batch` | 批量保存精读标记 |
| GET | `/api/reminders/status` | 检测 macOS 快捷指令安装情况 |
| POST / GET | `/api/reminders/import` | 添加题名待读子任务／读取逐篇结果 |
| GET | `/api/zotero/status` | 检测本机 Zotero 和当前目标集合 |
| POST / GET | `/api/zotero/import` | 启动批量导入／查看持久化逐篇进度 |
| POST | `/api/llm/test` | 测试标准 Chat Completions 调用 |
| GET | `/api/export?day=YYYY-MM-DD` | 导出当日 JSON |
| POST / GET | `/api/export/markdown?day=YYYY-MM-DD&kind=papers` | 保存／下载论文 Markdown；`kind=ideas` 对应 Idea |
| GET / POST | `/api/ideas` | 读取或启动 Idea；POST JSON 支持 `day` 和 `force` |
| GET | `/api/ideas/status` | 查看真实生成／审阅阶段 |
| GET | `/api/stats?days=365` | 滚动时段统计；也支持 `?year=2026` 或 `?year=2026&month=12` |

## 修复每日流程

切换到需要处理的日期，在「一键运行」旁点击「修复流程」。流程面板会显示具体来源错误。修复会补跑失败的来源，继续未完成的 Idea 或 Markdown 导出。已有草案、评审结果和导出文件可继续使用。若补抓改变了论文清单，流程会更新排序，再按新材料检查 Idea 和导出是否需要更新。

## 数据与运行边界

- 收藏、阅读状态、文献画像和模型结果都在本机 `data/`。备份时可关闭服务后复制整个目录。
- 「每日归档」页的清理会删除所选日期之前的每日论文记录、同步记录、流程／Idea 记录与 Markdown 导出，并压缩数据库；收藏或标为精读的论文保留在对应清单中，阅读活动统计不删除。清理无法撤销，需要保留时先备份 `data/`。
- 默认没有多用户账户系统，仅供本机使用；CLI 固定监听回环地址。外网发布需要另行设计认证与部署。
- 基础推荐使用文献元数据，不读取或上传 PDF 全文。模型摘要也基于摘要，实验细节以原文为准。
- 数据源失败时保留已有记录，成功的其他来源仍可入库；错误会显示在同步详情里。
- 跨来源去重优先 arXiv ID，再使用 DOI／规范化标题。标题改动且没有共同标识的论文可能仍需人工辨认。
- 本项目没有自动读取邮箱。Scholar 自动化从本地提醒文件夹开始。

## 常见问题

**页面没有推荐，但「全部论文」有记录？**

先检查 Zotero 是否读取成功，再降低最低相关分。文献没有摘要或研究主题跨度很大时，可选择更聚焦的集合。读取新的文献范围后，再次同步即可重新排序。

**HF / arXiv 请求失败？**

查看「每日归档」的来源详情。macOS 默认读取系统代理；Linux 可填写代理 URL 或使用 `HTTPS_PROXY` 环境变量。网络恢复后点击同步即可。

**本机 Zotero 库正忙？**

程序会检查快照复制期间的文件变化并重试。若 Zotero 正在大量同步，稍后再试，或导出 JSON/BibTeX 导入。

**模型接口返回错误？**

确认 `base_url` 含 `/v1`、模型 ID 与 `/v1/models` 一致、密钥正确。cli2api 部署通常固定模型，客户端的 model 字段不能修改该部署的实际模型。检查网关日志并重新运行接口测试。

## Cite

```bibtex
@software{daily_research_2026,
  author = {{Daily Research contributors}},
  title = {{Daily Research}},
  year = {2026},
  url = {https://github.com/zzzyzh/daily-research}
}
```

## License

This project is released under the [MIT License](https://github.com/zzzyzh/daily-research/blob/main/LICENSE). Third-party dependencies, pretrained weights, and datasets remain subject to their respective licenses.
