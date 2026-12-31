<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from "vue";
import { get, post, patch, del, fmt } from "../api";
import { session, isAdmin } from "../store";

const list = ref([]);
const loading = ref(true);
const msg = ref("");
const msgOk = ref(false);
const busy = ref(false);
const form = ref({ username: "", role: "viewer", name: "" });
const shownToken = ref(null);
const copied = ref(false);
const nodeOptions = ref([]);
const permUser = ref(null);
const permSelected = ref([]);
const permBusy = ref(false);

const isReady = (u) => u.state === "active" && u.mfaEnabled;
const activeCount = computed(() => list.value.filter(isReady).length);
const pendingCount = computed(() => list.value.filter((u) => !isReady(u)).length);

const ROLE_OPTIONS = [
  { value: "admin", label: "管理员（全部权限）" },
  { value: "maintainer", label: "维护人员（按授权节点操作，不能管账号）" },
  { value: "viewer", label: "只读（只看概览/授权节点）" }
];

function roleClass(role) {
  return role === "admin" ? "monitoring" : role === "maintainer" ? "investigating" : "resolved";
}

function note(text, ok) {
  msg.value = text || "";
  msgOk.value = !!ok;
}

function isSelf(u) {
  return u.id === session.id;
}

async function load() {
  try {
    const [data, nodes] = await Promise.all([
      get("/api/users"),
      get("/api/nodes").catch(() => ({ nodes: [] }))
    ]);
    list.value = data.users || [];
    nodeOptions.value = nodes.nodes || [];
  } catch (e) {
    note("加载失败：" + e.message, false);
  } finally {
    loading.value = false;
  }
}

function presentToken(res, label) {
  copied.value = false;
  shownToken.value = {
    code: res.code,
    username: res.username || "",
    label,
    expiresAt: res.expiresAt,
    ttlSec: res.ttlSec
  };
}

async function add() {
  if (busy.value) return;
  const username = form.value.username.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$/.test(username)) {
    note("用户名需为 3–32 位，仅限字母、数字、下划线、点或连字符，且以字母或数字开头", false);
    return;
  }
  busy.value = true;
  try {
    const res = await post("/api/users", { username, role: form.value.role, name: form.value.name.trim() });
    note("成员已创建，状态为「待绑定」。请把 5 位绑定邀请码交给成员，由本人用令牌 App 扫码绑定并设置密码。", true);
    form.value = { username: "", role: "viewer", name: "" };
    await load();
    presentToken({ ...res.invite, username: res.user.username }, "成员首次绑定邀请码");
  } catch (e) {
    note("创建失败：" + e.message, false);
  } finally {
    busy.value = false;
  }
}

async function issue(u, purpose) {
  try {
    const res = await post("/api/auth/tokens", { purpose, username: u.username });
    const label = {
      invite: "成员首次绑定邀请码",
      reset: "重置密码并重新绑定令牌 App 邀请码"
    }[purpose] || "一次性绑定邀请码";
    presentToken(res, label);
    note("已签发新的 " + label + "，该账号旧的邀请码同时失效。", true);
  } catch (e) {
    note("签发失败：" + e.message, false);
  }
}

async function copyToken() {
  if (!shownToken.value) return;
  const code = shownToken.value.code;
  try {
    await navigator.clipboard.writeText(code);
    copied.value = true;
  } catch {
    copied.value = false;
    note("浏览器不允许自动复制，请手动选中令牌复制。", false);
  }
}

async function saveRole(u, role) {
  try {
    await patch(`/api/users/${u.id}`, { role });
    await load();
    note("角色已更新", true);
  } catch (e) {
    note(e.message, false);
    await load();
  }
}

async function toggle(u) {
  try {
    await patch(`/api/users/${u.id}`, { enabled: u.enabled === false });
    await load();
    note(u.enabled === false ? "账号已启用" : "账号已停用，其会话与未使用令牌已失效", true);
  } catch (e) {
    note(e.message, false);
  }
}

