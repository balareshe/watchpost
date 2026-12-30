<script setup>
import { onMounted, onBeforeUnmount, watch, ref } from "vue";
import { useRouter, useRoute } from "vue-router";
import { session, loadSession, refreshSession, resetSession, logout, isViewer, roleLabel } from "./store";
import { get } from "./api";
import Login from "./views/Login.vue";
import Setup from "./views/Setup.vue";
import Bind from "./views/Bind.vue";
import ForgotPassword from "./views/ForgotPassword.vue";
import EmailRequired from "./views/EmailRequired.vue";
import EmailVerifyForm from "./components/EmailVerifyForm.vue";
import { updateState, checkUpdate, resetUpdateState } from "./updateStore";

const router = useRouter();
const route = useRoute();
const version = ref("");
const statusLoaded = ref(false);
const bootstrapRequired = ref(false);
const emailEnabled = ref(false);
const authMode = ref("login");
const authNotice = ref("");
const reminderOpen = ref(false);
let poller = null;

// 每个页面允许的角色
const ALLOWED = {
  dash: ["admin", "maintainer", "viewer"],
  tickets: ["admin", "maintainer"],
  ticket: ["admin", "maintainer"],
  incidents: ["admin", "maintainer"],
  announcements: ["admin", "maintainer"],
  maintenance: ["admin", "maintainer"],
  nodes: ["admin", "maintainer"],
  users: ["admin"],
  site: ["admin"],
  notifications: ["admin"],
  settings: ["admin", "maintainer", "viewer"],
  update: ["admin"]
};

const NAV = [
  { name: "dash", label: "概览" },
  { name: "tickets", label: "工单" },
  { name: "incidents", label: "事件" },
  { name: "announcements", label: "公告" },
  { name: "maintenance", label: "维护" },
  { name: "nodes", label: "节点" },
  { name: "users", label: "用户" },
  { name: "site", label: "系统设置" },
  { name: "notifications", label: "通知" },
  { name: "settings", label: "设置" }
];

async function loadAuthStatus() {
  try {
    const state = await get("/api/auth/status");
    bootstrapRequired.value = !!state.bootstrapRequired;
    emailEnabled.value = !!state.emailServiceEnabled;
  } catch {
    bootstrapRequired.value = false;
  }
}

async function onAuthed() {
  authNotice.value = "";
  authMode.value = "login";
  await loadSession(false);
}

function onSwitch(mode) {
  authNotice.value = "";
  authMode.value = mode;
}

function onResetDone(message) {
  authNotice.value = message || "密码与令牌 App 绑定已重置，请使用新的 6 位动态码 + 新密码登录";
  authMode.value = "login";
}

async function onBootstrapDone() {
  bootstrapRequired.value = false;
  authMode.value = "login";
  await loadSession();
}

onMounted(async () => {
  await loadAuthStatus();
  statusLoaded.value = true;
  if (!bootstrapRequired.value) {
    await loadSession();
    if (session.authed && session.emailReminderDue) reminderOpen.value = true;
  }
  get("/api/health").then((h) => { version.value = h.version || ""; }).catch(() => {});
  window.addEventListener("auth:expired", () => {
    resetSession();
    resetUpdateState();
    reminderOpen.value = false;
    authMode.value = "login";
  });
  window.addEventListener("auth:email-required", () => { refreshSession(); });
  // 每分钟静默拉一次身份：后端会在「距上次提醒满 1 小时」时返回 emailReminderDue=true
  poller = setInterval(async () => {
    if (session.authed) {
      await refreshSession();
      if (session.emailReminderDue && !session.emailVerificationRequired) reminderOpen.value = true;
      if (session.authed && session.role === "admin") checkUpdate(false, true);
    }
  }, 60000);
});

onBeforeUnmount(() => poller && clearInterval(poller));

watch(
  () => [session.authed, session.role],
  () => {
    if (session.authed && session.role === "admin") checkUpdate(false, true);
    if (!session.authed) resetUpdateState();
  }
);

