# 本机接入验证记录

初次接入：2026-10-21；完整 QMT 适配复核：2026-10-22，时区 Asia/Shanghai。

## 最新实测：2026-10-22 完整 QMT 已接通

- 10:19 起实际 `doctor` 返回 `bridge.ready=true`、QMT Python 3.6.8、
  `simulation_runtime=true`；三只 ETF 报价及盘口时间在交易时段正常更新。
- 成功从完整 QMT 下载 2024-01-02 至 2026-10-21 日线，
  `510300.SH / 510500.SH / 159915.SZ` 各 676 条，未加入当天未完成日线。
  数据目录：`E:/quantcode/_framework/data/raw/qmt/20261022_102024_a036f0`。
- 工作区 BaseStrategy 等权示例完成下一日开盘回放，含佣金、最低费用、滑点、整手和 T+1。
  生成 1,837 笔回放成交、0 条拒单，结果目录：
  `E:/quantcode/_framework/backtests/results/qmt/20261022_102112_776673`。
  其中 `report.md / summary.json / equity.png / fills.csv / signals.csv` 可复核。
- 真正启动 MCP 子进程并完成 13 个工具的发现，依次通过状态、三 ETF 实时报价、日线导出、
  单 ETF 均线权重研究回测、账户查询及本地模拟委托；工具调用后协议和进程退出正常。
  MCP 研究报告：`E:/quantcode/_framework/backtests/results/qmt/20261022_102329_41f2888d/report.json`。
- 默认本地 paper 账户由 100 万元、零仓位变为持有 `510300.SH` 100 份。
  10:23:33 买入模拟成交价 4.139 元，佣金 5 元，现金 999,581.10 元，可卖数量 0（T+1）。
  委托 ID 为 `PAPER_e9c5924a42f54dd8a641f66c8d2e4bc6`。这是本地盘口撮合，未发往券商。
  整体证据：`E:/quantcode/_framework/backtests/results/qmt/integration_20261022_102333/mcp_live_validation.json`。
- 原生回测示例已改用原始数据接口，绕过本机缺失 pandas 的封装；
  QMT 自带 Python 3.6.8 上 11 项原始格式、时间、未来行过滤、错误拒绝、信号和去重检查通过。
  使用真实下载日线与模拟 ContextInfo/交易回调，未声称执行过 QMT 原生历史回测引擎。
  证据：`E:/quantcode/_framework/backtests/results/qmt/native_runtime_963eeeb2ce.json`。
- 最新工作区 `test_qmt.py`、`test_qmt_bridge.py` 共 24 项测试通过；Python 编译及 diff 空白检查通过。
- 尚未完成：QMT 原生“回测”界面运行，以及券商模拟账号绑定/委托/成交回报。
  最新心跳仍为 `model_bound=false / broker_enabled=false`，不能把本地 paper 成交当成柜台成交。

以上结果用于工程链路验收。示例标的固定、不复权、未计分红/拆并份额或盘口排队，未据此评价策略收益。
以下为先前离线适配及初次接入记录，其中“桥接未启动”描述的是当时状态。

## 2026-10-22 完整 QMT 适配复核

- 本机 MCP 行情后端已切换为 `qmt_bridge`，复用工作区现有桥接，保持本地 paper 交易模式。
- 24 项临时自动检查通过：桥接后端不加载 XTQuant、离线错误、心跳失效、历史路由、白名单、
  复权限制、时间缺失/非法时间拒绝、毫秒/字符串时间和 NumPy 盘口、配置校验、券商路由限制。
  还检查了原生示例的 Python 3.6 语法、非回测运行拒绝、日线/主图校验、上一日信号和当日开盘、
  同根 K 线去重、可用持仓卖出、T+1 限制及虚拟账户查询失败。
- 工作区既有 `test_qmt_bridge.py` 与 `test_qmt.py` 共 15 项测试通过。
- 真正启动 MCP 子进程，发现 13 个工具，调用状态诊断、离线报价错误、跳过连通检查后再次列出工具，
  协议和子进程退出正常。未写入假心跳、未提供虚构行情、未提交委托。
- 增加 `qmt/native_ma_backtest.py` 及加载步骤。示例仅做历史回测，固定 100 份仓位；
  离线测试中注入的 ContextInfo 和交易函数是测试替身，不代表 QMT 原生引擎已执行。
- 最新实际诊断仍为 `bridge.ready=false`、`QMT bridge not started`。完整 QMT 已由用户登录，
  尚需在模型编辑器运行桥接加载器，再验收实际行情、原生回测及模拟柜台成交。

