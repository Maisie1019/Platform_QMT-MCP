# 商品 QIS 迁移知识库

本目录是迁移工作的唯一索引；代码事实、待办和经验保存在这里，不再散建 memory 文件。

- [迁移规格与验收](MIGRATION.md)：用户选择、模块边界、风险与阶段进度。
- [验证结果与 QMT 排障](VALIDATION.md)：离线报告、命令、真实运行证据和当前中断点。
- 源研究：`E:/QuantCode/【期货日频】中金商品QIS指数 202610`，只读基准 `v6 / oi`。
- 私有证据：仓库 `logs/qis_migration/`，包含审计、回放和运行报告，不提交账号或原始数据。

## Skills 索引

规范来源为 `E:/Skills`，入口是
[`skill-router`](E:/Skills/00_skill_router/agent-playbook/skills/skill-router/SKILL.md)，
按 `SKILL_REGISTRY.md` 与 `SKILL_LIST.md` 解析；客户端发现目录不作为另一套规范来源。
当前阶段是 QMT 运行排障与行情数据核验，本轮已完整读取以下规范及所需资源：

| Skill | 规范路径 | 实际复用 |
| --- | --- | --- |
| `quant-software-architecture` | `E:/Skills/03_research_specification/quant-software-architecture/SKILL.md` | 沿用现有 gateway、传输与校验边界，无新框架或脚手架 |
| `quant-research-workflow` | `E:/Skills/03_research_specification/quant-research-workflow/SKILL.md` | 阶段证据与回顾映射到本目录现有规格、验证记录 |
| `debugging-and-error-recovery` | `E:/Skills/03_research_specification/01_agent_coding_rules/agent-skills/skills/debugging-and-error-recovery/SKILL.md` | 先保存原始响应，复现身份误报，再加回归并实机复验 |
| `ml4t-validate-data` | `E:/Skills/000_skill_upstream/ml4t-skills/data/validate-data/SKILL.md` | 复用原始数据协议，区分检索、报价、交割及到期时钟；不填造可执行行情 |

之前阶段的相关技能与边界：

| Skill | 用途 | 本次边界 |
| --- | --- | --- |
| `vault-query` | 检索本地材料并阅读原文载荷 | Obsidian 原始证据只读；标题不能当结论 |
| `quant-research-workflow` | 固定信号、数据时间与收益口径 | 指数复现与可交易账户分开验收 |
| `quant-research-reviewer` | 确定性资产分类、泄漏扫描和独立复算 | 扫描通过不能代替运行时验证 |
| `spec-driven-development` | 先明确边界和验收，再实现 | 2026-10-22 用户已认可 v6 与分阶段模块方案 |
| `incremental-implementation`、`test-driven-development` | 小步实现、故障复现和回归 | 每阶段留下命令与证据 |
| `git-workflow-and-versioning` | 原子提交与远端同步 | 不上传私有研究数据、账户及日志 |
| `debugging-and-error-recovery` | 保存原始故障、缩小问题并增加回归用例 | 模型启动、行情可用、账户可用分别验证 |

## 已确认的合作约定

- 先完成模拟柜台验收；本轮不进行真实资金交易。
- 用户确认拥有期货模拟账户及权限；账号、绑定状态和实际可交易合约仍需运行时核验。
- 重要设计取舍及时沟通，子任务必须汇总检查；不以自动化替代用户参与。
- 优先复用已有数据和传输工具；期货账户模型独立于 ETF 现金/T+1 模型。
- 注释说明金融含义、时间边界和故障恢复；不创建没有实际消费者的抽象层。

## 经验记录

1. `daily_positions` 是指数复制底表，不能直接当可成交指令；必须审查手数比例与名义权重的区别。
2. 心跳在线、API 调用返回和成交确认是三个不同证据等级。
3. 历史样本尾部不能自动向未来延续；每日运行必须有当期合约、完整数据及有效交易日。
4. QMT 内置模型使用显式生命周期回调，动态实现放入独立命名空间；不能覆盖原 ETF 模型的全局状态。
5. 先查询客户端真实合约再配置白名单；非空字典和 API 无异常都不能代替有效的金融字段。
6. 持久化批次的输入指纹包含数据、单位修正规则及实现代码；实现改变后不能误认作同一验收批次。
7. 客户端提供期货菜单、返回主力代码和非零最新价，仍可能只是在读旧模拟快照；必须核对具体合约的报价日期，不能用心跳日期代替行情日期。
8. GUI 的代码、显示名称和底部日期是不同字段；月连续名称不构成唯一合约身份，具体月份也不证明行情新鲜。应同代码、同通道、同时间对照。
9. 官方示例及真实响应中的交易所元数据可采用全称；只规范化已知市场别名，不放宽品种、月份或账户核验。

## 2026-10-23 回顾

- 预期与实际：期货入口日志应有两个专属标记；再次出现通用日志时，独立心跳确实已停。新建明确命名的 QMT 模型后恢复，不将原因武断归于缓存。
- 数据缺陷与修复：元数据市场命名与查询后缀不同导致误报；回归用例及真实 QMT 对照证明修复有效。报价依旧陈旧，数据门禁未通过。
- 复用与增量：复用传输、详情和报价校验，仅扩展 `inspect_market()`；测试 59 项通过，四组八代码的原始证据保存在忽略目录。
- 下一实验：读取 GUI 同一行逐笔日期，与全推缓存核对；如确有差异，再定位行情中心与交易中心通道。验收要求有效具体月份、可信生命周期及当期行情分别成立。
- 可复用候选：多时钟、原始证据及最小复现规则已有上述排障与数据校验规范覆盖；本次市场命名经验暂保留项目内。决定为 **reuse; no skill change**，不在技能库保存客户端状态、私有响应或未经独立验证的通用结论。