watch(
  () => [route.name, session.role, session.authed, session.emailVerificationRequired],
  () => {
    if (!session.authed || session.emailVerificationRequired) return;
    const roles = ALLOWED[route.name] || ["admin"];
    if (!roles.includes(session.role)) router.replace({ name: "dash" });
  },
  { immediate: true }
);

function visible(item) {
  const roles = ALLOWED[item.name] || ["admin"];
  return roles.includes(session.role);
}

function go(name) {
  router.push({ name });
}

async function doLogout() {
  await logout();
  resetUpdateState();
  reminderOpen.value = false;
  authNotice.value = "";
  authMode.value = "login";
  router.push({ name: "dash" });
}

async function onReminderVerified() {
  reminderOpen.value = false;
  await refreshSession();
}
</script>

<template>
  <div v-if="!statusLoaded" class="booting">加载中…</div>

  <Setup v-else-if="bootstrapRequired" @done="onBootstrapDone" />

  <template v-else>
    <div v-if="!session.ready" class="booting">加载中…</div>

    <template v-else-if="!session.authed">
      <Login
        v-if="authMode === 'login'"
        :email-enabled="emailEnabled"
        :notice="authNotice"
        @switch="onSwitch"
      />
      <Bind v-else-if="authMode === 'bind'" @back="onSwitch('login')" @done="onAuthed" @reset-done="onResetDone" />
      <ForgotPassword
        v-else-if="authMode === 'forgot'"
        :email-enabled="emailEnabled"
        @back="onSwitch('login')"
        @reset-done="onResetDone"
      />
    </template>

    <EmailRequired v-else-if="session.emailVerificationRequired" />

    <div v-else class="shell">
      <aside class="side">
        <div class="side-brand">
          站点状态
          <span>事件 · 公告 · 维护 · 节点</span>
        </div>

        <nav>
          <button
            v-for="item in NAV.filter(visible)"
            :key="item.name"
            :class="{ on: route.name === item.name }"
            @click="go(item.name)"
          >{{ item.label }}</button>
        </nav>

        <!-- 系统更新入口固定在侧栏底部（仅管理员），不随上方导航滚动 -->
        <div v-if="session.role === 'admin'" class="side-pin">
          <button
            type="button"
            class="side-pin-btn"
            :class="{ on: route.name === 'update' }"
            @click="go('update')"
          >
            <span>系统更新</span>
            <span v-if="updateState.data && updateState.data.updateAvailable" class="update-pill">有新版本</span>
          </button>
        </div>

        <div class="side-foot">
          <div class="side-user">
            {{ session.username }}
            <span class="side-role">{{ roleLabel(session.role) }}</span>
          </div>
          <button class="link" @click="doLogout">退出登录</button>
          <a href="/" target="_blank" rel="noopener">查看站点 ›</a>
          <span class="ver">v{{ (updateState.data && updateState.data.current && updateState.data.current.version) || version }}</span>
        </div>
      </aside>

      <main class="content">
        <div v-if="isViewer()" class="readonly-note">
          当前账号为<strong>只读</strong>，只能查看概览。需要操作请联系管理员。
        </div>
        <router-view />
      </main>
    </div>

    <!-- 管理员邮箱提醒：SMTP 已开启且管理员未验证邮箱时，首次提示后每满 1 小时再次提示 -->
    <div v-if="reminderOpen && session.authed && !session.emailVerificationRequired" class="modal-mask" role="dialog" aria-modal="true" aria-labelledby="reminder-title">
      <div class="modal-card reminder-card">
        <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>
        <h2 id="reminder-title">完善管理员邮箱</h2>
        <p class="modal-sub">管理员不强制验证邮箱，可以继续使用后台。绑定并验证邮箱后可用于接收告警，以及以后通过邮箱重置密码。未验证前系统每小时提醒一次。</p>
        <EmailVerifyForm :initial-email="session.email" @verified="onReminderVerified" />
        <div class="row-actions spaced-top">
          <button type="button" class="link-btn" @click="reminderOpen = false">稍后提醒（1 小时后）</button>
        </div>
      </div>
    </div>
  </template>
</template>