操作步骤见 `FULL_QMT_WORKFLOW.md`。以下保留初次接入验证记录；当时关于极简版的限制
仅描述外部 XTQuant 路线，完整 QMT 的内置 Python 桥接现已提供另一条路径。

## 已通过

- 32 项临时自动检查：30 项组合检查，加挂单风险及 tick 订阅两个回归检查。
- 检查涵盖信号滞后、首笔/退出费用、漂移换手、非法权重/价格/费用、稀疏调仓、日期及列匹配、
  配置优先级、路径限制、禁止 live 模式、模拟账户声明、CSV 缺失政策、原始文件保护、输出唯一性、
  策略只保存不执行、模拟资金、持久化、T+1、显式 T+0、过期报价、闭市、冻结、撤单、到期、
  后续撮合、盘口不重复使用、两个客户端并发、单笔/持仓风险限额和不支持的品种。
- 使用真正的 MCP stdio 客户端从 `E:/quantcode` 启动服务器，完成初始化及 13 个工具的发现和调用。
- 同时启动两个服务器进程，查询到相同的 SQLite 账户；实际 SDK 导入、连接失败、错误工具调用、
  后续工具列表及进程退出均能完成。SDK 原生 stdout 已与协议通道隔离，退出时不再破坏 JSON-RPC。
- Codex `mcp get quant-qmt` 显示已启用；Claude `mcp get quant-qmt` 显示 Connected。
- 比较安装前备份，两个客户端原有 MCP 配置均保留。
- Python 编译检查、`git diff --check` 和 `uv pip check` 通过，90 个环境依赖相容。
- 原项目没有已跟踪的测试源码，临时检查在隔离目录运行，未向研究目录加入测试数据或修改原始数据。

## 本地真实数据的完整接口验证

数据源：

`E:/quantcode/【多资产低频】EWMA全天候策略 202507/Code AllWeather-main/data/9ETF_data.csv`

通过 MCP 整理 time/code/close 长表，将 XSHE/XSHG 后缀映射为 SZ/SH。
数据共 1212 个日期，其中 591 日缺少至少一个标的，显式选择共同日期后保留 621 日。
剔除清单及原始 CSV 的 SHA256 均保存在整理后价格的 JSON 侧车中；事后再次检查原文件哈希未变。

通过工作区原有 `EqualWeightStrategy.generate_weights` 导出目标权重，再通过 MCP 回测。
最终共同样本为 2023-06-13 至 2025-12-31，共 9 只 ETF。

| 内容 | 文件 |
| --- | --- |
| 整理价格 | `E:/quantcode/_framework/data/processed/qmt/prices_9519774ddaa4.csv` |
| 原策略导出权重 | `E:/quantcode/_framework/data/processed/qmt/framework_equal_weight_8cdd7f1a.csv` |
| 回测报告 | `E:/quantcode/_framework/backtests/results/qmt/20261021_164314_aa80a562/report.json` |

报告目录还包含 prices、weights、exposure、daily 四份 CSV。
本次目的为验证工作流；原始 close 的复权、分红、历史样本选择和交易可实现性没有独立审计，未据此评价策略。

## 模拟账户及仍需完成的外部步骤

本地 paper 账户已创建：初始资金 1,000,000 元，持仓 0，订单 0。没有向 QMT 提交任何委托。
XtMiniQmt 程序入口已打开，但检查时行情仍未连接，券商模拟账号未填写。

初次接入采用外部 XTQuant 路线，需要极简客户端登录及对应 userdata；当前本机改用完整 QMT 桥接。
当前发现完整客户端 `userdata`，没有发现 `userdata_mini`；目录需要以登录后的客户端配置为准。
登录后可验证行情读取、历史下载和券商模拟账户查询；模拟委托的成交验证应在合适的交易时段进行。

本地 paper 资金、订单和盘口相关检查使用隔离临时报价及账本；未声称已经完成真实 QMT 撮合验证。
上述 2026-10-21 报告为日频目标权重研究。2026-10-22 已补齐原生历史回测示例，
仍需在 QMT 界面点击“回测”完成实际引擎验收；未新增自动策略调度。

## 可复查的命令

```powershell
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py --doctor --offline
codex mcp get quant-qmt
claude mcp get quant-qmt
uv pip check --python .venv/Scripts/python.exe
.\.venv\Scripts\python.exe -m compileall -q main.py src scripts
git diff --check
```
