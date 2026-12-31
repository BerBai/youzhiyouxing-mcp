# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 格式，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [1.10.0] - 2026-12-31

### 新增

- 账户删除正式接口（脚本层，不进 MCP）：`abook_config.py delete`
  删投资记账资产（设置弹窗 `delete_account`，cid=1）、
  `cell_config.py delete` 删资产盘点格子（配置弹窗 `delete_cell`，
  组件号从 diff 解析）。2026-12-31 一次性测试账户实测：空账户与
  有余额+多条记录两种站点都不拦截、不要求先清零或归档，删除连
  历史一起清且不可恢复。护栏：双确认（`--confirm
  --confirm-again`）+ `--expect-name` 与删前读回名称逐字核对 +
  删后读回确认消失 + 写 op_log，记账资产删除后同步清理本地
  `account_map.json` 缓存条目与别名；`--dry-run` 只读回核对不
  发送删除。纯逻辑在 `src/yzyx/account_delete.py`，新增离线
  测试 13 个。

## [1.9.0] - 2026-12-31

### 新增

- 渠道检测正式接口：CLI `yzyx channels <账户>` 与 MCP 只读工具
  `yzyx_channels`（经 `scripts/abook_channels.py` 子进程，复用
  `account_map.probe_form` 探测）。返回表单形态（total 单金额 /
  composition 多渠道带顺序）、币种，并与本地账户映射缓存比对
  返回 stale/diff；默认只读不写任何东西，`--refresh` /
  `refresh=true` 把实时结果写回本地缓存（保留 name/cell_id、
  缴存类 kind 不覆盖、渠道别名同步重建，写后读回核对）。
  纯逻辑在 `src/yzyx/channels.py`，新增离线测试 8 个。
- 渠道增删正式接口（CLI/脚本层，不进 MCP）：站点无删/加渠道
  按钮，编辑最新 TOTAL_ASSETS 快照时省略渠道行保存即删渠道
  （实测），带上新渠道行保存即可加渠道（实测）。`yzyx channels
  <账户> --delete-channel <名>`（金额须为 0、真保存双确认）、
  `--add-channel <名> --channel 名=金额...`（新拆分合计须与
  现快照严格相等、已有渠道不能少、真保存一次确认）；两者
  `--dry-run` 只定位最新快照、过护栏并走 validate_form 不
  保存，真保存后 fresh 重探确认、刷新本地缓存并写
  edit_log/op_log。新增离线测试 8 个。

- 现金流按年读取补齐：`scripts/cashflow.py` 改读带 year 参数的
  主页，任意年份的年度汇总、支出预算追踪与收入追踪（12 个月卡
  状态：未记录 / 待记录 / 未来 / 已记录）均可读；无汇总年份回退
  明细页预估口径。
- 心理账户↔现金流推演脚本 `scripts/goals_cashflow_forecast.py`
  （只读）：所需月供合计 vs 月结余覆盖率，叠加一次性/定期支出
  看最低点与断档月；工资默认取收入追踪实际月均，起始现金=
  人民币流动资金−负债（外币单列不混算）。新增离线测试。

## [1.8.3] - 2026-12-03

### 变更

- 开源卫生：`abook_contrib_watch` 的账户显示名改从本地
  `data/account_map.json` 读取（缺失时回退显示账户 id 本身），
  代码不再硬编码任何账户 id 与名称的配对；`abook_edit_record`
  用法示例全部换为示例值。仓库历史已同步重写清理（提交 hash
  变更，内容与版本对应关系不变）。

## [1.8.2] - 2026-12-03

### 修复

- 转出记录读回误报：`abook_record` 的 `_has` 按字段元组精确
  匹配，而站点把转出行的类型与渠道拼在一个单元格里显示
  （如「转出 · 示例渠道」）、且转出金额显示为负数，导致记录
  已落账却报 "added but not found on re-read"。改为按整行
  子串匹配、金额允许负号；新增 2 个单测覆盖拼合单元格与
  负金额形状。

## [1.8.1] - 2026-12-02

### 新增

