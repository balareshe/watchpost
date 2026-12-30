# Watchpost 健康判定分类与触发条件（v0.3.0）

> 单一事实来源：`server/health_rules.py`（纯函数、无 I/O）。`server/watch.py`（自动工单）与 `collector/collect.py`（状态页历史/日历）都引用它，前端颜色与文案只做展示映射。以前两处各自判 `UNHEALTHY`/`duration` 导致口径漂移，现在改规则只改一处并跑 `tests/test_health_rules.py`、`tests/test_watch_rules.py`。

## 1. 先分「探测结果」四类，再谈告警

| 探测分类 | 判定条件（一次 Gatus 结果 / 本地采样） | 含义 | 服务行圆点 |
|---|---|---|---|
| `healthy` 正常 | `success=true` 且耗时 < `slowMs`（或慢响应阈值关闭/为 0） | 满足全部条件且速度正常 | 绿 |
| `slow` 慢响应 | `success=true` 且耗时 ≥ `slowMs` | 仍满足 Gatus 全部条件（可用），只是超过软预警阈值 | 连续达到 `SLOW_STREAK` 后橙色 |
| `degraded` 降级 | `success=false`，但 `connected != false` 且 `status > 0`，未通过的条件里**没有** `[STATUS]` / `[CONNECTED]` / `[DNS_RCODE]` | 服务可连通、有 HTTP 响应；失败的是硬响应时间上限、正文/响应头断言、证书/域名临期等非可用性条件 | 橙（`major`） |
| `unavailable` 不可用 | `success=false` 且（连不上/`status<=0`/`connected=false`，或失败条件含 `[STATUS]`、`[CONNECTED]`、`[DNS_RCODE]`，或没有条件明细可证明可达） | 用户大概率无法访问：DNS/连接失败、超时、非预期状态码、TLS 握手失败等 | 红（`down`） |

要点：

- **慢响应 ≠ 降级 ≠ 不可用**。1 秒响应在 `slowMs=800`、Gatus 条件 `<2000ms` 下是 `slow`（黄色级别）；2.5 秒响应不再满足 Gatus 条件，是 `degraded`（可连通但违反硬 SLA），不再被误判成「断服重大」。
- 若同时失败可用性条件与延迟/正文条件，以可用性为准 → `unavailable`。
- 自定义节点只用本地 `probe()`：HTTP 200–399 为成功；成功但耗时 ≥ 阈值计入慢响应；其他为不可用。因自定义节点没有条件明细，不产生 `degraded`。

## 2. 触发条件矩阵（默认值）

