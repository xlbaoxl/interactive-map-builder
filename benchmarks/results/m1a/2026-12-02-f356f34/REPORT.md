# MapForm 1.0 M1-A 实施与对照结果

测量日期 2026-12-02（Asia/Shanghai）。同步后的基线为 `f356f34f5f830bc1ea2ea3e0387299ba46bc8c9a`，沿用 v0.8.0 的生产实现。候选代码为 `30323138c8e99e278abfca366f69a814bb4d3548`，版本号仍为 v0.8.0。[任务书](../../../M1A_AGENT_FAST_PATH.md) · [M0 报告](../../m0/2026-12-02-ae83397/REPORT.md)

## 实施

- `run` 继续使用原来的 inspect、初始化、加载与事务构建。对明确单层任务新增 ID、名称、搜索和筛选字段参数，新增 `--no-basemap`、`--preflight` 和 `--browser`。已有默认打包和默认底图保留。字段不存在、CRS 不成立或任务有实质歧义时返回清晰错误。
- `edit --dist … --title …` 从已验证的交付读取解析后配置，对可解析的原源数据复用同一事务构建。按原报告的图层与 SHA-256 确认数据一致，然后验证暂存成果并提交。源丢失、变动或构建校验失败时原交付仍可用。用户附加文件由原事务保留。视图指纹继续严格绑定配置。
- 文件验证逻辑原样移至轻量模块，独立 `verify` 在加载 GIS 引擎前分流。按需启动 Chromium。要求浏览器检查时，后置检查失败或不可用都会返回非零状态，JSON 说明文件检查通过、交付已提交及浏览器诊断。
- `inspect --summary-only --output …` 输出层、数量、几何、CRS、候选字段、阻塞项和详细报告路径，完整检查继续落盘。成功的构建、制图和编辑各返回一行 JSON，包含地图路径、数量、主要警告和验证结果。
- Skill 先说明一次制图、一次标题修改。复杂或有歧义的任务继续按需查看详细检查和 MapSpec 参考。集成的 `run --preflight` 调用原有只读更新检查，后续编辑使用已得到的检查结果。[Skill](../../../../SKILL.md) · [CLI 参数](../../../../scripts/mapcore/arguments.py)

## 正式 Agent 对照

按 M0 的两条原始自然语言指令执行，第一轮由新会话开始，第二轮恢复同一会话。使用同一台 Windows 11、同一 Codex CLI 0.144.3、`gpt-5.6-sol` 和 `medium`。两组都用仅在实验检出存在的 `AGENTS.md` 指定各自根目录的 Skill，并使用相同的本地 Python/Codex 运行设置。两组均禁用与本任务无关的 Apps 连接和联网更新检查。沙箱为 `workspace-write`。输入为原始六点 CSV，SHA-256 为 `176bc4962ab1892cb399e6b5317660de8b81a5e0b94f10472442eaf3c5f70c2e`。

共用隔离 Python 3.12.13、NumPy 2.5.5、GeoPandas 1.2.0、pandas 2.3.3、Shapely 2.2.0、Pyogrio 0.13.0、Playwright 1.61.0 和 Chromium 149.0.7827.55。M0 主引擎环境的 ArcGIS Python 使用 NumPy 1.20.1，低于声明的 1.23 下限。原环境保留，此次正式基线和候选均用符合依赖的同一隔离环境。

