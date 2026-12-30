<script setup>
import { ref, onMounted } from "vue";
import { get, post } from "../api";

const msg = ref("");
const msgOk = ref(false);
const testMsg = ref("");
const testOk = ref(false);
const loading = ref(true);
const recipients = ref([]);

const previewHtml = ref("");
const previewSubject = ref("");
const previewDevice = ref("desktop");
const previewLoading = ref(false);
const previewError = ref("");

const VARS = ["{site}", "{title}", "{components}", "{severity}", "{summary}", "{status}", "{time}", "{url}"];

const form = ref({
  enabled: false,
  smtpHost: "",
  smtpPort: 465,
  smtpUser: "",
  smtpPass: "",
  smtpFrom: "",
  smtpSecure: true,
  subject: "[{site}] {title}",
  body: ""
});

const testEmail = ref("");

function note(text, ok) {
  msg.value = text || "";
  msgOk.value = !!ok;
}

function noteTest(text, ok) {
  testMsg.value = text || "";
  testOk.value = !!ok;
}

async function refreshPreview() {
  previewLoading.value = true;
  previewError.value = "";
  try {
    const res = await post("/api/settings/email-preview", {
      subject: form.value.subject || "",
      body: form.value.body || ""
    });
    previewHtml.value = res.html || "";
    previewSubject.value = res.subject || "";
  } catch (e) {
    previewError.value = e.message || "预览生成失败";
  } finally {
    previewLoading.value = false;
  }
}

async function load() {
  loading.value = true;
  try {
    const data = await get("/api/settings/full");
    const n = data.notify || {};
    form.value = {
      enabled: !!n.enabled,
      smtpHost: n.smtpHost || "",
      smtpPort: n.smtpPort || 465,
      smtpUser: n.smtpUser || "",
      smtpPass: "",
      smtpFrom: n.smtpFrom || "",
      smtpSecure: n.smtpSecure !== false,
      subject: n.subject || "[{site}] {title}",
      body: n.body || ""
    };
    const users = await get("/api/users").catch(() => ({ users: [] }));
    recipients.value = (users.users || [])
      .filter((u) => u.enabled !== false && u.state === "active" && u.emailVerified && u.email)
      .map((u) => u.email);
    if (!testEmail.value && recipients.value.length) testEmail.value = recipients.value[0];
    await refreshPreview();
  } catch (e) {
    note("加载失败：" + e.message, false);
  } finally {
    loading.value = false;
  }
}

async function save() {
  try {
    await post("/api/settings", { notify: { ...form.value, smtpPort: Number(form.value.smtpPort) || 465 } });
    form.value.smtpPass = "";
    note("已保存。邮件通知和安全验证码都会使用新的响应式 HTML 模板。", true);
    await refreshPreview();
  } catch (e) {
    note("保存失败：" + e.message, false);
  }
}

async function sendTest() {
  if (!testEmail.value) {
    noteTest("请填写测试收件邮箱", false);
    return;
  }
  try {
    const res = await post("/api/settings/test", { email: testEmail.value });
    noteTest(res.message || "已发送", true);
  } catch (e) {
    noteTest(e.message, false);
  }
}

function insertVar(target, v) {
  if (target === "subject") form.value.subject += v;
  else form.value.body += v;
}

onMounted(load);
</script>

