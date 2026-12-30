<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from "vue";
import { post, fmt } from "../api";
import { updateState, checkUpdate } from "../updateStore";

const ACTIVE = ["queued", "preparing", "fetching", "merging", "restarting", "verifying", "rolling_back"];
const PHASE_LABEL = {
  queued: "排队中",
  preparing: "备份数据与配置",
  fetching: "获取远端提交",
  merging: "快进合并代码",
  restarting: "重启本机服务",
  verifying: "健康校验",
  success: "更新成功",
  error: "更新失败",
  rolling_back: "正在回滚",
  rolled_back: "已回滚到旧版本"
};
const FALLBACK_INFO = {
  repository: "https://github.com/balareshe/watchpost",
  repositoryLabel: "github.com/balareshe/watchpost",
  owner: "balareshe（摆烂人生）",
  ownerUrl: "https://github.com/balareshe",
  author: "balareshe（摆烂人生）",
  authorUrl: "https://github.com/balareshe",
  blog: "https://blog.umrc.cn",
  blogLabel: "blog.umrc.cn",
  license: "Watchpost 非商业源代码许可协议 1.0（源代码开放，非商业使用）"
};

const submitting = ref(false);
const confirmOpen = ref(false);
const actionMsg = ref("");
const actionOk = ref(false);
const pollHint = ref("");
let fastTimer = null;
let slowTimer = null;
let fastTicks = 0;

const data = computed(() => updateState.data);
const job = computed(() => (data.value && data.value.job) || null);
const jobActive = computed(() => !!(job.value && ACTIVE.includes(job.value.phase)));
const busy = computed(() => submitting.value || jobActive.value);
const info = computed(() => ({ ...FALLBACK_INFO, ...((data.value && data.value.project) || {}) }));
const current = computed(() => (data.value && data.value.current) || {});
const remote = computed(() => (data.value && data.value.remote) || null);
const canApply = computed(() => data.value && data.value.updateAvailable && data.value.applySupported && data.value.ok);
const statusKey = computed(() => {
  if (jobActive.value) return "working";
  if (data.value && data.value.updateAvailable) return "available";
  if (data.value && data.value.ok && data.value.status === "up_to_date") return "latest";
  if (data.value && data.value.ok && data.value.status === "local_ahead") return "ahead";
  return "error";
});
const statusTitle = computed(() => {
  if (jobActive.value) return "自动更新进行中";
  if (updateState.loading && !data.value) return "正在检查更新…";
  if (statusKey.value === "available") return "发现新版本";
  if (statusKey.value === "latest") return "当前已是最新版本";
  if (statusKey.value === "ahead") return "本地版本领先远端";
  return "检查更新失败";
});
const terminalJob = computed(() => !!(job.value && !jobActive.value && job.value.phase !== "queued"));
const progressPhases = ["preparing", "fetching", "merging", "restarting", "verifying", "success"];
const progressIndex = computed(() => {
  if (!job.value) return -1;
  if (job.value.phase === "rolled_back" || job.value.phase === "error") return -1;
  return progressPhases.indexOf(job.value.phase);
});

function stepTime(value) {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("zh-CN", { hour12: false });
}

function stopFast() {
  if (fastTimer) clearInterval(fastTimer);
  fastTimer = null;
}

function startFast() {
  stopFast();
  fastTicks = 0;
  pollHint.value = "";
  fastTimer = setInterval(async () => {
    fastTicks += 1;
    const before = job.value && job.value.phase;
    const res = await checkUpdate(false, true);
    const j = job.value;
    if (j && !ACTIVE.includes(j.phase)) {
      stopFast();
      submitting.value = false;
      if (j.phase === "success" || j.phase === "rolled_back") await checkUpdate(true, true);
      else await checkUpdate(true, true);
      return;
    }
    if (!res) pollHint.value = before && ["restarting", "verifying"].includes(before)
      ? "服务正在重启，页面会自动重连并同步状态…"
      : "暂时无法连接服务，正在重试…";
    else pollHint.value = "";
    if (fastTicks % 8 === 0) await checkUpdate(false, true);
  }, 1500);
}