| 情形 | 触发/升级条件 | 生成/更新 | 级别 | 邮件 |
|---|---|---|---|---|
| 单次波动（Gatus 失败但现场重试任一次成功） | 连续 `unavailable` ≥ `FAIL_THRESHOLD`(1)，立即重试 `RETRY_TIMES`(3) 次，间隔 `RETRY_GAP_SEC`(2) 秒；任一成功 | 忽略本次波动，不开单 | — | 无 |
| 确认不可用，刚开始 | 连续不可用达到阈值且重试全部失败；异常段持续时间 < `CRITICAL_MIN_SEC`(90s) | 新建 `auto=true, kind=outage`，`status=investigating`，`startedAt` 取连续异常段首个失败探测时间 | **严重 `major`（橙）** | 创建时按后台「通知」配置发一封 |
| 不可用已持续超过门槛才被发现 | 开单时异常段年龄已 ≥ `CRITICAL_MIN_SEC` | 新建 `kind=outage` 直接为 `critical` | **重大 `critical`（红）** | 创建时只发一封（不再重复升级） |
| 严重不可用持续 | 未恢复的自动 `outage` 工单 `major` 且异常段持续达到 `CRITICAL_MIN_SEC` | 同一张工单 `PATCH severity=critical`，时间线追加「自动从严重升级为重大」 | **重大 `critical`（红）** | 补发一次 `kind=escalated` 升级通知（标题前缀 `[升级为重大]`）；之后不重复 |
| 可连通但硬条件失败（降级） | 连续 `degraded` ≥ `DEGRADED_THRESHOLD`(2) 次；不调用断服重试（避免把可达的慢/内容失败当波动丢掉） | 新建 `auto=true, kind=degraded, severity=major`；摘要写明失败条件 | **严重 `major`（橙）**；无论持续多久都不会单靠时长变 `critical` | 创建时发一封 |
| 降级进一步变为不可用 | 已打开自动 `degraded` 工单，连续 `unavailable` 达 `FAIL_THRESHOLD` 且现场重试确认失败 | **同一张工单**改为 `kind=outage`、标题「无法访问」、追加时间线；若整个异常段已 ≥ `CRITICAL_MIN_SEC` 直接升 `critical` 并补一次升级通知，否则先 `major` 后续按时长升级 | 严重/重大 | 不新建第二封；只有严重度实际升为重大才补升级通知 |
| 已确认不可用但只有慢响应在跑 | 更高优先级事件出现 | 自动关闭该组件旧的 `silent kind=slow` 记录（时间线说明被更高级异常取代），慢记录**不阻塞** outage 工单 | — | 无 |
| 慢响应（软预警） | Gatus 成功且耗时 ≥ 慢阈值，连续 `SLOW_STREAK`(3) 次；或自定义节点采样连续 N 次成功且 ≥ 该节点 `slowMs`（全局 `SLOW_MS` 为默认） | 新建 `auto=true, silent=true, kind=slow, severity=minor`；摘要写连续次数/阈值/最近耗时 | **一般 `minor`（黄）** | **不发**（保持静默观察） |
| 可用性自动恢复 | 自动非 silent 工单：受影响端点连续 `RECOVER_THRESHOLD`(3) 次探测 `success=true`（包含慢但成功的探测——先恢复可用，慢问题由慢记录另行处理） | 自动追加「已恢复」并 `status=resolved`，`resolvedAt` 写入；支持多组件工单全部满足 | — | 不新增（保持既有口径：仅创建/升级发信） |
| 慢响应恢复 | 自动 `slow` 工单：连续 `RECOVER_THRESHOLD`(3) 次**成功且耗时低于该阈值**（带迟滞，单次正常不立即关闭，避免抖动反复开关） | 自动追加恢复说明并关闭 | — | 无 |
| 降级工单恢复 | 自动 `degraded`/已升级成的 `outage`：连续 3 次 `success=true`（从硬条件失败恢复为成功） | 同可用性恢复 | — | 无 |
| 自定义节点不可用 | 本地采样连续失败 ≥ `FAIL_THRESHOLD`，现场重试用 `RETRY_TIMES` 重试；全部失败才开单 | 新建 `kind=outage`，`startedAt` 取连续失败首个采样时间；同样参与 `CRITICAL_MIN_SEC` 升级；连续 3 次成功采样自动恢复 | 严重→重大 | 同内置端点 |
| 维护窗口内 | `startAt <= now <= endAt` | **不新开**任何自动 outage/degraded/slow；已有工单按实际恢复情况自动收敛 | — | 不新增 |
| 手动工单/已人工调整 | 人工创建的工单、非自动工单 | watcher 不会自动改级别、不自动关闭；自动升级只作用于 `auto=true` 且 `kind=outage`、`severity=major` 的未恢复工单 | 由管理员 | 人工创建非 silent 时 APIs 仍按通知开关发送 |

### 优先级顺序（每轮 tick）

1. Gatus 内置端点：先处理自动恢复（连续可用），再判定不可用（确认→新建或降级→不可用同单升级），再判定降级。
2. 自定义节点：同步采样后做同一套不可用/恢复判定。
3. 统一扫描未恢复 `auto outage major` 工单，达到 `CRITICAL_MIN_SEC` 的升级为 `critical` 并通知一次。
4. 刷新工单/RSS；最后判定慢响应（仅在无更高级活动工单时开慢记录，按正常速度连续次数恢复）。
5. 整个 tick 异常被外层捕获，下轮重试；所有写入都走 status-api（不直接改 `status-data.json`）。

## 3. 状态页/日历/后台的展示映射（v0.3.0）

| 级别 | 状态页主色 | 标签 | 说明 |
|---|---|---|---|
| `critical`（兼容旧 `down`） | 红 `#ef4444` | 重大 | 持续不可用达到门槛；顶部红条/日历红格/事件标签红 |
| `major` | 橙 `#f97316` | 严重 | 可连通但硬条件失败的降级，或持续时间尚未达门槛的真实不可用；日历橙格、事件橙点/标签；主状态区提示「部分服务降级」 |
| `minor`（兼容旧 `warn`） | 黄 `#f59e0b` | 一般 | 慢响应记录等；只进事件列表/日历黄，不弹红色横幅 |
| `info` / `maintenance` | 灰 / 蓝 | 提示 / 维护 | 人工信息/计划维护，不参与自动判定 |