<template>
  <div class="page-head"><h1>通知</h1><span>发现异常时自动发邮件给所有已激活且已验证邮箱的账号</span></div>

  <div class="card">
    <h2>邮件通知开关</h2>
    <label class="inline">
      <input v-model="form.enabled" type="checkbox" />
      <span>启用事件邮件通知（新建事件时自动发送）</span>
    </label>
    <p class="muted" style="margin-top: 8px">
      收件人：<strong>{{ recipients.length }} 个已验证邮箱的启用账号</strong>
      <template v-if="recipients.length">（{{ recipients.join("、") }}）</template>
    </p>
    <p class="field-hint">未开启 SMTP 时，登录与邮箱验证不走邮件；开启后普通成员必须绑定并验证邮箱才能使用后台。</p>
  </div>

  <div class="card">
    <h2>邮件服务器</h2>
    <p v-if="loading" class="empty">加载中…</p>
    <template v-else>
      <div class="row2">
        <div><label for="smtp-host">SMTP 服务器</label><input id="smtp-host" v-model="form.smtpHost" type="text" placeholder="smtp.example.com" autocomplete="off" /></div>
        <div><label for="smtp-port">端口</label><input id="smtp-port" v-model="form.smtpPort" type="number" placeholder="465" /></div>
      </div>
      <div class="row2">
        <div><label for="smtp-user">账号</label><input id="smtp-user" v-model="form.smtpUser" type="text" placeholder="noreply@example.com" autocomplete="off" /></div>
        <div><label for="smtp-pass">密码 / 授权码</label><input id="smtp-pass" v-model="form.smtpPass" type="password" placeholder="留空则沿用已保存的值或环境变量" autocomplete="new-password" /></div>
      </div>
      <div class="row2">
        <div><label for="smtp-from">发件人（可空）</label><input id="smtp-from" v-model="form.smtpFrom" type="text" placeholder="默认与账号相同" autocomplete="off" /></div>
        <div>
          <label for="smtp-secure">加密方式</label>
          <select id="smtp-secure" v-model="form.smtpSecure">
            <option :value="true">SSL（465，推荐）</option>
            <option :value="false">STARTTLS（587）</option>
          </select>
        </div>
      </div>
    </template>
  </div>

  <div class="card">
    <h2>事件邮件模板</h2>
    <label for="mail-subject">主题</label>
    <input id="mail-subject" v-model="form.subject" type="text" />
    <div class="vars">
      <button v-for="v in VARS" :key="'s-' + v" type="button" class="var" @click="insertVar('subject', v)">{{ v }}</button>
    </div>

    <label for="mail-body">正文（自动套用 Watchpost 响应式邮件模板）</label>
    <textarea id="mail-body" v-model="form.body" rows="8"></textarea>
    <div class="vars">
      <button v-for="v in VARS" :key="'b-' + v" type="button" class="var" @click="insertVar('body', v)">{{ v }}</button>
    </div>
    <p class="field-hint">页面按纯文本编辑文案；发送时自动生成表格式 HTML 与纯文本两个版本，兼容手机、桌面 Outlook 与网页邮箱。</p>

    <div class="row-actions">
      <button class="primary" @click="save">保存</button>
      <span class="msg" :class="msgOk ? 'ok' : 'err'" role="status">{{ msg }}</span>
    </div>
  </div>

  <div class="card">
    <div class="preview-head">
      <div>
        <h2>模板效果预览</h2>
        <p class="field-hint">使用当前表单里的主题与正文实时渲染，不会保存或发送。</p>
      </div>
      <div class="preview-tools">
        <div class="segmented" role="group" aria-label="预览设备">
          <button type="button" :class="{ on: previewDevice === 'desktop' }" @click="previewDevice = 'desktop'">桌面端</button>
          <button type="button" :class="{ on: previewDevice === 'mobile' }" @click="previewDevice = 'mobile'">手机端</button>
        </div>
        <button type="button" :disabled="previewLoading" @click="refreshPreview">{{ previewLoading ? "渲染中…" : "刷新预览" }}</button>
      </div>
    </div>
    <div v-if="previewError" class="msg err">{{ previewError }}</div>
    <div v-else class="preview-stage" :class="{ mobile: previewDevice === 'mobile' }">
      <div class="preview-subject"><span>主题</span>{{ previewSubject || "—" }}</div>
      <iframe
        class="mail-frame"
        title="邮件模板预览"
        sandbox=""
        :srcdoc="previewHtml || '<!doctype html><html><body style=&quot;font-family:sans-serif;color:#777;padding:32px;text-align:center&quot;>正在渲染模板预览…</body></html>'"
      ></iframe>
    </div>
    <p class="field-hint">响应式断点 620px：窄屏下自动收紧留白、缩小标题与验证码字号，按钮变为整行可点区域。</p>
  </div>

  <div class="card">
    <h2>测试发送</h2>
    <div class="row2">
      <div><label for="test-email">收件邮箱</label><input id="test-email" v-model="testEmail" type="email" /></div>
      <div style="display: flex; align-items: flex-end; gap: 8px">
        <button type="button" @click="sendTest">发送测试邮件</button>
        <span class="msg" :class="testOk ? 'ok' : 'err'" role="status">{{ testMsg }}</span>
      </div>
    </div>
    <p class="field-hint">测试发送使用「已保存」的配置与模板，改完记得先保存。</p>
  </div>
</template>

<style scoped>
.vars {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
  margin-bottom: 8px;
}

.var {
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 2px 8px;
  cursor: pointer;
  color: var(--ink-2);
  background: #fafbfb;
}

.var:hover {
  border-color: #9aa4ae;
  color: var(--ink);
}

.preview-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.preview-head h2 {
  margin-bottom: 4px;
}

.preview-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.segmented {
  display: inline-flex;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 2px;
  background: #f6f7f8;
}

.segmented button {
  border: 0;
  background: transparent;
  padding: 4px 12px;
  border-radius: 6px;
  font-size: 12px;
  color: var(--ink-2);
}

.segmented button.on {
  background: #fff;
  color: var(--ink);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.preview-stage {
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #e9ece9;
  padding: 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.preview-subject {
  align-self: stretch;
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 12px;
  color: var(--ink);
  word-break: break-word;
}

.preview-subject span {
  color: var(--ink-3);
  margin-right: 8px;
}

.mail-frame {
  width: 100%;
  max-width: 680px;
  height: 760px;
  border: 0;
  border-radius: 8px;
  background: #f3f4f1;
  transition: width 0.2s ease;
}

.preview-stage.mobile .mail-frame {
  width: 375px;
  max-width: 100%;
  height: 780px;
  border-radius: 20px;
  border: 6px solid #1f2328;
  background: #f3f4f1;
}
</style>
