<script setup>
import { ref, computed } from "vue";
import { post } from "../api";
import { loadSession } from "../store";
import PasswordRules from "../components/PasswordRules.vue";

const emit = defineEmits(["back", "done", "reset-done"]);

const token = ref("");
const password = ref("");
const confirm = ref("");
const showPassword = ref(false);
const busy = ref(false);
const note = ref("");
const ok = ref(false);

const passwordOk = computed(() => {
  const p = password.value;
  return p.length >= 30 && p.length <= 128 && /[A-Z]/.test(p) && /[a-z]/.test(p) && /[0-9]/.test(p);
});

function setNote(text, good) {
  note.value = text || "";
  ok.value = !!good;
}

async function submit() {
  if (busy.value) return;
  const code = token.value.trim();
  if (!/^\d{5}$/.test(code)) {
    setNote("请输入 5 位数字绑定令牌", false);
    return;
  }
  if (!passwordOk.value) {
    setNote("密码需为 30–128 个字符，并同时包含英文大写、英文小写和数字", false);
    return;
  }
  if (password.value !== confirm.value) {
    setNote("两次输入的密码不一致", false);
    return;
  }
  busy.value = true;
  setNote("", false);
  try {
    const res = await post("/api/auth/bind", { token: code, password: password.value });
    password.value = "";
    confirm.value = "";
    token.value = "";
    if (res.kind === "invite") {
      await loadSession();
      emit("done");
    } else {
      emit("reset-done", res.message || "密码已重置，请使用令牌 + 密码登录");
    }
  } catch (e) {
    setNote(e.message || "绑定失败", false);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="login-wrap auth-bg">
    <div class="auth-card wide">
      <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>
      <h1>首次绑定 / 重置凭据</h1>
      <p class="sub">输入管理员签发的 5 位一次性令牌，绑定账号并设置密码。</p>

      <div class="auth-hint compact">
        <p>新成员首次使用、或邮箱未开启时由管理员签发重置令牌，都在这里完成。完成绑定后，每次登录仍需「新的登录令牌 + 密码」。</p>
      </div>

      <form autocomplete="off" @submit.prevent="submit">
        <label for="bind-token">绑定令牌（5 位数字）</label>
        <input
          id="bind-token"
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

        <label for="bind-password">{{ token ? "设置密码" : "设置新密码" }}</label>
        <div class="field-row">
          <input
            id="bind-password"
            v-model="password"
            :type="showPassword ? 'text' : 'password'"
            autocomplete="new-password"
            placeholder="设置一个强密码"
          />
          <button type="button" class="ghost" @click="showPassword = !showPassword">
            {{ showPassword ? "隐藏" : "显示" }}
          </button>
        </div>
        <PasswordRules :password="password" />

        <label for="bind-confirm">确认密码</label>
        <input
          id="bind-confirm"
          v-model="confirm"
          :type="showPassword ? 'text' : 'password'"
          autocomplete="new-password"
          placeholder="再次输入密码"
        />

        <button class="primary auth-submit" type="submit" :disabled="busy">
          {{ busy ? "正在验证令牌…" : "绑定并设置密码" }}
        </button>
      </form>
      <div class="login-note" :class="ok ? 'ok' : 'err'" role="status">{{ note }}</div>

      <div class="auth-links center">
        <button type="button" class="link-btn" @click="emit('back')">← 返回登录</button>
      </div>
    </div>
  </div>
</template>
