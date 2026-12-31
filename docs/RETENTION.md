# Watchpost 记录保留：90 天自动清理（v0.7.0）

> 策略：**默认保存 90 天记录，超过 90 天由后台自动清理；不提供手动清理按钮或接口。**  
> 保留期是代码内固定策略 `RETENTION_DAYS = 90`（`server/retention.py`），不是需要用户每天操作的开关。

## 1. 哪些记录保存 90 天

| 记录 | 存储位置 | 保留方式 | 超期处理 |
|---|---|---|---|
| 内置节点每次探测结果（延迟、状态码、是否成功等） | Gatus SQLite `endpoint_results` | 原始明细保存90天；Gatus 条数上限调高为缓冲（`maximum-number-of-results: 260000`，30秒/次≈90天+约半天余量） | collector 每轮自动 `DELETE ... WHERE timestamp < 90天前` |
| 每次探测的条件明细 | `endpoint_result_conditions` | 与所属结果同寿命 | 先删超期结果的 conditions，再删 results，无孤儿 |
| 节点状态变化事件（START/HEALTHY/UNHEALTHY/降级等） | `endpoint_events` | 原始事件保存90天；`maximum-number-of-events: 260000` 仅作缓冲 | collector 按 `event_timestamp` 自动删除超期事件 |
| 小时/累计可用率原始行 | `endpoint_uptimes` | Gatus 自己约30天会淘汰；Watchpost 后台按90天清理残留 | collector 按 `hour_unix_timestamp` 删除超期项 |
| **90天每日可用率归档** | 同一 SQLite 的 `watchpost_daily_uptime`（Watchpost 自建表） | 每个“节点 × 本地日”一行 `{day, endpoint_name, up, total}`；每日历史比 Gatus 的30天更长 | 删除 `day < 今天-90天` 的归档日行；collector 的 `status.json` 的 `days/dayEndpoints` 读取该归档，不再依赖 Gatus 30天 uptime |
| 自定义节点的每日可用记录 | `STATE_DIR/nodes-history.json`（Docker `watcher-state` 卷；本机 `watchpost-local/state/`） | 每个自定义节点每天一行 `{up,total}`，保存90天；`nodes.json` 的 `nodes[].daily` 同步输出；逐次原始采样仍只保留最近24h（96格/最近50次），避免JSON无限增大 | watcher 每轮探测后自动删除超过90天的日行；节点被删后其历史也只按90天自然过期 |
| 已恢复的工单/事件记录 | `data/status-data.json` → `incidents[]` | 只保存 **已恢复且恢复时间在90天内** 的历史；`pruned` 规则见下 | status-api 后台线程启动即检查、此后每6小时自动清理 `resolvedAt < now-90天` 的记录 |

### 不会自动删除的数据

- **未恢复工单**：无论创建多久都保留，直到人工恢复；不会因超90天把仍在进行的事故删掉。
- 缺少可解析恢复时间的旧已恢复记录：保守保留，不猜测删除。
- 公告、维护窗口、用户/令牌绑定、节点配置、站点设置、通知模板、备份归档、系统更新记录：属于业务配置或操作记录，不属于本次“监控/工单历史”清理范围。
- `update-backups/`、`gatus-data` 升级归档：不在自动清理范围，由管理员自行按需管理（本需求明确禁止的是 UI/接口手动清理记录，不会提供手动“清空记录”按钮）。

## 2. 自动清理何时运行

### collector（Gatus 历史）

- Docker：`status-collector` 容器循环每 `COLLECT_INTERVAL` 秒（默认120）运行 `collect.py`；每次导出前自动执行归档同步 + 清理，失败下一轮自动重试。
- 本机：`watchpost-local/scripts/collector-loop.ps1` 同样每120秒运行。
- 每轮流程：
  1. 读取 Gatus 结果/事件做健康分类（只读）。
  2. `sync_daily_archive()`：把 `endpoint_results` 增量汇总进 `watchpost_daily_uptime`。首次接管会完整回填仍在库中的原始结果，并把 Gatus `endpoint_uptimes` 中更早（原始结果已不存在的日期/重叠边界）的历史补种到归档；之后每次至少重算本地“昨天 00:00→现在”，并按上次同步水位补算停机缺口。按 `(endpoint_name, day)` UPSERT 覆盖，不重复累加。
  3. `cleanup_gatus()`：按真实 UTC 时间清理结果/条件/事件/uptime/归档超期项。
  4. 从归档读取 `days/dayEndpoints`，生成本轮 `status.json`。
