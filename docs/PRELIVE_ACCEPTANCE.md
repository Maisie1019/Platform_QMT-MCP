# 本地 QMT 实盘前模拟验收主线

本仓库 `quantqmt/` 是日频数据、账户回放、paper、版本清单和准入检查的唯一实现。原 `E:/quantcode/_framework/qmt` 模块为兼容入口，调用安装的同一份实现；工作区既有 `BaseStrategy`、数据缓存与绩效工具继续复用。当前交易规则仅覆盖经确认的股票型 ETF、100 份整手、T+1、0.001 价格刻度；其他资产必须使用对应领域模块，不以代码前缀推断交易规则。

`src/research.py` 保留为理论权重快速研究，不能作为成交验收。旧 MCP paper 账本保留查询和撤单，完整桥接模式拒绝向该旧账本新增/撮合委托。主线使用独立的 `paper_<策略名>_v2.sqlite`，不合并或重置旧资产。

本实现没有真实资金交易模式。`eligible=true` 只表示配置的证据门通过，不代表授权实盘或证明未来收益。

## 安装与代码位置

在本项目目录执行：

```powershell
.\scripts\install-daily-core.ps1
.\scripts\daily.ps1 doctor
```

安装脚本对现有研究环境只做本地 editable 安装，不升级既有依赖。环境缺失时使用 `requirements.daily.lock.txt` 重建。兼容入口更新前会备份代码到工作区私有日志；原始数据、历史结果和账本不被移动。

| 位置 | 职责 |
|---|---|
| `quantqmt/connection.py`、`market.py` | QMT 数据契约、日历、快照导入与哈希/日期/覆盖验证 |
| `quantqmt/engine.py`、`execution.py` | 公共订单规划、容量/现金/整手、原始价格与独立成本 |
| `quantqmt/actions.py` | 登记日权益、除息日应收、到账日现金与份额变化 |
| `quantqmt/storage.py`、`risk.py` | 版本绑定、输入冲突、每日估值、峰值与风险停止持久化 |
| `quantqmt/provenance.py`、`strategy_audit.py` | 代码/配置/数据/环境身份；完整样本、逐前缀及回放实例权重一致性 |
| `quantqmt/account_audit.py`、`acceptance.py`、`evidence.py` | 从成交重建现金和持仓；只消费有哈希及运行身份的验收证据 |
| `quantqmt/services.py` | CLI/MCP 共用工作流，无第二套策略/回测实现 |
| `qmt/etf_bootstrap.py`、`etf_bridge.py` | QMT Python 3.6 显式回调加载器与桥接 |

## 数据准备与离线回放

QMT 恢复后，先使用后文的只读连通检查。新下载需要三只 ETF 的完整交易日历匹配；丢失日期、不合法 OHLC、内容哈希变化或文件日期越界均拒绝。

```powershell
.\scripts\daily.ps1 fetch --start 2024-01-02 --end 2026-10-28 --download
```

日期为示例，结束日必须早于当天。使用返回的 `data` 路径，不能假定下载已经同步完成。

旧历史数据需要导入新快照，保留旧文件：

```powershell
.\scripts\daily.ps1 import-history --data 'E:/quantcode/_framework/data/raw/qmt/20261022_102024_a036f0'
.\scripts\daily.ps1 backtest --data '<新快照目录>' --profile '<本机策略配置.json>'
```

导入只建立内容身份，不能把旧数据自动认证成日历完整或公司行为已处理。报告保存 raw prices、实际份额、现金、应收、手续费、滑点成本和权重前缀一致性结果。`fills.price` 是原始行情参考价；滑点在 `slippage_cost` 中扣除一次，不再把越界的成本代理价当成市场成交价格。

历史成交受前一日和当日成交量的保守上限、参与率、现金及整手约束；不足部分显式记录为未成交。日线成交量仍不是开盘盘口的证明，必须通过真实 paper/柜台观察校准。

## 配置与公司行为

复制 `configs/prelive_etf.example.json` 到工作区本机配置目录，为真实策略设置 `name`、`strategy_factory` 和独立风险/研究阈值。示例的风险和 OOS 阈值保留 `null`，程序会阻断；这些数值不能由工程代码替用户批准。策略输入仍是 `BaseStrategy.generate_weights(returns)`，策略/模型不负责拉行情或连接券商。

逐标的 `instrument_rules` 必须与已复核数据快照一致。当前实现拒绝把普通股票、可转债、跨境/债券 ETF 或期货冒充已验证的股票型 ETF 规则。

`configs/actions_review.example.json` 是复核格式，不是已通过的证明。它必须绑定真实来源文件的 SHA256、覆盖区间、复核人、`APPROVE`、逐标的规则及事件列表。即使事件列表为空，也必须有来源核对。事件格式：

```json
{
  "id": "唯一事件ID",
  "symbol": "510300.SH",
  "record_date": "2024-01-02",
  "ex_date": "2024-01-03",
  "payment_date": "2024-01-05",
  "cash_per_share": 0.1,
  "split_factor": 1.0
}
```

以上数字是格式示例，不能作为实际分红记录。QMT 除权因子可供复核，但不等同于登记日/到账日完整现金事件。缺少权益登记状态或需要碎股/零股结算时明确拒绝，不能虚构现金。确认后生成新快照：

```powershell
.\scripts\daily.ps1 attach-actions --data '<带哈希快照>' --actions-review '<已复核事件文件>' --profile '<策略配置>'
```

