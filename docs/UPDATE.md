# Watchpost 系统更新（v0.5.0 起，当前 v0.6.0）

管理后台新增 **系统更新** 页面与固定在侧栏最底部的菜单入口（仅管理员可见）。它负责检测官方仓库 `balareshe/watchpost` 的 `main` 是否有新提交，并在管理员**明确确认**后自动更新本机 git 部署。

> **v0.5.3 更新流程复测**：仅递增版本号，用于验证修复后的实际更新链路；可结合下方自动回滚测试了解失败边界。实际重试已成功完成备份、fetch、fast-forward 合并（本地进入 v0.5.3），但在 `restarting` 阶段，原生 `stop-watchpost.ps1` 的一段通用「清理 Watchpost 子进程」逻辑误杀了同为 status-api 子进程的更新 worker，导致重启中断、未执行成功/回滚收尾。v0.6.0 的本机运行时已把子进程清理限定为 `status-collector` 的 `collect.py` 子进程，保留独立 worker；Git 代码已正确合并，数据/会话未受损。
>
> **v0.5.2 更新执行器修复**：v0.5.1 首次实测确认更新时暴露了启动缺陷——`updater.start_update()` 给 worker 传 `--from`，而 `update_worker.py` 的 argparse 只定义 `--old`，子进程在 argparse 阶段退出且 stderr 被 DEVNULL 丢弃，任务因此停在 `queued`，没有改任何代码/数据。v0.5.2 修复：后端统一经 `worker_command()` 传 `--old`；worker 保留 `--from` 作为兼容别名；子进程 stdout/stderr 追加到 `logs/update-worker.log`；`start_update()` 短暂检查退出码，立即异常退出直接写 `phase:error` 并让 API 返回错误，不再永久排队。该缺陷发生在任何 git 操作之前，不属于合并后失败，所以当时无需回滚。合并后的健康校验失败自动回滚逻辑仍由下列集成测试覆盖。
>
> **v0.5.1 维护更新**：仅递增版本号，用于验证本文描述的更新检测、管理员确认、自动备份、快进合并、重启与健康校验流程；不包含数据或认证变更。

## 1. 入口与页面

- 菜单位于侧栏导航最下方、账号/退出区域上方，独立于可滚动导航，因此无论导航怎么滚动都**永远置底**；移动端也保留在菜单序列最后。仅 `admin` 可见，直达 `/admin/#/update` 也会按现有路由权限拦截。
- 更新页内容：
  1. **版本与更新状态**：当前运行版本、提交短 SHA、分支、提交时间、作者与主题；检查结果（已是最新 / 发现新版本 / 本地领先远端 / 检查失败）；「重新检查更新」按钮。
  2. **发现更新提示**：显示远端版本、提交、作者、时间、提交说明与 GitHub 链接；黄色提示区说明自动更新行为，主按钮「确认自动更新」。
  3. **最后确认弹窗**：列出 backup、重启、健康校验、失败回滚、不会 push、不改业务数据等要点；必须点击「确认并开始自动更新」才真正执行。
  4. **任务进度/日志**：阶段队列、进度条、每步时间线；重启期间页面试图自动重连并同步；成功后出现「刷新页面以使用新版本」；失败/已回滚有醒目结果与重试入口。
  5. **作者信息卡**：仓库作者、仓库所有人（均为 `balareshe（摆烂人生）`，链接 GitHub）、项目仓库地址、许可协议。
  6. **链接卡**：GitHub 仓库 `https://github.com/balareshe/watchpost`、作者博客 `https://blog.umrc.cn`。
  7. **声明卡**：AI 辅助制作声明、源代码开放非商业许可、自动更新须知、容器部署手动升级提示。
- 侧栏菜单在检测到可更新版本时显示「有新版本」小标签；管理员登录后 App 静默检查并每 60 秒同步，页面内发现更新/任务中/每 30 秒刷新，不阻塞其他后台操作。

## 2. 检测更新

`server/updater.py::check_updates(repo, runtime_dir, refresh)`：