async function manualCheck() {
  if (busy.value) return;
  actionMsg.value = "";
  pollHint.value = "";
  const res = await checkUpdate(true, false);
  if (res && res.job && ACTIVE.includes(res.job.phase)) startFast();
}

function askApply() {
  if (!canApply.value || busy.value) return;
  actionMsg.value = "";
  confirmOpen.value = true;
}

async function confirmApply() {
  if (busy.value || !data.value || !remote.value) return;
  submitting.value = true;
  actionMsg.value = "";
  try {
    const res = await post("/api/system/update/apply", { confirm: true, target: remote.value.sha });
    confirmOpen.value = false;
    actionOk.value = true;
    actionMsg.value = res.message || "已确认，自动更新任务已启动";
    updateState.data = { ...data.value, job: res.job };
    startFast();
  } catch (e) {
    confirmOpen.value = false;
    actionOk.value = false;
    actionMsg.value = e.message || "启动自动更新失败";
    await checkUpdate(true, true);
  } finally {
    submitting.value = false;
  }
}

function reloadPage() {
  window.location.reload();
}

onMounted(async () => {
  const res = await checkUpdate(true, false);
  if (res && res.job && ACTIVE.includes(res.job.phase)) startFast();
  slowTimer = setInterval(() => {
    if (!jobActive.value && !submitting.value) checkUpdate(false, true);
  }, 30000);
});

onBeforeUnmount(() => {
  stopFast();
  if (slowTimer) clearInterval(slowTimer);
});
</script>