## 每日 paper 与执行窗口

主线选用 `session_open_reference`：前一完整交易日信号，下一交易日开盘参考价规划目标，真实首分钟盘口模拟成交。迟于 09:31 的执行或报价被拒绝，不能用 09:35 当前价替代后仍宣称开盘回放一致。历史和 paper 共用订单/资金处理，但盘口成交价可能不同，差异必须留痕、复核和校准。

每日在新交易之前对前一个交易日收盘估值，再运行 paper：

```powershell
.\scripts\daily.ps1 mark-close --data '<昨日已完成且已复核的快照>' --profile '<策略配置>'
.\scripts\daily.ps1 paper --data '<同一快照>' --profile '<策略配置>'
```

前台循环入口提前在 09:20 后准备数据，在 09:30–09:31 尝试一次模拟调仓：

```powershell
.\scripts\start_daily_paper.ps1 -DailyProfile '<策略配置>' -ActionsReview '<覆盖最新已完成日期的复核文件>'
```

未安装后台服务、计划任务或自动启动。终端恢复后仍需跨交易日观察。重复同日相同输入不会重发，输入/版本改变会提示冲突；已完成的收盘记录不可改写，重启可重用同一收盘记录。旧无版本账本不能无审核纳入新主线。

权益高水位、日损/回撤停止状态持久化；触发后阻止新增调仓。恢复必须先核对账务和事件，当前系统不会自动清除停止标志或重发未知委托。组合限额、跨日观察和故障恢复需要真实运行验证，单元测试不替代演练。

## 冻结结果与准入证据

```powershell
.\scripts\daily.ps1 acceptance --run '<新回放结果目录>' --evidence '<证据索引.json>'
```

通过返回 0，证据不足返回 3；未通过不是工具损坏。`configs/prelive_evidence.example.json` 给出索引格式。所有外部证据必须绑定冻结的 `run_identity` 和 `artifact_identity`，并提供文件路径和 SHA256。后者由 `quantqmt.provenance.fingerprint(manifest['artifacts'])` 计算，防止更换输出后沿用旧批准。程序不接受 summary 中自填的 `approved=true` 作为证明。

- 研究：独立复核人及 `APPROVE`，训练截止、逐日 OOS 净收益、预先声明阈值，以及成本压力、延迟、因果性和指标复算的绑定复核工件。行情/模型版本变化后重新核对。
- paper：冻结部署身份下的真实账本、完整交易日历、收盘快照引用及故障演练。默认观察起点为 20 个交易日，可按真实调仓周期增加，不能用合成记录替代。
- 柜台：使用已有 `broker-test/reconcile` 路径取得真实委托/成交和账户快照，覆盖成交、部分成交、撤单、拒单及未知提交后的核对。原始请求/响应/快照随核对结果保存，以重新关联的 deals 确认成交。
- 执行窗口：检查配置一致性，并核对真实 paper 中保留的开盘参考、报价时间和盘口；日频回放通过不等于窗口实测通过。

`reconcile --request-id <ID> --run-identity <冻结身份>` 可绑定实际模拟柜台查询工件。本轮未配置或启用券商模拟账号；`broker_enabled=false` 保持有效。柜台模拟及未来实盘适配是独立验收门。

策略批量 `broker --submit` 必须提供 `--run <合格冻结结果目录>`、`--data <已复核且更新至上一交易日的快照>`，以及对应 `--profile`；外置证据可通过 `--evidence` 指定。程序在访问柜台前检查准入与部署身份，委托前再次校验信号数据和限额。单笔 `broker-test` 用于模拟柜台连通验收，不能替代策略准入。

## QMT 恢复后最后执行的连通检查

先解决用户报告的 Windows 安全限制。在 QMT 模型编辑器使用整个 `qmt/etf_bootstrap.py`，保存、编译并“运行”。这是行情桥接；模型“回测”不是启动方式。新桥接心跳应包含 `bridge_version=20261029.1`。

```powershell
.\scripts\daily.ps1 connectivity
```

只读检查心跳、交易日历、新鲜报价、历史日线和合约/除权能力，保存真实失败和成功结果，不下单。闭市报价不新鲜时该项应失败，不能以电脑时间替代行情时间。原生 QMT 引擎历史回测仍是可选对照，不要求把本地策略改写一遍。

MCP 新增 `backtest_daily_account`、`check_prelive_acceptance`、`check_daily_connectivity`、`rebalance_daily_paper`；总计 17 个工具。重启客户端 MCP 会话后发现新接口。原有理论回测工具保留快速研究用途。

## 开发验证与边界

```powershell
& E:/quantcode/.venv-qmt/Scripts/python.exe -m pytest tests -q
& E:/quantcode/.venv-qmt/Scripts/python.exe -m ruff check quantqmt src/tools/daily_tool.py scripts/link_workspace.py qmt/etf_bridge.py qmt/etf_bootstrap.py
```

测试使用隔离数据和账本；桥接语法/回调/文件锁检查仅是工程证据。实际 QMT 模型、真实新鲜数据、公司行为来源、真实策略 OOS、跨日 paper 和柜台成交必须分别留证。准入报告不会自动启用实盘。

接口依据：[PyPA 项目打包](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)、[迅投行情](https://dict.thinktrader.net/innerApi/data_function.html)、[迅投交易](https://dict.thinktrader.net/innerApi/trading_function.html)。