1. `local_info()` 读取 `VERSION`、`git rev-parse HEAD`、分支、最近提交主题/日期/作者、`git status --porcelain --untracked-files=no` 是否有已跟踪脏文件。
2. 访问 GitHub API `GET https://api.github.com/repos/balareshe/watchpost/commits/main` 获取远端 `sha`、提交说明、作者、日期、html_url，并尝试读取该 SHA 的原始 `VERSION`。API 失败回退只读 `git ls-remote https://github.com/balareshe/watchpost.git refs/heads/main`；均失败返回 `ok:false,status:"error"`，不抛 500。
3. 比较：
   - 远端 SHA == 本地 HEAD → `status:"up_to_date"`，`updateAvailable:false`。
   - 若远端 SHA 是本地 HEAD 的祖先（本地有尚未推送的提交/定制）→ `status:"local_ahead"`，**不提示更新、不允许自动覆盖降级**。
   - 其他不同 → `status:"update_available"`, `updateAvailable:true`。分支分叉等情况由 worker 的 fast-forward 检查拒绝。
4. 结果缓存 30 秒；`?refresh=1` 强制重新查询。
5. `WATCHPOST_UPDATE_REPO` 可覆盖检测的 GitHub 仓库 slug（默认 `balareshe/watchpost`）；不需要 Token（公开仓库匿名 API，受 GitHub 每 IP 匿名限额影响，失败会显示在页面并可重试）。

`GET /api/system/update`（管理员 Cookie 或服务令牌）返回当前/远端信息、`applySupported`、`applyMode`、`applyHint`、`job`、`project` 作者/链接信息。

## 3. 确认与自动更新

`POST /api/system/update/apply`，仅管理员会话/服务令牌，JSON `{confirm:true, target:"<40位远端SHA>"}`：

- 未带 `confirm:true` → 400；`target` 与刚重新检查的远端 main 不一致 → 409（防止确认旧版本）；已是最新/非原生部署/有脏文件/已有进行中任务 → 409。
- 校验通过后 `updater.start_update()` 写初始任务状态并以独立进程（Windows `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`，stdin/out/err 全部 DEVNULL）启动 `server/update_worker.py`，API 立即返回 202。worker 不随 status-api 被重启杀死。
- 自动应用目前**只在 Windows 原生 git 部署且对应运行时脚本存在时启用**（当前本机 `watchpost-local` 模式）。Docker 镜像内没有 docker CLI/宿主机 socket，页面/接口判定 `applySupported:false`，只检测并显示 `docker compose pull && docker compose up -d` 手动指引；Linux 原生 checkout 同理只检测，避免执行不可靠的自重启。这是有意的安全边界。

### worker 精确步骤

| 阶段 phase | 行为 |
|---|---|
| `queued` | API 已落盘初始状态并拉起独立进程 |
| `preparing` | 在 `watchpost-local/update-backups/<时间>-<job尾号>/` 备份运行时 `data/status-data.json`（必需）、`sessions.json`、`config/Caddyfile`、`config/gatus/config.yaml`、仓库 `.env`（若存在）以及 `MANIFEST.json`（旧提交/版本/文件清单）。不修改原数据 |
| `fetching` | 核对本地 HEAD 仍等于确认时 `fromCommit`；`git status --porcelain --untracked-files=no` 必须干净；`git fetch origin main`；要求 `origin/main` 仍等于确认 `target`，否则报「远端已更新，请重新检查」 |
| `merging` | `git merge-base --is-ancestor old target` 必须为真；执行 `git merge --ff-only <target>`；再次校验 HEAD == target；读取新 `VERSION` |
| `restarting` | 调运行时 `scripts/stop-watchpost.ps1`，等待 1 秒，再调 `scripts/start-watchpost.ps1`；start 脚本内部等待新 API/Caddy 健康 |
| `verifying` | worker 用无代理 urllib 轮询 `http://127.0.0.1:8099/api/health`（可通过 `WATCHPOST_UPDATE_HEALTH_URL` / `--health-url` 覆盖），要求 `ok:true` 且 version 等于新 `VERSION`（默认最多 50 秒） |
| `success` | 写入 `newVersion/newCommit/finishedAt`，消息「更新成功…请刷新后台页面」；页面停止 fast poll 并重新拉取版本 |
| `error` | 在合并前失败（脏工作区/远端变动/网络/分叉等）不改代码、不重启，记录原因 |
| `rolling_back` → `rolled_back` | 已合并后任何失败（含 start 失败、健康超时/版本不符）：再次停止服务 → `git reset --hard <old>` → 启动旧版本 → 验证旧版本健康；成功标记 `rolledBack:true` 并保留原错误；若回滚也失败 phase=`error,rolledBack:false` 并给出双重错误 |