<template>
  <div class="update-page">
    <div class="page-head">
      <h1>系统更新</h1>
      <span>检测 GitHub 仓库更新 · 管理员确认后自动升级本机服务</span>
    </div>

    <div v-if="!data && updateState.loading" class="card update-loading">正在检查仓库更新…</div>

    <template v-else>
      <!-- 当前版本 / 检查结果 -->
      <section class="card update-hero">
        <div class="update-hero-top">
          <div class="version-block">
            <div class="overline">当前运行版本</div>
            <div class="version-big">v{{ current.version || "—" }}</div>
            <div class="commit-line">
              <code>{{ current.short || "unknown" }}</code>
              <span v-if="current.branch"> · 分支 {{ current.branch }}</span>
              <span v-if="current.date"> · {{ current.date }}</span>
              <span v-if="current.author"> · {{ current.author }}</span>
            </div>
            <div v-if="current.subject" class="commit-subject">{{ current.subject }}</div>
          </div>
          <div class="update-status" :class="statusKey" role="status" aria-live="polite">
            <i aria-hidden="true"></i>
            <div>
              <b>{{ statusTitle }}</b>
              <span v-if="data && data.checkedAt">上次检查 {{ fmt(data.checkedAt) }}</span>
              <span v-else-if="updateState.loading">正在向 GitHub 查询 main…</span>
            </div>
          </div>
        </div>
        <div class="update-toolbar">
          <button type="button" :disabled="updateState.loading || busy" @click="manualCheck">
            {{ updateState.loading ? "正在检查…" : "重新检查更新" }}
          </button>
          <span class="muted">更新源：github.com/{{ (data && data.project && data.project.repoSlug) || "balareshe/watchpost" }} · main</span>
        </div>
      </section>

      <div v-if="actionMsg" class="update-action-msg" :class="actionOk ? 'ok' : 'err'" role="status">{{ actionMsg }}</div>
      <div v-if="updateState.error && !jobActive" class="update-action-msg err" role="alert">
        状态同步：{{ updateState.error }}
      </div>

      <!-- 发现更新：提示并确认 -->
      <section v-if="statusKey === 'available' && remote" class="card update-available">
        <div class="update-card-head">
          <div>
            <div class="overline">远端 main 有新提交</div>
            <h2>新版本 v{{ remote.version || "（版本号见提交）" }} 可用</h2>
          </div>
          <span class="tag-soft">待确认</span>
        </div>
        <div class="remote-grid">
          <div><span>远端版本</span><b>{{ remote.version ? "v" + remote.version : "—" }}</b></div>
          <div><span>提交</span><b><code>{{ remote.short }}</code></b></div>
          <div><span>提交作者</span><b>{{ remote.author || "—" }}</b></div>
          <div><span>提交时间</span><b>{{ remote.date ? fmt(remote.date) : "—" }}</b></div>
        </div>
        <pre v-if="remote.message" class="commit-message">{{ remote.message }}</pre>
        <div class="update-prompt">
          <div>
            <b>是否确认自动更新？</b>
            <p>点击后将自动备份运行时数据与配置、拉取并快进合并代码、重启本机服务并校验健康；任一步失败会自动回滚到当前版本。</p>
          </div>
          <button v-if="canApply" type="button" class="primary update-confirm-btn" :disabled="busy" @click="askApply">
            确认自动更新
          </button>
        </div>
        <div v-if="!canApply" class="manual-box">
          <b>当前部署方式无法在此自动应用：</b>
          <p>{{ (data && data.applyHint) || "请手动更新。" }}</p>
          <code>docker compose pull &amp;&amp; docker compose up -d</code>
        </div>
        <p v-if="current.dirty" class="dirty-warning">检测到本地已跟踪文件有未提交修改，为避免覆盖已停用自动应用。</p>
      </section>

      <section v-if="statusKey === 'latest'" class="card latest-card">
        <div class="latest-mark" aria-hidden="true">✓</div>
        <div>
          <h2>已是最新版本</h2>
          <p>当前运行的 v{{ current.version }}（{{ current.short }}）与 GitHub origin/main 一致，无需更新。</p>
        </div>
      </section>

      <section v-if="statusKey === 'ahead'" class="card latest-card ahead-card">
        <div class="latest-mark" aria-hidden="true">↑</div>
        <div>
          <h2>本地版本领先远端 main</h2>
          <p>当前本地 v{{ current.version }}（{{ current.short }}）包含 GitHub 远端还没有的提交（可能尚未推送或为本地定制），不会自动降级覆盖。</p>
        </div>
      </section>

      <!-- 更新任务：阶段、步骤、结果 -->
      <section v-if="job" class="card job-card" :class="'job-' + job.phase">
        <div class="update-card-head">
          <div>
            <div class="overline">自动更新任务 {{ job.jobId }}</div>
            <h2>{{ PHASE_LABEL[job.phase] || job.phase }}</h2>
          </div>
          <span v-if="job.phase === 'success'" class="tag-soft tag-ok">已完成</span>
          <span v-else-if="job.phase === 'rolled_back'" class="tag-soft tag-warn">已回滚</span>
          <span v-else-if="job.phase === 'error'" class="tag-soft tag-bad">失败</span>
          <span v-else class="tag-soft tag-working">进行中</span>
        </div>
        <p class="job-message" role="status" aria-live="polite">{{ job.message }}</p>

        <div v-if="progressIndex >= 0 || job.phase === 'success'" class="progress-track" aria-hidden="true">
          <i v-for="(p, idx) in progressPhases" :key="p" :class="{ done: idx < progressIndex || job.phase === 'success', now: idx === progressIndex }"></i>
        </div>
        <div v-if="job.phase === 'success'" class="job-actions">
          <button type="button" class="primary" @click="reloadPage">刷新页面以使用新版本</button>
        </div>
        <div v-if="job.phase === 'rolled_back' || job.phase === 'error'" class="job-actions">
          <button type="button" @click="manualCheck">重新检查更新</button>
        </div>

        <div v-if="pollHint" class="poll-hint">{{ pollHint }}</div>
        <ol v-if="job.steps && job.steps.length" class="job-log">
          <li v-for="(s, i) in job.steps" :key="i" :class="'step-' + s.phase">
            <span class="step-time">{{ stepTime(s.at) }}</span>
            <span class="step-text">{{ s.message }}</span>
          </li>
        </ol>
      </section>

      <!-- 作者信息与链接 -->
      <div class="update-meta-grid">
        <section class="card author-card">
          <div class="overline">关于作者</div>
          <div class="author-head">
            <div class="author-avatar" aria-hidden="true">摆</div>
            <div>
              <h2>{{ info.author }}</h2>
              <p>Watchpost（哨塔）作者 · 仓库所有人</p>
            </div>
          </div>
          <dl class="author-list">
            <div><dt>仓库作者</dt><dd><a :href="info.authorUrl" target="_blank" rel="noopener noreferrer">{{ info.author }}</a></dd></div>
            <div><dt>仓库所有人</dt><dd><a :href="info.ownerUrl || info.authorUrl" target="_blank" rel="noopener noreferrer">{{ info.owner }}</a></dd></div>
            <div><dt>项目仓库</dt><dd><a :href="info.repository" target="_blank" rel="noopener noreferrer">{{ info.repositoryLabel }}</a></dd></div>
            <div><dt>许可协议</dt><dd class="license-text">{{ info.license }}</dd></div>
          </dl>
        </section>

        <section class="card links-card">
          <div class="overline">更多内容</div>
          <h2>关注项目与作者</h2>
          <p>更新日志、完整文档与最新提交请查看 GitHub 仓库；作者的其他文章与动态发布在个人博客。</p>
          <div class="external-links">
            <a class="ext-link ext-primary" :href="info.repository" target="_blank" rel="noopener noreferrer">
              <span>GitHub 仓库</span><small>{{ info.repositoryLabel }} ↗</small>
            </a>
            <a class="ext-link" :href="info.blog" target="_blank" rel="noopener noreferrer">
              <span>作者博客</span><small>{{ info.blogLabel }} ↗</small>
            </a>
          </div>
        </section>
      </div>

      <!-- 声明 -->
      <section class="card disclosure-card">
        <div class="overline">声明</div>
        <h2>AI 辅助制作声明与更新须知</h2>
        <div class="disclosure-grid">
          <div>
            <h3>AI 辅助制作</h3>
            <p>本项目在开发与维护过程中使用 AI 编码助手辅助编写代码、测试、排查问题和撰写文档；需求、审核与发布由作者负责。AI 输出可能存在错误或遗漏，请在用于生产前自行评估与验证。</p>
          </div>
          <div>
            <h3>源代码开放 · 非商业许可</h3>
            <p>Watchpost 采用非商业源代码许可，允许个人学习与非营利自用，禁止商业使用；分发须保留版权声明、许可协议并署名。完整条款以仓库 LICENSE 为准。</p>
          </div>
          <div>
            <h3>自动更新须知</h3>
            <p>更新只会快进到官方仓库 main 的提交，不会覆盖本地未提交修改或运行时数据；更新前会自动备份数据与配置，重启服务期间后台会短暂断开。新版本可能包含需要重新绑定令牌 App、数据迁移或行为变更，请先阅读仓库文档。失败时会尝试自动回滚，仍建议自行保留独立备份。</p>
          </div>
          <div>
            <h3>容器 / 手动部署</h3>
            <p>本页的「确认自动更新」仅在 Windows 原生 git 部署可用；Docker 镜像部署请按页面提示执行 <code>docker compose pull &amp;&amp; docker compose up -d</code>，升级前备份命名卷。</p>
          </div>
        </div>
      </section>
    </template>

    <!-- 二次确认弹窗 -->
    <div v-if="confirmOpen" class="modal-mask" role="dialog" aria-modal="true" aria-labelledby="confirm-update-title">
      <div class="modal-card update-confirm-modal">
        <div class="overline">系统更新 · 最后确认</div>
        <h2 id="confirm-update-title">确认自动更新到 v{{ remote && (remote.version || remote.short) }}？</h2>
        <p class="modal-sub">从 <code>{{ current.short }}</code> 更新到 <code>{{ remote && remote.short }}</code>。确认后立即开始，无需再次操作。</p>
        <ul class="confirm-points">
          <li>自动备份运行时数据和配置到本机 <code>update-backups</code>；</li>
          <li>拉取 main 并快进合并，然后重启本机服务，期间页面可能短暂失联；</li>
          <li>新版本健康校验失败会自动回滚到 v{{ current.version }}；</li>
          <li>本次操作不会推送任何代码，也不会修改你的业务数据。</li>
        </ul>
        <div class="row-actions confirm-actions">
          <button type="button" class="primary" :disabled="submitting" @click="confirmApply">{{ submitting ? "正在启动…" : "确认并开始自动更新" }}</button>
          <button type="button" :disabled="submitting" @click="confirmOpen = false">取消</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.update-page {
  --u-ok: #15803d;
  --u-ok-bg: #eef7f0;
  --u-ok-line: #b7dcc2;
  --u-warn: #b45309;
  --u-warn-bg: #fff7ed;
  --u-warn-line: #f5c48a;
  --u-bad: #b42318;
  --u-bad-bg: #fef3f2;
  --u-bad-line: #fecdca;
  --u-soft: #f6f7f5;
}

