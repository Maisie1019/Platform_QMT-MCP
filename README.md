# QuantMCP：QMT 与本地 AI 量化研究工作流

2026-10-29：日频公共核心已纳入本仓库 `quantqmt/`，工作区旧入口转发到同一份实现。实盘前模拟主线请从 [验收手册](docs/PRELIVE_ACCEPTANCE.md) 开始；原理论权重回测用于快速研究。新增账户回放、准入检查、只读连通及主线 paper 四个 MCP 工具，当前共 17 个。实际 QMT 恢复、跨日运行和柜台回报验收尚待完成。

QuantMCP 是运行在本机的 Python MCP 服务，将 QMT 行情、量化研究目录、历史回测和模拟交易连接到 Codex、Claude 等 MCP 客户端。AI 可以调用明确的工具接口查询数据、生成研究报告、检查账户和提交本地模拟委托。

本次更新将项目接入 `E:/quantcode` 量化工作区，增加完整 QMT 内置 Python 桥接支持。默认使用本地 `paper` 账户；券商模拟账户需要单独配置。当前代码不提供真实资金账户的交易模式。

## 主要功能

| 功能 | 内容 | 实现位置 |
| --- | --- | --- |
| 环境诊断 | 检查 Python、依赖、工作区、行情连接和桥接心跳 | `main.py`、`src/config.py` |
| 行情接入 | 实时报价、买卖盘口、日线历史和可选历史下载 | `src/utils/xtquant_client.py`、`src/utils/qmt_bridge_client.py` |
| 本地研究文件 | 发现策略和数据文件，预览文本，将长表转换成价格矩阵 | `src/workspace.py`、`src/research.py` |
| 权重研究回测 | 接收已有策略的目标权重 CSV，或运行单标的均线示例，输出指标和明细 | `src/research.py` |
| 本地模拟交易 | 限价单、持久化资金与持仓、冻结额度、撤单、手动撮合、费用和 T+1 | `src/paper.py` |
| 券商模拟接口 | 外部 XTQuant Trader 的模拟账户连接、委托和查询 | `src/tools/trading_tool.py` |
| 策略文件生成 | 保存 Python 策略源码和本地均线权重模板，不自动执行或注册模型 | `src/tools/qmt_tool.py` |
| QMT 原生回测示例 | 只允许历史回测运行的 ETF 均线模型，适配本机 Python 3.6.8 | `qmt/native_ma_backtest.py` |
| 商品 QIS 期货迁移 | 原指数收益复算、整数手保证金账户回放、历史批次账本及独立 QMT 只读探针 | `src/futures/`、`qmt/futures_bootstrap.py` |
| AI 客户端接入 | 通过 stdio 注册到 Codex 和 Claude，备份既有客户端配置 | `scripts/install-clients.ps1` |

## 工作原理

```mermaid
flowchart TD
    AI["Codex / Claude 等 MCP 客户端"] -->|stdio / JSON-RPC| MCP["main.py / FastMCP：13 个工具"]
    MCP --> Market["行情适配层"]
    Market -->|xtquant 后端| SDK["外部 XTQuant 行情服务"]
    Market -->|qmt_bridge 后端| Bridge["工作区 BridgeClient / 文件请求响应"]
    Bridge --> QMT["完整 QMT 内置 Python / ContextInfo"]
    MCP --> Research["CSV 整理 / 目标权重研究回测"]
    MCP --> Paper["本地 paper 账户 / SQLite"]
    Market --> Paper
    Research --> Files["量化工作区：数据、报告和明细"]
    Paper --> Files
    MCP -->|显式启用 qmt_simulation| Trader["外部 XTQuant Trader / 券商模拟账户"]
```

### 两种行情接入方式

- **`xtquant`**：由外部 Python 调用 `xtquant.xtdata`，客户端需要提供可连接的外部行情服务。
- **`qmt_bridge`**：由完整 QMT 内置 Python 执行行情操作，MCP 通过工作区已有 `BridgeClient` 发送文件请求并读取响应。它适用于本机不能使用 MiniQMT、但可以运行完整 QMT Python 模型的情况。

桥接把 QMT 自带的 Python 3.6 环境与本地 Python 3.12 研究环境分开。本机 QMT 缺少 pandas，桥接和原生回测示例优先使用 `get_market_data_ex_ori` 原始接口，再在外部研究环境处理表格。

