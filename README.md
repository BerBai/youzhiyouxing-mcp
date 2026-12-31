# yzyx — 有知有行网页版工具（CLI + MCP，读 + 新增/编辑记录，删除双确认）

有知有行没有官方 API / CLI / MCP。本工具走 2026-11-29 实测定案的通道：
网页版是 Phoenix LiveView 服务端渲染，带上登录 session Cookie 直接 GET
页面 HTML 就能读到账本数据，不需要浏览器、不需要 websocket。

## 能读什么

| 命令 / 工具 | 内容 |
|---|---|
| `status` / `yzyx_status` | 检查 Cookie 是否有效 |
| `overview` / `yzyx_overview` | 家庭总览：总资产、更新日期、月度资产/负债变化、投资年化、今年净投入、本月现金流、财务晴雨表六项比率、心理账户 5 个目标 |
| `inventory` / `yzyx_inventory` | 资产盘点：五大分类小计 + 全部账户（cid、名称、金额、日期），可 `-c <分类>` 只看一类 |
| `cell <cid>` / `yzyx_cell` | 单个盘点账户的当前金额与最近记录 |
| `groups` / `yzyx_groups` | 投资记账分组汇总：每组总资产、累计收益、年化收益率 |
| `update <cid> <金额>` / `yzyx_update_cell` | **【写】**给盘点账户新增一条记录（日期/备注可选），写后自动读回验证 |
| `channels <账户>` / `yzyx_channels` | 渠道检测（只读）：探测投资账户是单金额还是多渠道、渠道顺序，与本地缓存比对标过期；`--refresh` / `refresh=true` 把实时结果写回本地缓存（不写站点）。CLI 另有渠道增删（不进 MCP）：`--delete-channel <名>`（金额须 0、双确认）、`--add-channel <名> --channel 名=金额...`（合计须与现快照相等、一次确认），均可先 `--dry-run` |

MCP 另有只读桥接工具（经子进程桥调用 `scripts/` 的 --json 模式，
需仓库 checkout 在位）：`yzyx_account` 单投资账户明细、
`yzyx_groups_detail` 分组明细、`yzyx_cashflow` 年度现金流、
`yzyx_members` 分成员汇总、`yzyx_calendar` 资产月历、
`yzyx_four_money` 四笔钱、`yzyx_goals` 心理账户、`yzyx_insurances`
保单、`yzyx_search` 全局搜索、`yzyx_performance` 逐账户绩效、
`yzyx_goals_forecast` 心理账户预测。v1.7 起 MCP 增加两个写工具：
`yzyx_add_record`（给投资账户记流水：投入/转出/转到，自带去重与
读回验证）与 `yzyx_update_assets`（更新投资账户资产总额快照）。

v1.8 起再增九个工具：`yzyx_monthly_report` 月度财务简报（归因 /
趋势 / 绩效 / 预算 / 巡检聚合，含恒等式校验）、`yzyx_cashflow_write`
现金流预算项读写、`yzyx_goals_write` 心理账户新建/编辑、
`yzyx_abook_config` 投资账户设置与归档/取消归档、
`yzyx_cashflow_forecast` 未来现金流推演（纯本地计算）、
`yzyx_audit` 全量对账、`yzyx_watch` 异常巡检（只读模式，不写
状态）、`yzyx_attribution` 资产归因、`yzyx_trend` 月度净值趋势——
至此 MCP 共 28 个工具；其后新增 `yzyx_channels` 渠道检测只读工具，现共 29 个。删除类操作仍只在脚本层（现金流预算项与
心理账户的 delete 子命令须 --yes；投资记账资产与盘点格子的 delete
子命令须双确认 + `--expect-name` 名称核对；均不进 MCP）。

**修改 / 删除：分级确认**（2026-12-02 政策修订）。盘点格子的金额
写入通道在代码层只白名单放行 `create_cell_record` 一个事件，含
delete/remove 的事件名直接抛错，这部分不变。投资记账记录的修改与
删除只经 `scripts/abook_edit_record.py`：修改必须带 `--confirm`
（一次人工确认），删除必须同时带 `--confirm --confirm-again`
（两次人工确认），且每一次操作（含改前/改后值与结果）都追加写入
本地操作日志 `data/edit_log.jsonl`（不进仓库）。整个账户的删除只经
脚本层 `abook_config.py delete`（投资记账资产）与
`cell_config.py delete`（盘点格子）：双确认 + `--expect-name` 与
删前读回名称逐字核对 + 删后读回确认消失，可先 `--dry-run` 预演；
站点有余额/有记录都不拦截、删除不可恢复，护栏靠本工具。MCP 侧不
提供修改/删除工具。