.overline {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: var(--ink-3);
  text-transform: uppercase;
  margin-bottom: 8px;
}

.update-loading {
  color: var(--ink-3);
  font-size: 13px;
}

.update-hero {
  padding: 24px;
}

.update-hero-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 24px;
}

.version-big {
  font-size: 44px;
  line-height: 1.05;
  letter-spacing: -0.03em;
  font-weight: 700;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}

.commit-line {
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ink-3);
}

.commit-line code,
.manual-box code,
.update-confirm-modal code {
  font-family: ui-monospace, SFMono-Regular, Consolas, Menlo, monospace;
  font-size: 12px;
  color: var(--ink-2);
  background: var(--u-soft);
  border: 1px solid var(--line);
  border-radius: 4px;
  padding: 1px 5px;
}

.commit-subject {
  margin-top: 8px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

.update-status {
  flex: 0 0 auto;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px 16px;
  border-radius: 10px;
  border: 1px solid var(--line);
  background: var(--u-soft);
  max-width: 260px;
}

.update-status i {
  width: 8px;
  height: 8px;
  margin-top: 6px;
  border-radius: 50%;
  background: var(--ink-3);
  flex: 0 0 auto;
}

.update-status b {
  display: block;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ink);
}

.update-status span {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--ink-3);
}

