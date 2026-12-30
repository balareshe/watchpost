<script setup>
import { ref } from "vue";
import { post } from "../api";
import { loadSession } from "../store";

defineProps({
  emailEnabled: { type: Boolean, default: false },
  notice: { type: String, default: "" }
});
const emit = defineEmits(["switch"]);

const username = ref("");
const password = ref("");
const totp = ref("");
const showPassword = ref(false);
const busy = ref(false);
const note = ref("");
const ok = ref(false);

function setNote(text, good) {
  note.value = text || "";
  ok.value = !!good;
}

async function submit() {
  if (busy.value) return;
  const name = username.value.trim();
  const code = totp.value.trim();
  if (!name || !password.value) {
    setNote("请输入用户名和密码", false);
    return;
  }
  if (!/^\d{6}$/.test(code)) {
    setNote("请输入令牌 App 当前显示的 6 位数字动态码", false);
    return;
  }
  busy.value = true;
  setNote("", false);
  try {
    await post("/api/auth/login", { username: name, password: password.value, totp: code });
    password.value = "";
    totp.value = "";
    await loadSession();
  } catch (e) {
    setNote(e.message || "登录失败", false);
    totp.value = "";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="login-wrap auth-bg">
    <div class="auth-card">
      <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>
      <h1>站点后台登录</h1>
      <p class="sub">令牌 App 动态码 + 密码双因素验证</p>

      <div v-if="notice" class="auth-notice ok" role="status">{{ notice }}</div>

      <form @submit.prevent="submit">
        <label for="login-username">用户名</label>
        <input id="login-username" v-model="username" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="32" placeholder="后台账号用户名" @input="note = ''" />

        <label for="login-password">密码</label>
        <div class="field-row">
          <input id="login-password" v-model="password" :type="showPassword ? 'text' : 'password'" autocomplete="current-password" placeholder="后台账号密码" @input="note = ''" />
          <button type="button" class="ghost" @click="showPassword = !showPassword">{{ showPassword ? "隐藏" : "显示" }}</button>
        </div>

        <label for="login-totp">令牌 App 动态码（当前 6 位数字）</label>
        <input id="login-totp" v-model="totp" class="code-input totp-code-input" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="6" autocomplete="one-time-code" placeholder="000000" @input="note = ''" />
        <p class="field-hint">打开手机上已绑定的 Google Authenticator / Microsoft Authenticator / 1Password 等令牌 App，输入当前 6 位动态码。每 30 秒更新，同一动态码只能使用一次。</p>

        <button class="primary auth-submit" type="submit" :disabled="busy">{{ busy ? "正在验证…" : "登录后台" }}</button>
      </form>

      <div class="login-note" :class="ok ? 'ok' : 'err'" role="status">{{ note }}</div>

      <div class="auth-links">
        <button type="button" class="link-btn" @click="emit('switch', 'bind')">首次绑定 / 重置令牌 App</button>
        <span class="dot-sep">·</span>
        <button type="button" class="link-btn" @click="emit('switch', 'forgot')">忘记密码？</button>
      </div>
      <p class="auth-foot">
        {{ emailEnabled ? "邮箱服务已开启：新成员首次绑定后必须绑定并验证邮箱。" : "邮箱服务未开启：不进行邮箱验证，管理员也不会收到提醒。" }}
        尚未绑定或遗失令牌 App？需管理员提供一次性绑定邀请码重新绑定。
      </p>
    </div>
  </div>
</template>
