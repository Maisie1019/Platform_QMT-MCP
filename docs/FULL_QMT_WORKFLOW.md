# 不使用 MiniQMT 的完整 QMT 工作流

> 2026-10-29 主线已收敛到本项目 `quantqmt/`。实盘前模拟验收、安装、数据迁移、开盘执行窗口及证据要求以 [主线验收手册](PRELIVE_ACCEPTANCE.md) 为准。下文保留原联调过程；旧 paper 账本、旧工具数和当次行情描述不是当前准入状态。新的 QMT 加载器为 `qmt/etf_bootstrap.py`。

本机完整客户端位于 `D:/国金QMT交易端模拟`。本项目现已复用
`E:/quantcode/_framework/qmt/connection.py` 和 `qmt_bridge.py`，通过完整 QMT 的内置
Python 接口读行情，再通过本地文件请求/响应交给 MCP。无需启动 MiniQMT。

本项目 `config.local.json` 已设置 `market.backend=qmt_bridge`，`trading.mode=paper`。
公共配置保留可选的 `xtquant` 后端。重新启动 Codex/Claude 的 `quant-qmt` MCP 进程后生效。
桥接脚本在 QMT 自带 Python 环境执行，MCP 使用项目 `.venv`；两者无需使用相同解释器。

2026-10-22 实际联调已完成：三只 ETF 真实报价、2024-01-02 至 2026-10-21 每只 676 条日线、
三 ETF 下一日开盘回放、MCP 单 ETF 权重回测，以及 100 份 `510300.SH` 本地 paper 买入成交。
本地账本现在持有该 100 份测试仓位，当前未到 T+1 可卖日期。
券商模拟柜台仍未配置/绑定账号，QMT 原生回测引擎尚未由界面运行验收。明细见 `VALIDATION.md`。

## 1. 在已登录 QMT 中启动行情桥接

1. 打开“模型研究”，新建 Python 模型，命名 `QuantCodeBridge`。
2. 将以下加载器粘贴到模型编辑器，保存、编译。

```python
_bridge_path = 'E:/quantcode/_framework/qmt/qmt_bridge.py'
with open(_bridge_path, encoding='utf-8-sig') as _bridge_file:
    exec(compile(_bridge_file.read(), _bridge_path, 'exec'), globals())
```

3. 默认品种选 `510300.SH`，周期选“日线”，点击“运行”。这是启动行情桥接模型。
4. 在本项目目录执行：

```powershell
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py --quote 510300.SH
```

`bridge.ready=true` 说明模型心跳正常；仍需查询实际行情确认数据服务可用。
`market_connected` 对桥接后端表示桥接连接状态，不表示已经收到新鲜的交易报价。
若仍为 false，查看 QMT 模型输出窗口，确认模型没有停止或报错。
单纯登录 QMT 不会自动运行桥接模型。

## 2. 从 AI 查询行情并本地回测

重启 MCP 后，可依次要求 Codex/Claude 调用：

- `get_system_status`：确认后端为 `qmt_bridge`，桥接心跳正常。
- `get_quote("510300.SH")`：核对实际报价时间、买一和卖一。
- `get_market_history("510300.SH", "2024-01-02", "2026-10-20", download=true)`：下载/导出日线。
- `backtest_strategy(prices_csv=上一步返回的csv_path, symbol="510300.SH")`：本地日频权重研究回测。

历史数据下载可能异步完成；首次读不到数据时，先在 QMT 的“操作→数据管理”补齐日线，
再查询。这里的日期只是固定示例，可改成需要的历史区间；日频研究应使用已完成的交易日。
桥接目前仅提供不复权日线，默认标的为 `510300.SH / 510500.SH / 159915.SZ`。
标的白名单来自 `E:/quantcode/_framework/configs/qmt.json`，不能通过 MCP 查询参数扩大。
行情时间兼容 QMT 的毫秒 `time` 和字符串 `timetag`；缺失时间不会使用电脑时间冒充。

已有统一策略框架还支持更接近交易约束的历史数据回放：