- 统一本地操作日志 `src/yzyx/op_log.py`：所有写路径在最终结果
  确定后往 `data/op_log.jsonl`（gitignore、不进仓库）追一条，
  字段含时间（+08:00）、来源（脚本名；经 MCP 桥调用时由
  script_bridge 以环境变量注入 `mcp:<工具名>`）、动作、目标
  （账户/格子 id + 名称）、关键参数与结果（ok/skipped/error +
  读回摘要）。接入点：abook_record、abook_update_assets、
  abook_contrib（按账户逐条）、abook_config（set/archive/
  unarchive）、cashflow_write（set/create/delete）、goals_write
  （create/edit/delete）、insurance_write（validate-only 亦记、
  注明未提交）、cell_create、cell_config、盘点 update
  （live.update_cell_record，CLI 与 MCP yzyx_update_cell 同路径）；
  abook_edit_record 保留原 edit_log.jsonl 细账的同时也往总账
  追一条。日志写入失败只提示 stderr、绝不拖垮主操作；MCP 侧
  不重复记账（桥落账即覆盖）。新增离线测试 4 个。

## [1.8.0] - 2026-12-02

### 新增

- 月度财务简报 `scripts/monthly_report.py`：按月聚合归因
  （abook_attribution）、趋势（abook_trend）、绩效
  （abook_performance）、现金流预算（cashflow）与巡检信号
  （abook_watch.compute_signals 纯函数现算，只读本地状态文件
  区分新/已知信号，不写状态、不种基线），拼成一页 Markdown
  简报，含「Δ = 净流入 + 快照调整 + 期初项」恒等式校验；
  支持 `--month YYYY-MM`（默认上个月）、`--from-backup` 离线
  模式与 `--json`。MCP 新增 `yzyx_monthly_report` 工具
- MCP 写扩容第二波（19 → 28 工具中的写部分）：
  `yzyx_cashflow_write`（现金流预算项 list/show/set/create）、
  `yzyx_goals_write`（心理账户 list/show/create/edit）、
  `yzyx_abook_config`（投资账户设置 show/set、归档/取消归档）；
  cashflow_write / goals_write / abook_config 三脚本补 `--json`
  模式（不套用本地默认配置，参数须显式给出，防串账）
- 现金流预算项与心理账户的脚本层 delete 子命令
  （cashflow_write delete 走 delete_cell 事件、goals_write
  delete 走 delete_account 事件；均须 --yes、写后读回核对；
  按既有政策不进 MCP）
- 未来现金流推演 `scripts/cashflow_forecast.py`：起始可用现金、
  月工资、月日常支出，叠加一次性事件（月份=金额，可多次）与
  定期月支出（起始月=金额，可多次），逐月输出月初/收入/支出/
  月末余额并标出最低点月份与月末为负的月份；纯本地计算不连
  站点，支持 `--json`。MCP 新增 `yzyx_cashflow_forecast` 工具
- 运维只读进 MCP：`yzyx_audit`（全量对账）、`yzyx_watch`
  （异常巡检，只读模式）、`yzyx_attribution`（资产归因）、
  `yzyx_trend`（月度净值趋势）。为此 `abook_audit.py` 重构为
  run_audit 结构化计算 + 文本/JSON 双渲染（`--json` 模式下
  出报告即退出 0，硬不一致看 hard 字段，读取失败仍退出 2）；
  `abook_watch.py` 新增 `--read-only`（不写状态文件、不种
  基线）与 `--json`

### 说明

- MCP 工具总数 19 → 28（新增 9 个）；删除类操作仍只在脚本层，
  MCP 不提供删除工具的政策不变

## [1.7.0] - 2026-12-02

### 新增

- 现金流预算写入 `scripts/cashflow_write.py`：预算项即 cashflow
  明细页 LiveView 上的 cell——list/show 读取、set 改金额/名称/频率
  （全字段回填 + validate + update_cell）、create 按品种新建
  （pick_variety → create_cell）；写后静态读回核对（实测改值往返
  与新建+删除测试项均通过）
- 心理账户新建/编辑 `scripts/goals_write.py`：create 走模板选择
  （open_creation → select_goal → save_form），edit 走
  pick_config（cid=2 打开、表单自身 cid=3 提交，拿错直接
  phx_error）；备忘是 textarea、值藏在 diff fragment 里，解析
  不全时自动中止编辑防清空（实测新建/编辑/删除测试账户全程通过）