计时为 Codex CLI 从启动至完成的墙钟时间。工具项按 CLI JSONL 项目 ID 去重，包含失败项。额外人工介入为零。根据该版本 CLI 输出实现，`turn.completed.usage` 是会话累计值。首轮使用当时的累计值，修改取同一会话的前后差额。非缓存输入等于新增总输入减新增缓存输入。单独的浏览器复核与目录读取诊断在计时结束后执行。[Token 口径源码](https://github.com/openai/codex/blob/rust-v0.144.3/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L107-L116) · [Agent 原始计量摘录](agent.json)

正式表使用通过独立质量验证的 2 组配对中位数。正百分比表示候选下降。原始逐轮数值和失败记录见 Agent JSON。

| 指标 | 首次制图 旧版 → 候选 | 降幅 | 只改标题 旧版 → 候选 | 降幅 |
| --- | ---: | ---: | ---: | ---: |
| 端到端秒数 | 160.59 → 94.40 | 41.2% | 87.12 → 56.43 | 35.2% |
| 实际工具项 | 16 → 4.5 | 71.9% | 6 → 3 | 50.0% |
| 新增总输入 Token | 354,324.5 → 110,287.5 | 68.9% | 225,745 → 125,583 | 44.4% |
| 新增缓存输入 Token | 331,264 → 91,456 | 72.4% | 222,528 → 123,392 | 44.5% |
| 新增非缓存输入 Token | 23,060.5 → 18,831.5 | 18.3% | 3,217 → 2,191 | 31.9% |
| 新增输出 Token | 3,919 → 1,528.5 | 61.0% | 1,214.5 → 896.5 | 26.2% |
| 新增推理输出字段 | 1,131 → 545.5 | 51.8% | 156 → 117.5 | 24.7% |

两轮端到端耗时与首次制图输出 Token 均超过 30% 的参考降幅。仅改标题的输出 Token 降幅为 26.2%，尚低于 30% 的参考值。候选首次各为 4 和 5 个工具项，改标题均为 3 个。

所有合格候选的制图轮次都只执行了一条地图命令，无单独 inspect、MapSpec 初始化或重复 verify。

所有合格候选的改标题轮次都只执行了一条地图命令，无单独 inspect、MapSpec 初始化或重复 verify。

### 独立成果核验

外层验证执行完整文件与 manifest 检查，并在离线 Chromium 中打开实物，核对标题、英文界面、六个稳定 ID、原始字段值和坐标、源文件 SHA-256、开放类别 2 条以及叠加「中央」搜索后的唯一 `P-002`。编辑前后以除标题外的完整 MapSpec 指纹比较配置。HTML 原件与实验快照留在本机。截图来自独立检查。

旧版输出的目录在 Windows 沙箱外出现权限拒绝。通过同一 `:workspace` 权限配置导出字节一致的副本，再由外层直接打开副本和验证 manifest。候选的暂存目录继承 Windows 项目目录权限，外层直接打开交付原件。两种核验方式均独立于被测 Agent。第一次基线外层检查只支持分类按钮，基线实际使用下拉框。验收器补上真实下拉操作后，重读已冻结的原始副本，计时和 Token 保留原测量。

另用 M0 Agent 所选的 Anaconda Python 3.13.9 在同级 Windows 沙箱直接构建候选版的六点地图。外层读取原目录并验证了 7 个交付条目。这是权限复测，单独于 Agent 指标。

[候选制图](candidate-run-2/initial.png) · [候选改标题](candidate-run-2/followup.png) · [旧版制图](baseline-run-4/initial.png) · [旧版改标题](baseline-run-4/followup.png)

首次候选预跑读取了机器已有的旧 Skill，调用的是候选程序，执行的仍是手写 MapSpec 旧流程。该次保留在预跑记录中。早期基线预跑用于定位默认 CLI 路径、实际解释器及 Windows 跨沙箱读取，正式指标以固定工作区 Skill 后的对照为准。

## CLI 与回归

以下程序进程计时单列。相同交付文件在两版本间交错执行独立 verify，各五次取中位数。另用 `-X importtime` 记录实际导入。

| 输入 | 旧版 verify | 候选 verify | 降幅 |
| --- | ---: | ---: | ---: |
| 6 点 | 1.1024 秒 | 0.2245 秒 | 79.6% |
| 1 万点 | 0.9584 秒 | 0.2238 秒 | 76.6% |

两个候选 verify 进程均未导入 `map_builder`、GeoPandas、pandas、NumPy、Shapely、PyProj 或 Pyogrio。旧版加载了构建模块与 GIS 栈。程序文件验证条件与 M0 保持一致。

| 检查 | 旧版 stdout | 紧凑 stdout | 降幅 | 完整报告 |
| --- | ---: | ---: | ---: | --- |
| 1 万点 | 4,874 B | 1,106 B | 77.3% | 4,233 B，内容一致 |
| 56 要素多层 | 14,078 B | 2,335 B | 83.4% | 12,473 B，内容一致 |

补测 `csv-demo`、`poi-10000`、`multilayer-demo` 的双版本构建。逐层计数分别为 6、10,000、4＋36＋16，三例 HTML 均字节一致。普通 build 成功 stdout 小于 1 KB，附带验证结论和计数。控制台字节与 Token 单独记录。[CLI 计时与输入哈希](cli.json)

完整测试通过 209 项非浏览器测试与 33 项浏览器测试。Windows 使用 `PYTHONUTF8=1`，以 UTF-8 读写现有测试样本。回归覆盖旧配置、版权和语言边界、篡改校验、重建失败后的旧交付、附加文件、两种模板检查，以及 M1-A 新入口和失效语义。

## 重跑

从源码根目录运行以下示例。已安装的候选可把命令前缀替换成 `interactive-map-builder`。

```powershell
python scripts/cli.py run assets/examples/csv-points/places.csv --template map-list --crs EPSG:4326 --x longitude --y latitude --locale en-US --title "Service locations" --id-field place_id --label-field name --search-fields name --filter-fields status --no-basemap --out dist --preflight --browser
python scripts/cli.py edit --dist dist --title "Service locations — revised" --browser
python scripts/cli.py inspect assets/examples/csv-points/places.csv --output inspection.json --summary-only
python benchmarks/mapform_m1a_cli.py --baseline ../m1a-baseline --out ../m1a-cli-study
./benchmarks/mapform_m1a_agent.ps1 -Workspace ../m1a-candidate -Output ../m1a-agent-study -Python C:/path/to/python.exe
```

[CLI 复测脚本](../../../mapform_m1a_cli.py) · [Agent 对照入口](../../../mapform_m1a_agent.ps1) · [独立验收与用量提取](../../../mapform_m1a_agent.py)。分别为基线和候选创建新的独立检出，使用同一个 Python 路径以及不同的测量输出目录。完整 JSONL、HTML、合成数据和终端日志留在本机。

## 剩余问题

- 本轮复测针对明确的六点自然语言任务。不同工作流、模型和机器需要重复测量。M0 的历史 Agent 数据采用不同的运行环境和启动条件，作为历史参考。
- 标题编辑仍会事务性重建。10 万点的大规模增量加工、浏览器清空时的长尾，以及长时间的浏览器内存与帧率测量留待后续。
- 从旧发行安装加载 Skill 时，Agent 仍会执行旧说明。本次预跑已观测到这一点。工作区对照显式选择了各自版本，当前改动通过 GitHub 主分支交付。