- Gatus 历史导出 `collector/collect.py` 现在用 **原始 `endpoint_results` + `endpoint_result_conditions`** 对每个失败窗口定性：
  - 窗口内出现过 `unavailable` → 分类 `unavailable`；只有 `degraded` → `degraded`。
  - `unavailable`：持续 ≥ `CRITICAL_MIN_SEC` → 输出 `critical`，否则 `major`（不再降成 `warn`）。
  - `degraded`：不论多久 → `major`（不会因为熬时间变重大）。
  - 合并只合并**时间真正重叠**的窗口（`inc.start < last.end`）；首尾相接不算重叠。重叠里只要有一个不可用，合并后按不可用定级。每个导出项新增 `category` 字段（`unavailable`/`degraded`）。
  - Gatus `endpoint_events` 仍用于窗口起止（可保留比结果明细更久的历史）；超过 `maximum-number-of-results` 保留期、没有明细的老事件保守回退：`UNHEALTHY` → `unavailable`、其他坏事件 → `degraded`。
- 前端 Gatus 失败结果按同一 token 规则区分：可连通且只失败非可用性条件显示橙色降级；连接/DNS/状态码失败显示红色不可用。自定义节点只有 up/warn/down。
- 后台工单列表严重程度筛选拆成「重大 / 严重 / 一般 / 维护 / 提示」，橙色样式对应 `major`。
- 旧数据兼容：`down→critical`、`warn→minor` 的现有别名保留；旧自动工单没有 `kind` 时按非慢响应的可用性工单处理。

## 4. 配置项与调参建议

| 环境变量 | 默认 | 作用 | 调大 | 调小 |
|---|---|---|---|---|
| `FAIL_THRESHOLD` | 1 | 连续不可用探测多少次才进入重试确认 | 更抗持续抖动，发现更慢 | 更快进入确认 |
| `RETRY_TIMES` / `RETRY_GAP_SEC` | 3 / 2 | 确认失败的即时重试次数与间隔 | 更少误报，确认耗时更长 | 更快开单，更易把真实短暂故障当波动 |
| `DEGRADED_THRESHOLD` | 2 | 连续硬条件降级多少次开「严重」工单 | 容忍偶发慢/内容抖动 | 更敏感（默认 2 避免单次瞬态） |
| `CRITICAL_MIN_SEC` | 90 | 不可用从严重升重大的持续门槛；collector 同用 | 红色更稀有，升级更慢 | 更早升级但更易因短抖动标红 |
| `RECOVER_THRESHOLD` | 3 | 连续成功多少次判定恢复/关闭慢记录 | 防抖恢复更稳 | 更快自动关单 |
| `SLOW_MS` | 800 | 全局慢响应软预警阈值（毫秒） | 只报更慢的 | 更敏感；可被自定义节点单独 `slowMs` 覆盖 |
| `SLOW_STREAK` | 3（可在后台「系统设置」改） | 连续慢多少次才记一条慢响应 | 减少慢记录 | 更早记慢 |

- `CRITICAL_MIN_SEC` 同时注入 `status-watcher` 与 `status-collector`；只在一边改会导致工单级别与日历颜色再次不一致。
- 后台「系统设置」里的 `slowMs`/`slowStreak` 仍动态覆盖 watcher 的慢响应阈值/次数；`DEGRADED_THRESHOLD`、重试、恢复、重大门槛是部署级环境变量，变更需重启 watcher（collector 只用 `CRITICAL_MIN_SEC`）。

## 5. 已验证场景（自动化测试）

`python -m unittest discover -s tests` 覆盖：

- 单次探测分类：正常/慢边界（799.9ms vs 800ms）、连接失败、0 状态、HTTP 503、仅延迟超硬上限、正文/证书失败、可用性+延迟同时失败优先不可用、无明细保守不可用。
- 连续段：`trailing_streak` 精确计数；恢复计数包含「慢但成功」，慢记录恢复要求「正常速度」连续。
- 级别：`outage_severity` 89.9s→major、90s→critical、长效不可用 critical；`degraded` 无论多久都是 major。
- collector：真实 SQLite 合成 Gatus 数据跑 `collect.py`，验证纯降级 major、不可用30s→major、不可用120s→critical、降级30分钟仍major、重叠合并为不可用、首尾相接不合并、无明细旧事件回退、`CRITICAL_MIN_SEC` 环境变量生效。
- watcher 状态机（假后端+假 Gatus 驱动真实 `tick()`）：健康无单；不可用先严重→超时同单升重大且升级通知一次→连续3次成功恢复且不重复通知；发现时已超时直接 critical；重试成功忽略波动；降级需连续2次且不走断服重试、恢复连续3次；纯降级永不因时间长升重大；降级→不可用同一张单升级并（达到门槛时）补一次升级通知；慢响应 minor/silent/无创建通知、恢复需连续正常速度、不会阻塞 outage 且被高优先级取代而关闭；维护窗口不新开；自定义节点不可用开单与连续成功恢复。