```powershell
& E:/quantcode/_scripts/qmt.ps1 fetch --start 2024-01-02 --end 2026-10-20 --download
& E:/quantcode/_scripts/qmt.ps1 backtest --data '上一步返回的数据目录'
```

它使用 BaseStrategy 权重、下一日开盘价、整手、现金和 T+1 约束；具体规则见
`E:/quantcode/_framework/docs/qmt_local_workflow.md`。它与 QMT 内置历史回测引擎分别产生结果。

## 3. 在 QMT 内执行原生历史回测

本项目提供 `qmt/native_ma_backtest.py`：沪深 300 ETF 的 5/20 日均线示例。
它在上一交易日收盘后计算信号，在当前日开盘价调用 QMT 的回测专用 `order_shares`，
使用 `testS` 虚拟账户，每次开仓 100 份。卖出以引擎返回的可用持仓为限。
该脚本在初始化和每次处理 K 线时检查历史回测标志；“运行”或“模型交易”会被拒绝。
本机内置 Python 3.6.8 缺少 pandas，示例优先使用 `get_market_data_ex_ori` 原始接口，
兼容行数组、行字典和列数组；转换及信号逻辑已在该解释器中用真实下载数据验证，
验证时使用的 ContextInfo/下单函数是测试替身，未调用真实回测引擎或柜台。

新建另一个 Python 模型 `QuantCodeNativeMA`，粘贴：

```python
_model_path = 'E:/tools/Platform_QMT_AI_MCP/Platform_QMT-MCP/qmt/native_ma_backtest.py'
with open(_model_path, encoding='utf-8-sig') as _model_file:
    exec(compile(_model_file.read(), _model_path, 'exec'), globals())
```

先下载 `510300.SH` 日线，再设置默认品种 `510300.SH`、日线、副图模式和历史日期区间。
在 QMT 回测设置中配置初始资金、佣金及其他可用成本参数，然后点击“回测”。
结果、成交和净值由 QMT 引擎产生；本项目离线检查不能代替这一步。
这是固定 100 份仓位的接口示例，未实现复权、分红再投资或策略参数优化，不构成策略推荐。

## 4. 本地模拟与券商模拟账户

MCP 的 `place_order / get_account / match_paper_orders` 当前使用本项目的本地 SQLite paper 账户。
它现在可以使用完整 QMT 桥接报价；新委托仍要求交易时段内的有效、足够新鲜的买卖盘口。
收盘后可查询历史和已有账户，但不能用收盘报价验证盘中模拟成交。

如需向 QMT 券商模拟柜台发送委托，使用已有工作区流程：

```powershell
& E:/quantcode/_scripts/qmt.ps1 configure-sim --account-id '已确认的模拟账户'
& E:/quantcode/_scripts/qmt.ps1 doctor
& E:/quantcode/_scripts/qmt.ps1 account
& E:/quantcode/_scripts/qmt.ps1 broker
```

配置后需将桥接模型添加到 QMT“模型交易”并绑定同一模拟账户；具体步骤和显式提交命令见
`E:/quantcode/_framework/docs/qmt_local_workflow.md`。`broker` 默认只预览。
本项目的 `trading.mode=qmt_simulation` 仍对应外部 XTQuant Trader 接口，不能用于这个完整 QMT 桥接流程。
两套本地 paper 账本独立，使用其中一套持续跟踪，不能混为同一账户。

QMT 界面的“模拟信号模式”只显示信号；账户属于模拟柜台还是资金实盘，是另一个独立设置。
安装目录含“模拟”不能单独证明账户性质。券商成交以委托/成交查询结果为准。

## 验收边界

代码验证包括桥接离线错误、后端路由、报价时间解析、历史来源标记和回测示例的安全边界。
完整 QMT 内的加载器必须由用户在模型编辑器启动；本机尚无桥接心跳时，不应报告行情已接通。
原生回测和券商模拟柜台交易只有在对应 QMT 运行结果可核验后，才能视为完成实际验收。

官方接口依据：
- https://knowledge.thinktrader.net/docs/python/start_now.html
- https://dict.thinktrader.net/innerApi/data_function.html
- https://dict.thinktrader.net/innerApi/trading_function.html