行情报价兼容毫秒 `time` 和字符串 `timetag`，保留真实报价时间，不以电脑时间代替缺失的行情时间。桥接心跳正常只说明模型在线，还需查询报价和历史数据确认实际数据可用。

**外部依赖说明：完整 QMT 桥接依赖量化工作区现有框架，该框架未随本仓库发布。** 当前适配层会加载配置工作区中的 `_framework/qmt/connection.py`，其接口包括 `read_config()`、`BridgeClient.health/history/quotes`；QMT 内执行的模型位于 `_framework/qmt/qmt_bridge.py`。迁移到其他电脑时，需要同时准备兼容的工作区框架、配置和加载器。只克隆本仓库不能自动创建这套外部框架。

### 回测方式的区别

| 方式 | 执行位置 | 信号与成交假设 | 当前状态 |
| --- | --- | --- | --- |
| MCP 权重研究回测 | 本仓库 `src/research.py` | 上一期权重计算当期收盘到收盘收益，按漂移后的换手计比例成本 | 已用本地数据及真实 QMT 数据验证 |
| 工作区历史回放 | 外部 `_framework/qmt/engine.py` | 已完成日线生成信号，下一日开盘撮合，计整手、现金、费用和 T+1 | 已用三 ETF 真实日线验证 |
| QMT 原生历史回测 | QMT 模型编辑器 | `ContextInfo` 驱动历史 K 线，回测专用 `order_shares` 使用虚拟账户 | 示例及 Python 3.6.8 兼容性检查完成，界面引擎尚待验收 |

本仓库研究回测支持日频、多头、非杠杆目标权重；未模拟整手、最低佣金、涨跌停、停牌、盘口深度和交易所成交过程。它与后两种执行模型分别产生结果。

### 模拟交易的实现

默认 `trading.mode=paper`，`PaperBroker` 使用 SQLite 事务保存资金、持仓、委托、冻结额度和已使用的盘口数量。新委托需要交易时段内的新鲜 QMT 报价。买单触及卖一、卖单触及买一且显示数量足够时，按当前盘口价全额模拟成交；同一快照的显示数量不能重复使用。

账户跨进程和重启保留，支持当日限价单、撤单、过日到期、现金及持仓限额。默认执行 T+1；确需日内回转的品种须显式写入 `paper.t0_symbols`。未实现部分成交、排队或后台自动调度，挂单需调用 `match_paper_orders` 继续撮合。

外部 XTQuant 券商模拟模式需要设置 `qmt_simulation`、账号、实际 userdata 路径和 `simulation_confirmed=true`。完整 QMT 桥接的券商模拟交易走外部工作区 `qmt.ps1 broker` 流程，需要在 QMT“模型交易”绑定同一模拟账号；本仓库 MCP 的 `qmt_simulation` 模式不路由到这套桥接。两套本地 paper 账本也相互独立。

### 配置、文件与协议

- 配置优先级：`config.json` → `config.local.json` 或 `QUANTMCP_CONFIG` 指定文件 → 环境变量。
- 工作区路径解析后必须位于配置根目录之内；数据导出和回测使用独立文件名或目录，不覆盖原始研究数据。
- 回测保存输入 SHA256、来源、参数、收益和权重明细，便于复查同一次研究。
- 默认 MCP 传输为 stdio；原生 SDK 的 stdout 与 JSON-RPC 通道隔离，诊断写入 stderr 和项目日志，避免 SDK 输出破坏协议。
- 本地账号配置、`.env`、虚拟环境和日志已加入 `.gitignore`；行情数据及账户账本位于量化工作区。

## 目录结构

```text
main.py                         MCP 服务及诊断、报价、回测 CLI
config.json                     公共默认配置：xtquant 行情、paper 交易
config.local.example.json       本地配置示例：完整 QMT 桥接
requirements.txt                直接依赖
requirements.lock.txt           本机已验证环境的依赖版本快照
src/
  config.py                     JSON / 环境变量配置及校验
  workspace.py                  工作区文件发现、路径限制和文件哈希
  research.py                   CSV 整理、权重研究回测和报告
  paper.py                      SQLite 本地模拟账户
  stdio.py                      原生 SDK 输出与 MCP 协议隔离
  tools/                        策略文件保存及模拟交易路由
  utils/xtquant_client.py        行情后端选择、日线及报价标准化
  utils/qmt_bridge_client.py     工作区完整 QMT 桥接适配
qmt/native_ma_backtest.py        QMT 内置历史回测示例
scripts/start.ps1               启动或诊断
scripts/install-clients.ps1     注册 Codex / Claude MCP
docs/                          操作手册、接口约定与验证记录
```