- 保单新增 `scripts/insurance_write.py`：open_asset_creation →
  insurance[...] 表单全字段回填 + validate_form +
  create_insurance；`--validate-only` 只校验（实测校验通过，
  提交路径未真写，与 v1.4 的 TRANSFER 新类型同口径）
- 投资账户归档/取消归档：`abook_config.py` 新增 archive /
  unarchive 子命令（设置弹窗内 archive_account /
  unarchive_account 点击事件；归档态以账户页「已归档」徽标读回
  核对；实测东方证券归档→取消→再归档往返通过）
- MCP 写扩容（17 → 19 工具）：`yzyx_add_record`（记流水，
  经 abook_record.py --json 桥，去重返回 skipped、落账返回
  added+金额）与 `yzyx_update_assets`（更新资产总额快照，
  经 abook_update_assets.py --json 桥）；两个脚本的 --json 模式
  不套用 local_config 默认账户/渠道，防串账（实测均通过）
- `scripts/abook_contrib_watch.py`：缴存类账户漏记检测——只盯本地
  配置 contrib 数组里的账户，按月判断覆盖（当月有投入或金额快照
  任一即算已记），缺一个月单独成信号；状态文件
  `data/contrib_watch_state.json` 去重，同一漏记只首次报 NEW

## [1.6.0] - 2026-12-02

### 新增

- `scripts/abook_edit_record.py`：投资记账已有记录的定位 / 查看 /
  修改 / 删除（站点编辑弹窗同一通道）

### 政策变更

- 修改与删除不再全面禁止（2026-12-02 修订）：修改需一次人工确认
  （`--confirm`），删除需两次人工确认（`--confirm --confirm-again`），
  每次操作（含改前/改后值与结果）追加写入本地操作日志
  `data/edit_log.jsonl`（gitignore）；盘点格子写入通道的事件白名单
  与 MCP 无修改/删除工具这两点不变

## [1.5.0] - 2026-12-02

### 新增

- `scripts/abook_search.py`：全局记录搜索（关键词/金额/日期/类型，
  数据源为最近一份全量备份）
- `scripts/abook_performance.py`：逐账户绩效——XIRR（端点法，首个
  快照高出流量部分计期初投入）、时间加权收益率、累计收益与快照
  调整单列；`--benchmark` 附沪深300同期涨幅（腾讯行情，失败跳过）
- `scripts/goals_forecast.py`：心理账户达成预测（目标金额由进度
  反推并标注约数、达标所需月供、按本月变动外推的预计达成日，
  `--monthly` 可覆盖推算速度）
- 汇率折算：新增 `src/yzyx/fx.py`（Frankfurter 主源、er-api 备源）；
  `cell_members.py` 与 `four_money.py` 加 `--fx` 给出折人民币口径
- MCP 工具扩至 17 个：新增 yzyx_search、yzyx_performance、
  yzyx_goals_forecast；yzyx_members / yzyx_four_money 加 fx 参数

### 说明

- 资产月历（balance_calendar）的总数是站点已折算成人民币的口径
  （Pai 2026-12-02 确认），无需再折算；本版折算只补在站点未折算的
  分成员与四笔钱两处

## [1.4.0] - 2026-12-01

### 新增

- MCP 工具扩至 14 个：新增 8 个只读工具（yzyx_account 单账户明细、
  yzyx_groups_detail 分组明细、yzyx_cashflow 现金流、yzyx_members
  分成员、yzyx_calendar 资产月历、yzyx_four_money 四笔钱、
  yzyx_goals 心理账户、yzyx_insurances 保单），经新增的
  `src/yzyx/script_bridge.py` 以子进程调用 scripts 的 --json 模式，
  原样复用脚本的连接/锁/并发口径
- `scripts/abook_record.py` 支持 `--type TRANSFER_OUT`（转出，字段
  同投入）与 `--type TRANSFER_TO`（转到，带 --to-account 与可选
  --to-amount 支持跨币种到账差额）；去重与读回验证按记录类型匹配。
  两种新类型的表单已经服务端 validate_form 实测无误；保存路径与
  投入共用同一提交机制，首次真实使用时由流程自带读回验证兜底

## [1.3.0] - 2026-12-01

### 新增

- `scripts/cashflow.py` 支持 `--year`：明细页带 year 参数可静态读
  任意年份（实测 2025 有数据、2027 空预算优雅输出），多年逗号分隔
  逐年输出；非当前年的汇总改从明细页「收入预估/支出预估」解析