- 日志：collector stdout/日志每轮有 `retention: archive={'rows':..., 'mode':...} removed={'results':..., 'conditions':..., 'events':..., 'uptimes':..., 'daily':...}`，失败有 `retention warning:`，不阻断状态页导出。

### status-api（已恢复工单）

- `app.py` 启动时创建 daemon 线程 `retention-worker`（`retention_sweep_once`），立即扫一次，此后每6小时（`RETENTION_SWEEP_SEC=6*3600`）自动执行。
- 读取 `status-data.json` 在现有 `LOCK` 内过滤 `incidents`；有删除时原子保存并打印 `[retention] 自动清理已恢复超过 90 天的工单记录 N 条`。异常只记录日志并在下一轮重试，不影响 API 服务。
- **没有任何手动清理入口**：没有新按钮、没有新 API、没有 CLI。原有工单单个删除/修改能力是工单管理操作，不是“手动批量清理历史记录”；监控历史也不提供清空接口。

## 3. 为什么需要自己的每日归档

Gatus v5.38.0 内置行为（读源码 `storage/store/sql/sql.go` 确认）：

- `endpoint_results` / `endpoint_events` 按条数淘汰（默认很小，本机旧配置24h）；
- `endpoint_uptimes` 硬编码 `uptimeAgeCleanUpThreshold = 32天`、实际保留约 `30天`，超期由 Gatus 直接删除，无法配置成90天；
- API 默认每页50条（`DefaultPageSize=50`），所以把最大条数上限调高并不会让网页一次返回全部历史。

因此 Watchpost 的做法是：

1. 把 Gatus 原始结果上限设得足够保留90天（仅作为不提前淘汰的缓冲，真正清理按时间由后台执行）；
2. 在同一个 SQLite 中维护自己的每日聚合归档补足 Gatus 30天 uptime 的不足，让状态页的可用率历史最多可覆盖90天；
3. 原始明细、事件、归档、工单均由后台自动清理，90天以前不再保留。

**升级说明**：升级前 Gatus 已淘汰的数据无法找回；v0.7.0 首次运行能回填当前 SQLite 里仍存在的原始结果（旧配置约24h）与 Gatus `endpoint_uptimes` 约30天历史，之后按90天滚动积累到满90天。归档表/元数据表 `watchpost_retention_meta` 为 Watchpost 自建，Gatus 忽略它们；无需改 Gatus 二进制。

## 4. 容量与性能提示

- 原始明细90天保留会随节点数与探测间隔增长：约 **259,200 条结果/节点**（30秒间隔90天），每个结果还有条件明细行。单节点数据库约百MB量级，节点多请评估磁盘容量并关注 `gatus-data/data.db*` 大小。
- 归档表每节点每天仅1行：90天约90行/节点，非常小。
- collector 每2分钟只读最近区间聚合原始结果并小批量删除刚过期行；原始表已有 `(endpoint_id, timestamp)` 索引。首次升级全量回填或大规模清理可能使该轮导出稍慢，只发生一次。
- 删除采用分批按端点 SQL，只删超期行，不执行 `VACUUM`/清空数据库；SQLite 已删除页面由自身复用，文件体积不一定立即缩小。

## 5. 测试（v0.7.0 新增 `tests/test_retention.py` 5项）

- 固定时间合成 Gatus SQLite：91天前结果及2条条件明细/事件/uptime/归档删除；89天前、1小时前、31天前仅 uptime 的旧历史保留；再次清理幂等零删除。
- 增量归档：新增同一天结果后重新同步，按日覆盖为正确 `up/total`，不重复累计。
- 真实 `collector/collect.py` 跑合成 Gatus DB：输出日志含 retention，`status.json` 的 `days/dayEndpoints` 来自自建归档，原 Gatus `endpoint_uptimes` 即使为空也有数据。
- 工单清理：只删已恢复且超过90天的自动/手工工单；89天内、未恢复、缺恢复时间旧记录与其他业务集合均不动。
- 自定义节点：91天前日记录被清，保留今日，正确计数；历史文件原子保存/读取往返。
- 全仓测试在本次发布时一并回归；具体数量见发布记录。
