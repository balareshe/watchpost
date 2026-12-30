<script setup>
import { ref, computed } from "vue";
import { post } from "../api";
import PasswordRules from "../components/PasswordRules.vue";

const emit = defineEmits(["done"]);

const token = ref("");
const username = ref("");
const password = ref("");
const confirm = ref("");
const showPassword = ref(false);
const msg = ref("");
const msgOk = ref(false);
const busy = ref(false);

const passwordOk = computed(() => {
  const p = password.value;
  return p.length >= 30 && p.length <= 128 && /[A-Z]/.test(p) && /[a-z]/.test(p) && /[0-9]/.test(p);
});

function note(text, good) {
  msg.value = text || "";
  msgOk.value = !!good;
}

async function submit() {
  if (busy.value) return;
  const code = token.value.trim();
  if (!/^\d{5}$/.test(code)) {
    note("请输入令牌工具生成的 5 位数字绑定令牌", false);
    return;
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$/.test(username.value.trim())) {
    note("用户名需为 3–32 位，仅限字母、数字、下划线、点或连字符，且以字母或数字开头", false);
    return;
  }
  if (!passwordOk.value) {
    note("密码需为 30–128 个字符，并同时包含英文大写、英文小写和数字", false);
    return;
  }
  if (password.value !== confirm.value) {
    note("两次输入的密码不一致", false);
    return;
  }
  busy.value = true;
  try {
    await post("/api/auth/bootstrap", {
      token: code,
      username: username.value.trim(),
      password: password.value
    });
    note("管理员初始化完成，正在进入后台…", true);
    password.value = "";
    confirm.value = "";
    emit("done");
  } catch (e) {
    note(e.message || "初始化失败", false);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="login-wrap auth-bg">
    <div class="auth-card wide">
      <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>
      <h1>初始化管理员</h1>
      <p class="sub">首次使用：用令牌工具生成 5 位绑定令牌，再设置管理员用户名与密码。</p>

      <div class="auth-hint">
        <div class="auth-hint-title">在服务器上运行令牌工具</div>
        <code>python server/token_tool.py bootstrap</code>
        <p>Docker 部署：<code>docker compose exec status-api python token_tool.py bootstrap</code></p>
        <p>令牌一次性使用，默认 30 分钟内有效。管理员无需验证邮箱即可直接进入后台。</p>
      </div>

      <form autocomplete="off" @submit.prevent="submit">
        <label for="setup-token">绑定令牌（5 位数字）</label>
        <input
          id="setup-token"
          v-model="token"
          class="code-input token-look"
          type="text"
          inputmode="numeric"
          pattern="[0-9]*"
          maxlength="5"
          autocomplete="one-time-code"
          placeholder="00000"
        />

        <label for="setup-username">管理员用户名</label>
        <input
          id="setup-username"
          v-model="username"
          type="text"
          maxlength="32"
          autocomplete="username"
          autocapitalize="none"
          spellcheck="false"
          placeholder="例如 admin"
        />

        <label for="setup-password">管理员密码</label>
        <div class="field-row">
          <input
            id="setup-password"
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

        <label for="setup-confirm">确认密码</label>
        <input
          id="setup-confirm"
          v-model="confirm"
          :type="showPassword ? 'text' : 'password'"
          autocomplete="new-password"
          placeholder="再次输入密码"
        />

        <button class="primary auth-submit" type="submit" :disabled="busy">
          {{ busy ? "正在绑定…" : "绑定并进入后台" }}
        </button>
      </form>
      <div class="login-note" :class="msgOk ? 'ok' : 'err'" role="status">{{ msg }}</div>
      <p class="auth-foot">管理员不强制验证邮箱；若邮箱服务已开启，系统会每小时提醒一次绑定验证。</p>
    </div>
  </div>
</template>