**统一操作日志**（v1.8.1）：除上述改/删细账外，所有写路径（记账、
资产快照、缴存、账户设置与归档、现金流预算写、心理账户写、保单、
盘点格子新建/设置/金额更新等）在结果确定后都会往统一总账
`data/op_log.jsonl`（不进仓库）追一条：时间、来源（脚本名；经 MCP
桥调用时记为 `mcp:<工具名>`）、动作、目标账户/格子、关键参数与
结果（含读回摘要、去重跳过与失败）。日志写入失败不影响主操作。

**已知边界**：单个投资账户的列表与详情是页面连上 websocket 后才加载的，
静态 GET 拿不到，CLI 只做到分组汇总；投资记账的单账户读写由
`scripts/` 下的脚本走 websocket 通道补齐（见文末「投资记账脚本」），
MCP 侧经桥接工具提供只读部分与记账/快照两个写工具。

分类 key：`liquid_assets` 流动资金 / `fixed_assets` 固定资产 /
`investment` 投资理财 / `receivables` 应收款 / `liabilities` 负债。

## 安装（Mac）

```bash
cd youzhiyouxing-tool
python3 -m venv .venv
.venv/bin/pip install -e .
```

## Cookie（登录凭证，只存本地文件）

工具按顺序找 Cookie：环境变量 `YZYX_COOKIE`（整串，仅临时调试）→
`YZYX_COOKIE_FILE` 指向的文件 → 默认 `~/.config/yzyx/cookie.txt`。

首次设置：

```bash
mkdir -p ~/.config/yzyx
printf '_weasley_key=<值>; _weasley_web_user_remember_me=<值>\n' > ~/.config/yzyx/cookie.txt
chmod 600 ~/.config/yzyx/cookie.txt
```

两个值从浏览器 DevTools → Application → Cookies → `yx.youzhiyouxing.cn` 取。
**不要把 Cookie 贴到聊天里**——它等同登录凭证。Cookie 失效（工具报
「登录态问题」）时，重新登录网页版、按上面刷新文件即可；在网页端点
「退出」会立刻让现有 Cookie 作废。

## CLI 用法

```bash
.venv/bin/yzyx status
.venv/bin/yzyx overview
.venv/bin/yzyx inventory            # 全部五类（逐类抓取，约 5 个请求）
.venv/bin/yzyx inventory -c investment
.venv/bin/yzyx cell 1234567         # cid 来自 inventory 输出
.venv/bin/yzyx groups
.venv/bin/yzyx channels <账户id或账户名>            # 渠道检测（只读）
.venv/bin/yzyx channels <账户id或账户名> --refresh  # 探测并刷新本地缓存
.venv/bin/yzyx channels <账户> --delete-channel 示例渠道 --dry-run  # 删渠道预演
.venv/bin/yzyx channels <账户> --add-channel 新渠道 --channel 旧渠道=900.00 --channel 新渠道=100.00 --dry-run  # 加渠道预演（合计须等现快照）
.venv/bin/yzyx update 1234567 12345.67 --comment 月度盘点   # 写：先确认，--yes 跳过
# 全部命令支持 --json
```

## MCP 用法

stdio server：`.venv/bin/yzyx-mcp`。给 MCP 客户端（Claude Code / Codex 等）
的配置示例：

```json
{
  "mcpServers": {
    "yzyx": {
      "command": "/绝对路径/youzhiyouxing-tool/.venv/bin/yzyx-mcp"
    }
  }
}
```

工具读默认 Cookie 文件；如需指定，在配置里加
`"env": {"YZYX_COOKIE_FILE": "/路径/cookie.txt"}`。

## 实现要点（踩过的坑）

- HTTP 用 httpx，但**不能** `trust_env=True` 自动解析环境代理：某些环境的
  `no_proxy` 含 `[IPv6]` 条目会让 httpx 解析崩溃。client.py 的做法是显式读
  `HTTPS_PROXY` 等变量传 `proxy=`，并用系统 CA 存储验签（受管网络的出口
  代理会换证书，certifi 包不认，系统存储认）。Mac 上无代理变量时即直连。
- Python urllib 在本环境会超时，不要用它直连本站。
- 读操作不发任何写请求。写操作只有 `update` 一条路径（新增记录）：
  走 Phoenix Channels 协议（wss + vsn 2.0.0 数组消息）推
  `create_cell_record` 事件。三个实测坑：①握手 Cookie 必须用 GET 响应
  刚轮换的 `_weasley_key`（服务端每次响应都轮换，旧值 join 回 stale，
  客户端已做自动吸收+回写 Cookie 文件）；②表单 value 必须 urlencoded
  字符串，传 JSON 对象会让服务端通道崩溃；③事件 payload 用 `cid`
  （组件号，从页面表单 phx-target 动态读），不是 `target`。