- 资产月历报表 `scripts/balance_calendar.py`：按分类的当前金额、
  年度增减与逐月金额（静态页固定全部成员+当前年，切换需 LiveView）
- 四笔钱报表 `scripts/four_money.py`：三类汇总/占比/逐项资产
- 心理账户报表 `scripts/goals_report.py`：金额、本月变动、目标
  时间、进度（关联账户明细为点选交互，未覆盖）
- 保单报表 `scripts/insurances.py`：份数、年保费、清单（列表口径）
- 投资分组明细 `scripts/abook_groups_detail.py`：分组页 LiveView
  导航 diff 给出本组成员行数据（名称/币种/余额/累计收益）；
  已归档账户不在成员名单内（其金额仍可能计入分组总资产）

## [1.2.0] - 2026-12-01

### 新增

- 投资账户设置脚本 `scripts/abook_config.py`：查看/修改账户设置
  （名称、备注、四笔钱、币种、期限、预期年化、所属分组、视角）。
  实测两个坑已写进脚本：先 validate 再 update 不生效（直接提交）；
  部分提交会清空所属分组（必须全字段回填，解析不全一律中止）
- 对账差额标注 `scripts/audit_notes.py` + `scripts/abook_notes.py`：
  按 (账户, 日期, 差额) 标注已知差额（acknowledged / explained），
  `abook_audit.py` 对已标注差额单列展示、不计硬信号，
  `abook_watch.py` 不再为已标注差额产生新信号；标注文件本地存放、不入库

## [1.1.1] - 2026-12-01

### 变更（请求收敛与令牌安全）

- 跨进程串行锁：同一 Cookie 文件同一时刻只允许一个进程使用
  （锁文件在 Cookie 旁，等锁超时 120 秒放弃并提示），避免多进程
  并发使用同一令牌时回写互相覆盖出已作废的令牌
- 鉴权失败保护：被重定向/未登录的响应不再吸收 Cookie、运行结束
  不回写文件，避免匿名会话键污染本地凭证
- 全量类脚本并发由 5 降到 2（盘点分类页抓取 3），`abook_scan`
  默认并发改为 2；全量翻页与最近记录翻页均加随机间隔

## [1.1.0] - 2026-12-01

第三档：集成与观测能力补齐。

### 新增

- MCP 资源：`yzyx://overview`、`yzyx://inventory`、`yzyx://groups`
  与模板 `yzyx://cell/{cid}`，内容与对应工具一致，供其他 Agent
  直接引用快照
- 记录 CSV 导出 `scripts/abook_export_csv.py`：按账户导出历史记录
  （快照行含各渠道金额），支持在线与 `--from-backup` 离线导出
- 月度净值趋势 `scripts/abook_trend.py`：月末总余额、净流入、
  快照调整与累计净流入；`--income-monthly` 给出时附储蓄率
- 异常巡检 `scripts/abook_watch.py`：关联格不一致、缴存分段差额、
  久未更新三类信号；基线存本地状态文件，只报告新信号

### 改进

- 分成员报表 `scripts/cell_members.py` 深化：新增各成员占总净值
  比例与 `--detail` 逐格明细（按金额排序、标注久未更新天数）

## [1.0.0] - 2026-12-01

第二档完成：分析类功能齐备，版本升至 1.0.0。

### 新增

- 年度现金流报表 `scripts/cashflow.py`：预估结余/收入/支出/储蓄率、
  收入与支出构成（按月/年频率年化并与预估总额交叉核对）、支出类
  本月预算追踪（已支出/月度预算/剩余）；当前年份、静态读取
- 分成员报表 `scripts/cell_members.py`：按家庭成员汇总资产盘点
  （分类小计、负债、人民币净额与格子数；外币格子按币种单列不折算）
- 资产归因 `scripts/abook_attribution.py` 已于 0.5.0 提前交付

## [0.5.0] - 2026-12-01

### 新增

- 对账脚本 `scripts/abook_audit.py`：按创建时间顺序重放全部投资账户
  历史，校验关联盘点格子余额、缴存类账户的快照分段差额，并列出久未
  更新清单；硬信号与参考信息（投资账户的未记录盈亏）分开报告