async function remove(u) {
  if (!confirm(`删除成员「${u.username}」？其登录会话与令牌会立即失效，操作不可恢复。`)) return;
  try {
    await del(`/api/users/${u.id}`);
    await load();
    note("已删除成员 " + u.username, true);
  } catch (e) {
    note(e.message, false);
  }
}

function nodeName(id) {
  const n = nodeOptions.value.find((x) => String(x.id) === String(id));
  return n ? n.name : "已不存在的节点";
}

function openPermissions(u) {
  permUser.value = u;
  permSelected.value = u.allNodes
    ? nodeOptions.value.map((n) => String(n.id))
    : [...(u.managedNodeIds || [])].map(String);
}

function closePermissions() {
  if (permBusy.value) return;
  permUser.value = null;
  permSelected.value = [];
}

function togglePermission(id) {
  const key = String(id);
  if (permSelected.value.includes(key)) permSelected.value = permSelected.value.filter((x) => x !== key);
  else permSelected.value = [...permSelected.value, key];
}

async function savePermissions() {
  if (!permUser.value || permBusy.value) return;
  permBusy.value = true;
  const target = permUser.value;
  try {
    await patch(`/api/users/${target.id}`, { managedNodeIds: permSelected.value });
    permUser.value = null;
    await load();
    note(`已更新 ${target.username} 的节点权限（${permSelected.value.length} 个节点）`, true);
  } catch (e) {
    note("保存节点权限失败：" + e.message, false);
  } finally {
    permBusy.value = false;
  }
}

function mailStatus(u) {
  if (u.state !== "active") return "等待成员用邀请码绑定令牌 App 并设置密码";
  if (!u.mfaEnabled) return "密码已存在，但尚未绑定令牌 App · 需用重置邀请码重新绑定后才能登录";
  if (!session.emailServiceEnabled) return "邮箱服务未开启 · 无需验证邮箱";
  if (u.emailVerified) return "邮箱已验证 · " + u.email;
  return (u.email ? "邮箱未验证 · " + u.email : "未绑定邮箱") + (u.role === "admin" ? " · 管理员每小时提醒一次" : " · 成员使用后台前必须完成验证");
}

function onKeydown(e) {
  if (e.key === "Escape") {
    shownToken.value = null;
    closePermissions();
  }
}

onMounted(() => {
  load();
  window.addEventListener("keydown", onKeydown);
});
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));
</script>