.update-status.latest {
  background: var(--u-ok-bg);
  border-color: var(--u-ok-line);
}
.update-status.latest i { background: var(--u-ok); }
.update-status.latest b { color: var(--u-ok); }

.update-status.available,
.update-status.working {
  background: var(--u-warn-bg);
  border-color: var(--u-warn-line);
}
.update-status.available i,
.update-status.working i { background: #f97316; }
.update-status.available b,
.update-status.working b { color: var(--u-warn); }

.update-status.error {
  background: var(--u-bad-bg);
  border-color: var(--u-bad-line);
}
.update-status.error i { background: var(--u-bad); }
.update-status.error b { color: var(--u-bad); }

.update-status.ahead {
  background: #eff6ff;
  border-color: #bfdbfe;
}
.update-status.ahead i { background: #1d4ed8; }
.update-status.ahead b { color: #1d4ed8; }
.ahead-card {
  background: #eff6ff;
  border-color: #bfdbfe;
}
.ahead-card .latest-mark { background: #1d4ed8; }
.ahead-card h2 { color: #1d4ed8; }

.update-toolbar {
  margin-top: 24px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.update-action-msg {
  padding: 10px 16px;
  margin-bottom: 14px;
  border-radius: 8px;
  font-size: 12.5px;
  line-height: 1.65;
  border: 1px solid var(--line);
  background: var(--u-soft);
  color: var(--ink-2);
}
.update-action-msg.ok {
  color: var(--u-ok);
  background: var(--u-ok-bg);
  border-color: var(--u-ok-line);
}
.update-action-msg.err {
  color: var(--u-bad);
  background: var(--u-bad-bg);
  border-color: var(--u-bad-line);
}

.update-card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 16px;
}

.update-card-head h2 {
  margin: 0;
  font-size: 20px;
  line-height: 1.35;
  font-weight: 700;
  color: var(--ink);
}

.tag-soft {
  flex: 0 0 auto;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  line-height: 20px;
  color: var(--u-warn);
  background: var(--u-warn-bg);
  border: 1px solid var(--u-warn-line);
}
.tag-ok { color: var(--u-ok); background: var(--u-ok-bg); border-color: var(--u-ok-line); }
.tag-warn { color: var(--u-warn); background: var(--u-warn-bg); border-color: var(--u-warn-line); }
.tag-bad { color: var(--u-bad); background: var(--u-bad-bg); border-color: var(--u-bad-line); }
.tag-working { color: var(--ink-2); background: var(--u-soft); border-color: var(--line); }

.update-available {
  padding: 24px;
  border-color: #f2d1a8;
  background: #fffdf9;
}

.remote-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 16px;
}

.remote-grid > div {
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fff;
}

.remote-grid span {
  display: block;
  font-size: 11.5px;
  color: var(--ink-3);
  margin-bottom: 4px;
}

.remote-grid b {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
  word-break: break-word;
}

.commit-message {
  margin: 0 0 16px;
  padding: 12px 16px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid var(--line);
  font-family: ui-monospace, SFMono-Regular, Consolas, Menlo, monospace;
  font-size: 12.5px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--ink-2);
}

.update-prompt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 16px;
  border-radius: 10px;
  background: var(--u-warn-bg);
  border: 1px solid var(--u-warn-line);
}

.update-prompt b {
  font-size: 14px;
  color: var(--ink);
}

.update-prompt p {
  margin: 4px 0 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--ink-2);
  max-width: 62ch;
}

.update-confirm-btn {
  flex: 0 0 auto;
  font-weight: 700;
  padding: 9px 16px;
}

.manual-box {
  margin-top: 16px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fff;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--ink-2);
}
.manual-box p { margin: 4px 0 8px; }
.manual-box code { display: inline-block; padding: 4px 8px; }

