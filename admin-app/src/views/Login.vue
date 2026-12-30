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
const token = ref("");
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
  const code = token.value.trim();
  if (!name || !password.value) {
    setNote("请输入用户名和密码", false);
    return;
  }
  if (!/^\d{5}$/.test(code)) {
    setNote("请输入令牌工具签发的 5 位数字登录令牌", false);
    return;
  }
  busy.value = true;
  setNote("", false);
  try {
    await post("/api/auth/login", { username: name, password: password.value, token: code });
    password.value = "";
    token.value = "";
    await loadSession();
  } catch (e) {
    setNote(e.message || "登录失败", false);
    token.value = "";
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
      <p class="sub">令牌 + 密码双因素验证 · 每次登录都需要新的登录令牌</p>

      <div v-if="notice" class="auth-notice ok" role="status">{{ notice }}</div>

      <form @submit.prevent="submit">
        <label for="login-username">用户名</label>
        <input
          id="login-username"
          v-model="username"
          type="text"
          autocomplete="username"
          autocapitalize="none"
          spellcheck="false"
          maxlength="32"
          placeholder="后台账号用户名"
          @input="note = ''"
        />

        <label for="login-password">密码</label>
        <div class="field-row">
          <input
            id="login-password"
            v-model="password"
            :type="showPassword ? 'text' : 'password'"
            autocomplete="current-password"
            placeholder="后台账号密码"
            @input="note = ''"
          />
          <button type="button" class="ghost" @click="showPassword = !showPassword">
            {{ showPassword ? "隐藏" : "显示" }}
          </button>
        </div>

        <label for="login-token">登录令牌（5 位数字）</label>
        <input
          id="login-token"
          v-model="token"
          class="code-input token-look"
          type="text"
          inputmode="numeric"
          pattern="[0-9]*"
          maxlength="5"
          autocomplete="one-time-code"
          placeholder="00000"
          @input="note = ''"
        />
        <p class="field-hint">登录令牌由管理员或令牌工具临时签发：一次性、默认 5 分钟内有效。</p>

        <button class="primary auth-submit" type="submit" :disabled="busy">
          {{ busy ? "正在验证…" : "登录后台" }}
        </button>
      </form>

      <div class="login-note" :class="ok ? 'ok' : 'err'" role="status">{{ note }}</div>

      <div class="auth-links">
        <button type="button" class="link-btn" @click="emit('switch', 'bind')">首次绑定 / 邀请令牌</button>
        <span class="dot-sep">·</span>
        <button type="button" class="link-btn" @click="emit('switch', 'forgot')">忘记密码？</button>
      </div>
      <p class="auth-foot">
        {{ emailEnabled ? "邮箱服务已开启：新成员首次登录后必须绑定并验证邮箱。" : "邮箱服务未开启：不进行邮箱验证，管理员也不会收到提醒。" }}
      </p>
    </div>
  </div>
</template>