- 备份改为保留页面流顺序（新→旧），同日多笔记录的先后关系不再丢失
- 缴存脚本支持 `--from-config`：从本地 `data/local_config.json`
  （不入库）的 contrib 数组批量记账——自动记账是可选的本地配置，
  仓库代码不内置任何账户与金额
- 单账户明细脚本 `scripts/abook_account.py` 与盘点配置脚本
  `scripts/cell_config.py`（查看/修改名称、分类、四笔钱、币种、成员，
  未点名字段按当前值回填）
- 盘点新建账户脚本 `scripts/cell_create.py`：按分类选品类（预设或
  自定义）建新账户，可设名称、初始金额、币种与四笔钱归属，
  `--dry-run` 只验证表单不提交；已实跑验证创建成功
- 资产归因脚本 `scripts/abook_attribution.py`（第二档提前交付）：
  把区间内每个投资账户的余额变化拆为净流入、快照调整与期初项，
  支持在线读取与 `--from-backup` 离线分析备份文件

## [0.4.0] - 2026-12-01

### 新增

- 月度缴存脚本 `scripts/abook_contrib.py`：给无渠道字段的账户（公积金、
  医保个账一类）记 TRANSFER_IN 缴存；按月去重——同月同额跳过、同月异额
  拒绝写入并报冲突，写后读回验证

## [0.3.0] - 2026-11-30

### 新增

- 全量备份脚本 `scripts/abook_backup.py`：一条命令导出总览、资产盘点
  （含每格最近记录）、投资记账分组与全部账户的完整历史记录为单个 JSON
  （实测 38 格 / 21 账户 / 1,159 条记录）；备份目录已 gitignore

## [0.2.0] - 2026-11-30

### 新增

- 投资记账（abooks）脚本组（`scripts/`）：
  - `abook_record.py`：单账户「投入」记录的新增（自带去重与写后读回验证）与存在性检查
  - `abook_update_assets.py`：账户「当天资产金额」更新，支持 `--name` 按名更新与 `--dry-run`
  - `abook_scan.py`：多账户并发扫描（只读）
  - `account_map.py`：账户对应关系缓存（落盘索引 + 写入前指纹校验 + 失效自动重扫）
- GitHub Actions：CI（多 Python 版本 lint + 测试）与 Release（打 tag 自动构建发布）
- Issue / PR 模板、CONTRIBUTING、SECURITY 文档
- 离线测试套件（解析器、删除守卫、Cookie 吸收逻辑）

### 优化

- 资产盘点五个分类页改为并行拉取（约 5 秒 → 约 2–3 秒）
- 投资记账脚本：内容感知等待（数据到齐即停）、写入与验证复用同一会话、多账户并发

## [0.1.1] - 2026-11-30

### 修复

- 未登录响应用空值清除 Cookie 时，客户端不再吸收空值——此前会把本地保存的
  登录凭证（remember_me）一并销毁，导致 Cookie 文件被清空

## [0.1.0] - 2026-11-29

### 新增

- CLI + MCP（stdio）：status / overview / inventory / cell / groups 五个只读命令与工具
- 资产盘点新增记录 `update`（Phoenix Channels `create_cell_record`，写后读回验证）
- 删除全面硬禁：写入通道只白名单放行 `create_cell_record`，含 delete/remove 的事件名直接抛错
- Cookie 管理：文件存放、服务端轮换自动吸收并回写

[Unreleased]: https://github.com/BerBai/youzhiyouxing-mcp/compare/v1.10.0...HEAD
[1.10.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.10.0
[1.9.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.9.0
[1.8.3]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.8.3
[1.8.2]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.8.2
[1.8.1]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.8.1
[1.8.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.8.0
[1.7.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.7.0
[1.6.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.6.0
[1.5.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.5.0
[1.4.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.4.0
[1.3.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.3.0
[1.2.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.2.0
[1.1.1]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.1.1
[1.1.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.1.0
[1.0.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v1.0.0
[0.5.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v0.5.0
[0.4.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases/tag/v0.4.0
[0.3.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases
[0.2.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases
[0.1.1]: https://github.com/BerBai/youzhiyouxing-mcp/releases
[0.1.0]: https://github.com/BerBai/youzhiyouxing-mcp/releases