- 任务状态原子写入 `watchpost-local/run/update-state.json`，过程日志追加到 `watchpost-local/logs/update.log`；API `GET` 读取该状态给页面。超过 15 分钟没有进展的活动状态会显示为异常中断，不会永久锁死更新按钮。
- worker 只操作 git 已跟踪代码，**不覆盖未跟踪的 `.env`、运行时数据、备份、上传文件**；不改 `git push`；业务数据在更新前后保持。
- 备份可能含会话/邮箱等敏感内容（`status-data.json`、`.env`），备份目录位于原受保护运行时旁边，请像保护 `data/` 一样保护 `update-backups/`；确认成功后可按需自行清理旧备份。
- 原生运行时脚本在仓库之外，升级新版本时默认继续由本机现有脚本启停；若未来版本改变运行时脚本接口，需要同步更新本机 `watchpost-local/scripts`。Docker 部署继续使用镜像发布流程（见 README/GHCR）。

## 4. 作者与声明

- 仓库作者/所有人：`balareshe（摆烂人生）`，GitHub <https://github.com/balareshe>，仓库 <https://github.com/balareshe/watchpost>，博客 <https://blog.umrc.cn>。
- 页面显著声明：本项目在开发与维护中使用 **AI 编码助手辅助制作**（代码、测试、问题排查、文档），由作者负责需求、审核与发布；AI 输出可能有误，生产使用前请自行验证。非商业源代码许可；自动更新有重启/行为变化风险，自动备份与回滚是辅助安全网，不替代独立备份。

## 5. 测试与验收

`tests/test_updater.py`（13 项）：

- 本地 git 信息/脏检测；本地领先远端不提示降级；GitHub API 模拟有新版本/一致；远端失败友好报错；30 秒缓存与 refresh；本地领先不提示降级；非更新/手动部署拒绝启动；作者/仓库/博客链接常量。
- Windows 真实集成（临时 git 仓库 + 临时裸远端 + 假健康接口 HTTP 服务，真实运行 `update_worker.Worker.run()`）：
  1. 新提交 `2.0.0` fast-forward 成功：HEAD 到目标、VERSION=2.0.0、调用顺序 `stop→start`、状态经过 preparing/fetching/merging/restarting/verifying/success、备份与 MANIFEST/日志存在。
  2. 新版本健康接口返回错误版本：worker 不成功、自动回滚到旧 HEAD/VERSION=1.0.0、事件 `stop→start→stop→start`、最终 `rolled_back, rolledBack=true`。
  3. 确认后远端又被推进：fetch 校验发现 `origin/main` 不等于 target，直接 error，不改代码、不重启。

v0.5.2 追加三项回归测试：后端 `worker_command()` 必须输出 `--old` 而非 `--from`；worker argparse 同时接受 `--old` 与旧别名 `--from`；模拟子进程立即以退出码 2 结束，确认 `start_update()` 立刻把任务标为 `error`、记录退出码并把 stderr 写入 `logs/update-worker.log`，不再挂起 queued。快进成功集成测试改为走真实 `update_worker.main()` CLI 路径。当时总计 58 项测试（v0.6.0 新增全新安装空状态 3 项后全仓 61 项）。

浏览器验收（本机 Chrome + CDP）：侧栏「系统更新」固定在底部；管理员可见、普通角色不可见；页面显示当前 v0.5.0、GitHub 最新结果、作者/仓库/博客链接、AI 声明；无 JS 异常；桌面与窄屏无横向溢出。检测到更新时的提示/确认弹窗用受控 API 状态验证渲染，日志任务/成功/回滚状态由单元与组件逻辑 + worker 集成覆盖。