工作区默认输出：

```text
E:/quantcode/_framework/data/external/qmt       MCP 行情导出
E:/quantcode/_framework/data/processed/qmt      整理价格及策略权重
E:/quantcode/_framework/backtests/results/qmt   回测报告和 paper 账本
E:/quantcode/_framework/strategies/qmt          保存的策略与权重适配示例
```

早期 `src/strategies/` 和 `src/utils/data_handler.py` 保留在仓库中；当前公开工具以 `main.py` 注册的接口为准。

## 安装与启动

本机验证环境为 Windows、Python 3.12.14、FastMCP 2.14.7、XTQuant 250807.1.2。建议使用项目独立 Python 3.12 环境，QMT 内置解释器由客户端管理。

在项目根目录执行：

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
Copy-Item config.local.example.json config.local.json
```

也可使用 `requirements.lock.txt` 重建本次验证的依赖环境。编辑 `config.local.json` 选择工作区和行情后端：

```json
{
  "workspace": {"root": "E:/quantcode"},
  "market": {"backend": "qmt_bridge"},
  "trading": {"mode": "paper"}
}
```

完整 QMT 桥接需要前文说明的外部框架；使用外部 XTQuant 服务时改为 `"backend": "xtquant"`。`qmt_path`、账号等券商参数只在相应模拟交易流程中配置，行情桥接和本地 paper 不要求填写资金账号。

```powershell
.\.venv\Scripts\python.exe main.py --doctor --offline
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py --quote 510300.SH
.\scripts\start.ps1
```

`--offline` 跳过连通检查；`--quote` 只读行情，不提交委托。启动脚本支持从其他目录执行，日志位于 `logs/quantmcp.log`。

### 启动完整 QMT 桥接

本机已配置 `QuantCodeBridge`。其他兼容工作区可在完整 QMT“模型研究”中新建 Python 模型，粘贴加载器：

```python
_bridge_path = 'E:/quantcode/_framework/qmt/qmt_bridge.py'
with open(_bridge_path, encoding='utf-8-sig') as _bridge_file:
    exec(compile(_bridge_file.read(), _bridge_path, 'exec'), globals())