.dirty-warning {
  margin: 12px 0 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--u-bad);
}

.latest-card {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 20px 24px;
  background: var(--u-ok-bg);
  border-color: var(--u-ok-line);
}
.latest-mark {
  width: 36px;
  height: 36px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--u-ok);
  color: #fff;
  font-size: 18px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
}
.latest-card h2 {
  margin: 0 0 4px;
  font-size: 15px;
  color: var(--u-ok);
}
.latest-card p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ink-2);
}

.job-card {
  padding: 24px;
}

.job-card.job-success { border-color: var(--u-ok-line); background: #fbfefb; }
.job-card.job-error { border-color: var(--u-bad-line); background: #fffbfb; }
.job-card.job-rolled_back { border-color: var(--u-warn-line); background: #fffdf9; }

.job-message {
  margin: 0 0 12px;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-2);
}

.progress-track {
  display: flex;
  gap: 6px;
  margin: 16px 0;
}
.progress-track i {
  flex: 1 1 0;
  height: 4px;
  border-radius: 999px;
  background: var(--line);
}
.progress-track i.done { background: var(--u-ok); }
.progress-track i.now { background: #f97316; }

.job-actions {
  margin: 12px 0 0;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.poll-hint {
  margin-top: 12px;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--u-warn-bg);
  border: 1px solid var(--u-warn-line);
  font-size: 12px;
  color: var(--u-warn);
}

.job-log {
  list-style: none;
  margin: 16px 0 0;
  padding: 12px 16px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: #fff;
  font-size: 12px;
  line-height: 1.7;
  max-height: 240px;
  overflow-y: auto;
}
.job-log li {
  display: flex;
  gap: 12px;
  padding: 3px 0;
  color: var(--ink-2);
}
.job-log li:last-child { font-weight: 600; color: var(--ink); }
.step-time {
  flex: 0 0 auto;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
  font-family: ui-monospace, SFMono-Regular, Consolas, Menlo, monospace;
}
.step-text { word-break: break-word; }
.job-log li.step-error .step-text,
.job-log li.step-rolled_back .step-text { color: var(--u-bad); }
.job-log li.step-success .step-text { color: var(--u-ok); }

.update-meta-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  margin-bottom: 14px;
}
.update-meta-grid .card { margin-bottom: 0; padding: 24px; }

.update-meta-grid h2,
.disclosure-card h2 {
  margin: 0 0 8px;
  font-size: 17px;
  line-height: 1.4;
  font-weight: 700;
  color: var(--ink);
}

.author-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.author-avatar {
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  border-radius: 12px;
  background: var(--ink);
  color: #fff;
  font-size: 18px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
}
.author-head h2 { margin: 0 0 2px; font-size: 16px; }
.author-head p { margin: 0; font-size: 12px; color: var(--ink-3); }

.author-list {
  margin: 0;
  border-top: 1px solid var(--line);
}
.author-list > div {
  display: flex;
  gap: 12px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: 12.5px;
  line-height: 1.65;
}
.author-list > div:last-child { border-bottom: 0; }
.author-list dt {
  flex: 0 0 72px;
  color: var(--ink-3);
}
.author-list dd {
  margin: 0;
  min-width: 0;
  color: var(--ink-2);
  word-break: break-word;
}
.author-list a {
  color: #15803d;
  text-decoration: underline;
  text-underline-offset: 3px;
}
.license-text { color: var(--ink-2); }

.links-card p,
.disclosure-card p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.75;
  color: var(--ink-2);
}

.external-links {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 16px;
}
.ext-link {
  display: inline-flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 16px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: #fff;
  color: var(--ink);
  text-decoration: none;
  min-width: 160px;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}
.ext-link span { font-size: 13px; font-weight: 600; }
.ext-link small { font-size: 11.5px; color: var(--ink-3); }
.ext-link:hover { border-color: #9aa4ae; background: var(--u-soft); }
.ext-link:focus-visible { outline: 2px solid #15803d; outline-offset: 2px; }
.ext-primary {
  background: var(--ink);
  border-color: var(--ink);
  color: #fff;
}
.ext-primary small { color: #b8c0c8; }
.ext-primary:hover { background: #323941; border-color: #323941; }

.disclosure-card {
  padding: 24px;
}
.disclosure-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px 24px;
  margin-top: 16px;
}
.disclosure-grid h3 {
  margin: 0 0 4px;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}

.update-confirm-modal {
  max-width: 520px;
}
.update-confirm-modal h2 {
  margin: 4px 0 8px;
  font-size: 20px;
  line-height: 1.4;
}
.confirm-points {
  margin: 0;
  padding-left: 20px;
  font-size: 12.5px;
  line-height: 1.8;
  color: var(--ink-2);
}
.confirm-actions {
  margin-top: 20px;
}

@media (max-width: 760px) {
  .update-hero { padding: 16px; }
  .update-hero-top { flex-direction: column; gap: 16px; }
  .update-status { max-width: none; width: 100%; }
  .version-big { font-size: 36px; }
  .remote-grid { grid-template-columns: 1fr 1fr; }
  .update-available, .job-card, .disclosure-card { padding: 16px; }
  .update-prompt { flex-direction: column; align-items: stretch; gap: 12px; }
  .update-confirm-btn { width: 100%; }
  .update-meta-grid { grid-template-columns: 1fr; }
  .update-meta-grid .card { padding: 16px; }
  .disclosure-grid { grid-template-columns: 1fr; gap: 12px; }
  .update-card-head h2 { font-size: 18px; }
}
</style>