<template>
  <div class="page-head">
    <h1>用户</h1>
    <span v-if="list.length">共 {{ list.length }} 人 · 已激活 {{ activeCount }} · 待绑定 {{ pendingCount }}</span>
  </div>

  <div v-if="isAdmin()" class="card auth-rules">
    <h2>成员接入流程</h2>
    <div class="flow-grid">
      <div><b>01</b><span>管理员创建成员，系统生成 5 位一次性绑定邀请码（只显示一次）。</span></div>
      <div><b>02</b><span>成员在「首次绑定 / 重置令牌 App」输入邀请码，用令牌 App 扫描二维码（或手动密钥），设置 30–128 位强密码，并提交 App 当前 6 位动态码。</span></div>
      <div><b>03</b><span>邮箱服务开启时，普通成员还必须绑定并验证邮箱才能使用后台。</span></div>
      <div><b>04</b><span>以后每次登录都要：用户名 + 密码 + 令牌 App 当前 6 位动态码（每 30 秒更新、一次一用）。</span></div>
    </div>
  </div>

  <div v-if="isAdmin()" class="card">
    <h2>创建成员</h2>
    <div class="row2">
      <div>
        <label for="new-username">用户名</label>
        <input id="new-username" v-model="form.username" type="text" maxlength="32" autocapitalize="none" spellcheck="false" placeholder="3–32 位字母、数字、_ . -" autocomplete="off" />
      </div>
      <div>
        <label for="new-role">角色</label>
        <select id="new-role" v-model="form.role">
          <option v-for="r in ROLE_OPTIONS" :key="r.value" :value="r.value">{{ r.label }}</option>
        </select>
      </div>
    </div>
    <label for="new-name">备注名（可空）</label>
    <input id="new-name" v-model="form.name" type="text" maxlength="40" placeholder="例如：值班同事" autocomplete="off" />
    <div class="row-actions">
      <button class="primary" :disabled="busy" @click="add">{{ busy ? "正在创建…" : "创建成员并生成绑定邀请码" }}</button>
      <span class="msg" :class="msgOk ? 'ok' : 'err'" role="status">{{ msg }}</span>
    </div>
    <p class="field-hint">新成员不能由管理员代设密码或代绑令牌 App：必须本人用邀请码扫码绑定、设置密码并提交 App 动态码。</p>
  </div>

  <div class="card">
    <h2>成员账号</h2>
    <p v-if="loading" class="empty">加载中…</p>
    <p v-else-if="!list.length" class="empty">还没有成员</p>
    <div v-for="u in list" :key="u.id" class="item user-item">
      <div class="user-head">
        <span class="user-name">{{ u.username }}</span>
        <span v-if="u.name" class="muted">{{ u.name }}</span>
        <span class="badge" :class="roleClass(u.role)">{{ u.role === "admin" ? "管理员" : u.role === "maintainer" ? "维护人员" : "只读" }}</span>
        <span class="badge" :class="isReady(u) ? 'resolved' : 'pending'">{{ isReady(u) ? "正常" : (u.state === "active" ? "待绑定令牌 App" : "待绑定") }}</span>
        <span v-if="isSelf(u)" class="badge self-badge">当前账号</span>
        <span v-if="u.enabled === false" class="badge danger-badge">已停用</span>
      </div>
      <div class="item-s">
        创建 {{ fmt(u.createdAt) }} · 最后登录 {{ u.lastLoginAt ? fmt(u.lastLoginAt) : "从未" }}
        <template v-if="u.passwordUpdatedAt"> · 密码更新 {{ fmt(u.passwordUpdatedAt) }}</template>
      </div>
      <div class="user-mail" :class="{ ok: u.emailVerified, warn: u.state === 'active' && session.emailServiceEnabled && !u.emailVerified }">
        {{ mailStatus(u) }}
      </div>
      <div class="node-scope-row">
        <span class="scope-label">可管理节点</span>
        <template v-if="u.role === 'admin'">
          <span class="badge resolved">全部节点</span><span class="muted">管理员拥有全部节点权限</span>
        </template>
        <template v-else-if="u.allNodes">
          <span class="badge resolved">全部节点</span><span class="muted">旧版权限未限制，可点右侧按钮按节点收窄</span>
        </template>
        <template v-else-if="(u.managedNodeIds || []).length">
          <span v-for="nid in u.managedNodeIds" :key="nid" class="node-chip">{{ nodeName(nid) }}</span>
        </template>
        <template v-else>
          <span class="badge pending">未分配节点</span><span class="muted">{{ u.role === "viewer" ? "概览不显示监控节点" : "不能在节点页操作任何节点" }}</span>
        </template>
        <button v-if="u.role !== 'admin'" type="button" class="link-btn scope-edit" @click="openPermissions(u)">
          {{ u.role === "viewer" ? "配置可见节点" : "配置可管理节点" }}
        </button>
      </div>
      <div v-if="isAdmin()" class="row-actions user-actions">
        <template v-if="u.state !== 'active'">
          <button class="primary" @click="issue(u, 'invite')">生成绑定邀请码</button>
        </template>
        <template v-else>
          <button v-if="!session.emailServiceEnabled" :class="{ primary: !u.mfaEnabled }" @click="issue(u, 'reset')">{{ u.mfaEnabled ? "重置密码 / 令牌 App" : "生成重置邀请码以绑定令牌 App" }}</button>
        </template>
        <select v-if="!isSelf(u)" :value="u.role" aria-label="修改角色" @change="saveRole(u, $event.target.value)">
          <option value="admin">管理员</option>
          <option value="maintainer">维护人员</option>
          <option value="viewer">只读</option>
        </select>
        <button v-if="!isSelf(u)" @click="toggle(u)">{{ u.enabled === false ? "启用" : "停用" }}</button>
        <button v-if="!isSelf(u)" class="danger" @click="remove(u)">删除</button>
      </div>
    </div>
    <p v-if="isAdmin()" class="field-hint">
      5 位随机码只是绑定/重置邀请码：成员在绑定页用它换取令牌 App 二维码，之后每次登录的 6 位动态码由 App 本地生成，不需要管理员再签发。重置邀请码会清除该成员旧会话、重置密码并要求重新绑定令牌 App；邮箱开启时请由服务器管理员用令牌工具签发紧急重置邀请码。
    </p>
  </div>

  <div v-if="shownToken" class="modal-mask" role="dialog" aria-modal="true" aria-labelledby="token-modal-title" @click.self="shownToken = null">
    <div class="modal-card token-card">
      <div class="eyebrow">{{ shownToken.label }}</div>
      <h2 id="token-modal-title">{{ shownToken.username }}</h2>
      <div class="token-display" aria-label="5 位一次性绑定邀请码">{{ shownToken.code }}</div>
      <p class="token-expire">有效期至 {{ fmt(shownToken.expiresAt) }}，仅可使用一次。它只用于开始绑定令牌 App；关闭后不会再次显示。</p>
      <div class="row-actions token-actions">
        <button class="primary" @click="copyToken">{{ copied ? "已复制" : "复制邀请码" }}</button>
        <button @click="shownToken = null">我已转交，关闭</button>
      </div>
    </div>
  </div>

  <div v-if="permUser" class="modal-mask" role="dialog" aria-modal="true" aria-labelledby="perm-modal-title" @click.self="closePermissions">
    <div class="modal-card perm-card">
      <div class="eyebrow">用户 · 节点权限</div>
      <h2 id="perm-modal-title">{{ permUser.username }} 可管理的节点</h2>
      <p class="modal-sub">
        {{ permUser.role === "viewer"
          ? "只读成员不能修改节点；被勾选的节点会在其后台概览中只读显示，未勾选则不显示。"
          : "维护人员只能查看并操作被勾选的节点（调整顺序、慢阈值或删除）；未勾选则在概览与节点页都不可见，也不能新增节点。" }}
      </p>
      <p v-if="!nodeOptions.length" class="empty">当前还没有任何监控节点。请先添加节点，再回来分配权限。</p>
      <template v-else>
        <div class="perm-tools">
          <span class="muted">已选 {{ permSelected.length }} / {{ nodeOptions.length }}</span>
          <button type="button" class="link-btn" @click="permSelected = nodeOptions.map((n) => String(n.id))">全选当前节点</button>
          <span class="dot-sep">·</span>
          <button type="button" class="link-btn" @click="permSelected = []">清空</button>
        </div>
        <div class="perm-list">
          <label v-for="n in nodeOptions" :key="n.id" class="perm-option" :class="{ checked: permSelected.includes(String(n.id)) }">
            <input type="checkbox" :checked="permSelected.includes(String(n.id))" @change="togglePermission(n.id)" />
            <span class="perm-copy">
              <b>{{ n.name }}</b>
              <small>{{ n.builtin ? "Gatus 内置节点" : "自定义节点" }} · {{ n.enabled === false ? "已停用" : "启用中" }} · {{ n.id }}</small>
            </span>
          </label>
        </div>
      </template>
      <div class="row-actions perm-actions">
        <button type="button" class="primary" :disabled="permBusy" @click="savePermissions">{{ permBusy ? "正在保存…" : "保存节点权限" }}</button>
        <button type="button" :disabled="permBusy" @click="closePermissions">取消</button>
      </div>
    </div>
  </div>
</template>