```

默认品种选 `510300.SH`、日线，保存、编译后点击“运行”。`--doctor` 应显示 `bridge.ready=true`，再使用 `--quote` 验证实际行情。历史行情需在 QMT 下载完成；桥接默认白名单为 `510300.SH / 510500.SH / 159915.SZ`，目前只提供不复权日线。

本机桥接还提供带启动阶段诊断的 `E:/quantcode/_framework/qmt/qmt_bootstrap.py`；排查加载失败时优先使用该工作区维护的加载器。完整流程见 [完整 QMT 操作手册](docs/FULL_QMT_WORKFLOW.md)。

### 注册 Codex / Claude

本机已注册名为 `quant-qmt` 的 MCP 服务。新环境在两个客户端 CLI 可用后执行：

```powershell
.\scripts\install-clients.ps1
codex mcp get quant-qmt
claude mcp get quant-qmt
```

脚本先备份用户配置，再注册指向本项目解释器和 `main.py --transport stdio` 的服务。Claude 已存在同名服务时会报错，需要先检查已有配置。注册或修改配置后，重启相应 MCP 会话。

可向 AI 发出以下请求：

> 调用 quant-qmt 检查系统状态，查询 510300.SH 最新报价，并报告实际报价时间。

> 导出指定日期区间的 QMT 日线，然后运行均线权重研究回测，说明成本和成交假设，并给出保存路径。

> 查询本地 paper 账户，列出现金、持仓、T+1 可卖数量和订单状态。

## MCP 工具接口

| 工具 | 用途 |
| --- | --- |
| `get_system_status` | 诊断环境、行情后端及桥接状态，不下单 |
| `discover_workspace` | 按相对 glob 发现工作区文件 |
| `preview_workspace_file` | 有长度限制的文本预览 |
| `get_market_history` | 导出日线 CSV 和来源侧文件，支持可选下载 |
| `get_quote` | 查询真实报价、盘口和行情时间 |
| `prepare_local_prices` | 将 `time/code/close` 等长表转换为价格矩阵 |
| `backtest_strategy` | 对价格和目标权重做日频研究回测 |
| `place_order` | 提交本地 paper 或已显式配置的外部 XTQuant 模拟委托 |
| `cancel_order` | 撤销待成交本地委托，或请求撤销外部模拟委托 |
| `get_account` | 查询资金、持仓和订单；首次查询可创建本地 paper 账本 |
| `match_paper_orders` | 使用新鲜行情继续撮合本地挂单 |
| `save_qmt_strategy` | 保存策略源码，不覆盖已有文件、不执行 |
| `generate_ma_strategy` | 保存本地均线权重生成模板，不注册原生 QMT 模型 |

## 接入已有策略

MCP 不执行任意上传的策略源码。已有策略在各自研究环境生成目标权重，再提交给统一回测接口。

价格矩阵与目标权重矩阵均使用日期索引及证券代码列：

```csv
date,510300.SH,510500.SH
2025-01-02,4.00,6.00
2025-01-03,4.01,6.02
```

```csv
date,510300.SH,510500.SH
2025-01-02,0.5,0.5
2025-01-03,0.5,0.5
```

权重日期必须来自价格日期，可只包含调仓日期，期间向前保持；首个信号前持有现金。输入不允许缺失、无穷值或重复日期，权重非负且总和不超过 1。长表整理默认拒绝不完整日期，仅在显式 `drop_incomplete=true` 时取共同样本并记录被剔除日期。

QMT 单标的 OHLCV CSV 可通过 `symbol` 指定标的并使用 `close` 列：

```powershell
.\.venv\Scripts\python.exe main.py --backtest E:/quantcode/path/510300.csv --symbol 510300.SH
.\.venv\Scripts\python.exe main.py --backtest E:/quantcode/path/prices.csv --weights E:/quantcode/path/weights.csv
.\.venv\Scripts\python.exe main.py --account
```

每次研究回测保存 `report.json / prices.csv / weights.csv / exposure.csv / daily.csv`。指标包括年化收益、波动率、Sharpe、最大回撤、正收益日比例、换手和成本；“正收益日比例”不等于逐笔交易胜率。研究模型按 252 个交易日年化，Sharpe 无风险收益率按 0 处理。

本机外部工作区另有 `BaseStrategy.generate_weights(returns)` 接口和 `export_framework_weights.py` 权重导出示例，也提供 `qmt.ps1 fetch/backtest/paper/broker` 等命令。它们属于外部框架，具体入口见 [完整 QMT 操作手册](docs/FULL_QMT_WORKFLOW.md)。

## 2026-10-22 更新与验证结果

| 更新 | 已验证结果 |
| --- | --- |
| 完整 QMT 行情接入 | 无需 MiniQMT，实际模型心跳及三 ETF 报价正常 |
| 历史日线下载 | 2024-01-02 至 2026-10-21，三只 ETF 各 676 条已完成日线 |
| 真实数据回测 | 完成 MCP 均线权重研究回测及外部框架次日开盘回放 |
| 本地 paper 成交 | 测试买入 510300.SH 100 份，模拟成交价 4.139 元、佣金 5 元，余额 999,581.10 元 |
| 持久化与交易约束 | 重启后测试仓位保留，当日 T+1 可卖数量为 0 |
| 原生示例兼容性 | 在真实 QMT Python 3.6.8 中通过 11 项原始数据格式与执行边界检查，未调用真实柜台 |
| 自动与协议检查 | 最新外部框架相关测试 24 项通过；真实 MCP 子进程、工具发现和调用、编译检查通过 |

以上价格、余额和样本数量为当次工程验收记录，不表示当前行情或策略表现。数据、账户账本及报告保存在本地工作区，未随本仓库发布。路径和复查说明见 [本机验证记录](docs/VALIDATION.md)。

尚未完成实际验收的部分：

- QMT 原生“回测”界面执行。`qmt/native_ma_backtest.py` 使用 `testS` 虚拟账户，按上一日收盘均线信号、当日开盘价和固定 100 份开仓；需另建模型并点击“回测”。
- 券商模拟柜台的账号绑定、委托和成交回报。最近验收时 `model_bound=false / broker_enabled=false`，本地 paper 成交不能作为柜台成交依据。
- 后台自动调仓、部分成交、排队、公司行为和跨市场规则。ETF 示例不处理期货保证金；新增期货模块的边界见下文。

### 商品 QIS 期货迁移

独立模块 `src/futures/` 以本地研究项目的 `v6 / oi` 为基准，纠正展期手数比例到名义权重的映射，
2,736 个非基期交易日收益复算通过。完成 100 万元及用户批准的 5,000 万元、1 倍名义目标的整数手历史回放，
计入假设手续费、滑点和保证金，并保存来源指纹、批次账本、权益/回撤图。
100 万元存在明显欠配，不能将其风险和收益直接当成原指数的账户复制结果。

完整 QMT 的新入口须复制 **整个** `qmt/futures_bootstrap.py` 到模型编辑器，显式回调加载隔离的期货实现。
真实 Python 3.6.8 的独立心跳及响应已收到，已自动发现客户端可见期货合约；
2026-10-23 对白银、铝合金、豆粕和螺纹钢的月连续代码与具体月份做了八代码对照，API 均返回 2025-10-27 旧报价。
窗口统一日期与合约名称中的年份不能证明报价日期；该结果也不能直接代表整个行情界面的状态。
已修复 `SHFE/SF`、`DCE/DF` 等交易所身份映射误报，新增 `QmtFuturesGateway.inspect_market()` 只读对照接口；
当前行情新鲜度、实时纸面账户及模拟柜台仍须分别验收。
探针禁止下单，尚未完成实时纸面账户及期货模拟柜台成交验收，也未把期货交易接入现有 MCP 下单工具。
详细结果、图表位置、加载排障和待办见 [QIS 迁移验证](docs/qis/VALIDATION.md) 与 [知识库索引](docs/qis/README.md)。

## 文档与复查

### 研究用行情入口

`read_data.py` 提供独立只读入口，直接复用现有行情适配器。
可从研究项目当前目录运行；相对输出路径保留在调用者目录。
当前 `qmt_bridge` 使用本机可正常加载 pandas 的 Python 3.14：

```powershell
& 'C:/Users/smx00/AppData/Local/Programs/Python/Python314/python.exe' 'E:/tools/qmt-data-api-mcp/read_data.py' check
& 'C:/Users/smx00/AppData/Local/Programs/Python/Python314/python.exe' 'E:/tools/qmt-data-api-mcp/read_data.py' check --online
& 'C:/Users/smx00/AppData/Local/Programs/Python/Python314/python.exe' 'E:/tools/qmt-data-api-mcp/read_data.py' history --symbol 510300.SH --start 2026-11-27 --end 2026-11-27 --out data/qmt_sample.csv
```

`check` 默认只检查本地配置；在线连接成功还需证券/日期样本验证。
历史读取固定 `download=False`，不会启动终端或下载历史，也不会调用账户、委托、模拟盘或定时任务。
每次一个显式证券，日期有序且跨度至多 366 天；CSV 与哈希清单拒绝覆盖。
原配置桥接范围为三只 ETF 的不复权日线，其他频率、证券及衍生品需单独验证。
`xtquant` 后端需要可加载原生 SDK 的兼容环境，不能用桥接可导入证明其可用。

2026-12-01 本次连接返回不可用，未获得新样本；原生 Python 3.12 环境的 pandas DLL
加载另受 Windows 系统策略阻止，未更改或绕过策略。历史验收记录保留其原时间含义。
跨来源入口与本次证据见 [数据源索引](../DATA_SOURCES.md) 和
[接入报告](../changjiang-data-api-mcp/docs/all-source-routing-report.md)。

- [完整 QMT 工作流：桥接、原生回测及模拟柜台](docs/FULL_QMT_WORKFLOW.md)
- [接口范围与研究约定](docs/LOCAL_WORKFLOW_SPEC.md)
- [本机验证记录、结果路径和待验收事项](docs/VALIDATION.md)

不触发交易的本地检查：

```powershell
.\.venv\Scripts\python.exe main.py --doctor --offline
.\.venv\Scripts\python.exe -m compileall -q main.py src qmt
uv pip check --python .venv/Scripts/python.exe
git diff --check
```

QMT 接口参考：[迅投内置 Python](https://knowledge.thinktrader.net/docs/python/start_now.html)、[行情函数](https://dict.thinktrader.net/innerApi/data_function.html)、[交易函数](https://dict.thinktrader.net/innerApi/trading_function.html)。