## 投资记账脚本（scripts/）

投资记账的账户页是嵌套子 LiveView：须同一 websocket 先 join 父 LV、从父
reply 提取子 session、子 join 时 `static` 传 null（传空串回 stale），数据是
join 后异步 diff 推来的。脚本一览：

| 脚本 | 用途 |
|---|---|
| `abook_record.py check/add` | 查某日某备注的记录是否存在 / 新增记录（`--type` 支持 TRANSFER_IN 投入 / TRANSFER_OUT 转出 / TRANSFER_TO 转到，后者带 `--to-account` 与可选 `--to-amount`；提交前按类型去重、提交后读回验证） |
| `abook_update_assets.py` | 给账户新增一条「当天资产金额」更新（单金额或多渠道 composition），支持 `--name` 按名更新与 `--dry-run` |
| `abook_scan.py` | 多账户并发扫描（定位账户/渠道对应关系用，只读） |
| `abook_backup.py` | 全量备份：总览 + 盘点（含每格最近记录）+ 全部投资账户完整历史，导出为单个 JSON（只读） |
| `abook_contrib.py` | 无渠道账户的月度缴存记账（按月去重、异额拒写）；可按本地配置批量记账，配合定时任务实现自动记账 |
| `abook_edit_record.py find/show/edit/delete` | 按 rid 或日期定位已有记录、读其当前值、修改（`--confirm` 一次确认）或删除（`--confirm --confirm-again` 两次确认）；每次操作追加本地日志 `data/edit_log.jsonl` |
| `abook_contrib_watch.py` | 缴存类账户漏记检测：按月判断覆盖（投入或快照任一即算已记），缺一月单独报；状态文件去重，只首次报 NEW（只读） |
| `abook_audit.py` | 对账：重放全部投资账户历史，校验关联格余额与缴存分段差额，附久未更新清单（只读） |
| `abook_account.py` | 单账户明细：记录范围、重放余额、累计投入/转出、月度净流量、最近记录（只读） |
| `cell_config.py` | 盘点账户配置查看/修改：名称、分类、四笔钱归属、币种、家庭成员（改单字段、全量回填）；另含 delete 子命令（删整个格子含全部历史，双确认 + `--expect-name` 名称核对 + 删后盘点读回确认消失，`--dry-run` 可预演，仅脚本层不进 MCP） |
| `cell_create.py` | 盘点新建账户：选分类与品类（预设或自定义）、设名称/初始金额/币种/四笔钱，提交后读回核对 |
| `abook_attribution.py` | 资产归因：把区间内每个投资账户的余额变化拆为净流入、快照调整与期初项，支持离线分析备份 |
| `abook_search.py` | 全局记录搜索：跨全部投资账户（+盘点最近记录）按关键词/金额/日期/类型检索，数据源为最近备份 |
| `abook_performance.py` | 逐账户绩效：XIRR 年化、时间加权收益率与累计收益（快照调整单列），`--benchmark` 附沪深300同期涨幅，数据源为最近备份 |
| `goals_forecast.py` | 心理账户达成预测：目标金额（进度反推约数）、达标所需月供、按本月变动外推的预计达成日 |
| `cell_members.py --fx` / `four_money.py --fx` | 外币折算口径：按公开参考汇率（欧洲央行/备源）把 USD/HKD 折人民币，给出折算后净额/总计 |
| `cashflow.py` | 年度现金流报表：预估结余/收入/支出/储蓄率、收支构成（年化核对）、本月预算追踪（只读；`--year 2025` 或 `--year 2025,2027` 可读任意年份、多年对比） |
| `balance_calendar.py` | 资产月历：按分类（流动/投资/固定资产/应收款/负债）的当前金额、年度增减与 1-12 月逐月金额（全部成员、当前年口径，只读） |
| `four_money.py` | 四笔钱报表：活钱/稳健/长期/保险的汇总、占比与逐项资产（成员/币种/金额，只读） |
| `goals_report.py` | 心理账户报表：每个目标的金额、本月变动、目标时间与进度（只读） |
| `insurances.py` | 保单管理报表：保单份数、年保费合计与清单（只读；无保单时输出空状态） |
| `abook_groups_detail.py` | 投资分组明细：每个分组的成员账户清单与各自余额/累计收益（经分组页 LiveView 导航读取；已归档账户不在名单内，只读） |
| `cell_members.py` | 分成员报表：按家庭成员汇总盘点格子（分类小计、负债、人民币净额与占比，外币单列；`--detail` 逐格明细并标注久未更新，只读） |
| `abook_export_csv.py` | 记录 CSV 导出：单个/全部投资账户的历史记录导成 CSV（支持 `--from-backup` 离线导出） |
| `abook_trend.py` | 月度净值趋势：月末总余额、净流入、快照调整、累计净流入，可选按月收入估算的储蓄率（支持 `--from-backup`） |
| `abook_watch.py` | 异常巡检：关联格不一致/缴存分段差额/久未更新三类信号，基线机制只报新信号（供定时任务调用） |
| `abook_config.py` | 投资账户设置查看/修改：名称、备注、四笔钱、币种、期限、预期年化、所属分组、视角（全字段回填后直接提交 update_account，写后读回核对）；另含 archive/unarchive 子命令（归档/取消归档，`--yes` 确认、写后读回归档态核对）与 delete 子命令（删整个记账资产含全部记录，双确认 + `--expect-name` 名称核对 + 删后读回确认消失 + 清理本地缓存，`--dry-run` 可预演，仅脚本层不进 MCP） |
| `cashflow_write.py` | 年度现金流预算项写入：list/show 预算项、set 改金额/名称/频率、create 按品种新建预算项（pick_variety → create_cell；写后静态读回核对）；delete 删预算项（仅脚本层、须 --yes、不进 MCP） |
| `goals_write.py` | 心理账户新建/编辑：create（模板或自定义）、edit（全字段回填，备忘解析不全自动中止防清空）、list/show；delete 删心理账户（仅脚本层、须 --yes、不进 MCP） |
| `monthly_report.py` | 月度财务简报：聚合归因/趋势/绩效/预算/巡检拼一页 Markdown（默认上个月，含恒等式校验；支持 `--from-backup` 离线、巡检段只读状态不写基线） |
| `cashflow_forecast.py` | 未来现金流推演：起始现金+月工资-月日常，叠加一次性事件与定期月支出逐月推演，标最低点与负余额月份（纯本地计算，不连站点） |
| `goals_cashflow_forecast.py` | 心理账户↔现金流推演（只读）：所需月供合计 vs 月结余覆盖率，叠加一次性/定期支出看最低点与断档月；工资默认取收入追踪实际月均，起始现金=人民币流动资金−负债（外币单列不混算） |
| `insurance_write.py` | 保单新增：create（全字段回填 + validate_form 校验；`--validate-only` 只校验不提交，`--yes` 真提交后读回核对） |
| `abook_notes.py` | 对账差额标注管理：把已知差额（结息/未记账入账等）按账户+日期+金额标注，audit/watch 对已标注差额单列展示、不再计硬信号/新信号（标注存本地 `data/audit_notes.json`，不入库） |
| `abook_channels.py` | 渠道检测与增删：检测打开新增记录弹窗探测表单形态（total 单金额 / composition 多渠道带顺序），与本地缓存比对标过期，`--refresh` 写回缓存并读回核对（缴存类 kind 不覆盖）；增删走编辑最新 TOTAL_ASSETS 快照的 composition 行（省略行=删渠道、金额须 0 且双确认；带新行=加渠道、合计须等现快照且一次确认），`--dry-run` 只定位+护栏+validate 不保存，真保存后重探+刷新缓存+写日志 |

性能设计：内容感知等待（收到记录行且静默 0.8 秒即停，不傻等固定超时）、
写入与验证复用同一会话、多账户任务 2 路并发（2026-12-01 收敛：降并发、翻页加随机间隔、跨进程串行锁）。实测单次 check 约 6 秒、
21 个账户全扫约 49 秒。

账户映射缓存：`abook_update_assets.py --name <账户名或渠道名>` 时先查
`data/account_map.json`（格式见 `data/account_map.example.json`，该文件含
个人数据、已 gitignore）。缓存只是索引：命中后写入前仍核对指纹（账户名、
币种、渠道名与实时页面对齐），不符或未命中则自动并发重扫全账户、探明
表单形态、回写缓存后再继续。

本地默认配置 `data/local_config.json`（已 gitignore）：
`{"default_account": "<账户id>", "default_channel": "<渠道名>"}`，
供 `abook_record.py` 在未传 `--account/--channel` 时兜底。
可选的自动缴存配置也在此文件：加 `"contrib": [{"account": "<账户id>",
"amount": "<金额>", "comment": ""}]` 后，`abook_contrib.py --from-config
--date <日期>` 会逐项记账，配合系统定时任务即可每月自动执行。
