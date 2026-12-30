<script setup>
import { ref, computed, onBeforeUnmount } from "vue";
import { post } from "../api";
import PasswordRules from "../components/PasswordRules.vue";

const props = defineProps({
  emailEnabled: { type: Boolean, default: false }
});
const emit = defineEmits(["back", "reset-done"]);

const username = ref("");
const code = ref("");
const password = ref("");
const confirm = ref("");
const showPassword = ref(false);
const sent = ref(false);
const busy = ref(false);
const msg = ref("");
const ok = ref(false);
const cooldown = ref(0);
let timer = null;

const passwordOk = computed(() => {
  const p = password.value;
  return p.length >= 30 && p.length <= 128 && /[A-Z]/.test(p) && /[a-z]/.test(p) && /[0-9]/.test(p);
});

function setNote(text, good) {
  msg.value = text || "";
  ok.value = !!good;
}

function startCooldown(seconds) {
  cooldown.value = seconds;
  if (timer) clearInterval(timer);
  timer = setInterval(() => {
    cooldown.value -= 1;
    if (cooldown.value <= 0) {
      clearInterval(timer);
      timer = null;
      cooldown.value = 0;
    }
  }, 1000);
}

async function requestCode() {
  if (busy.value || cooldown.value > 0) return;
  const name = username.value.trim();
  if (!name) {
    setNote("请输入要重置密码的用户名", false);
    return;
  }
  busy.value = true;
  try {
    const res = await post("/api/auth/password/reset/request", { username: name });
    sent.value = true;
    setNote(res.message || "如果该账号存在且已验证邮箱，重置验证码会发送到绑定邮箱", true);
    startCooldown(60);
  } catch (e) {
    const wait = /(\d+)\s*秒后再试/.exec(e.message || "");
    if (wait) startCooldown(parseInt(wait[1], 10));
    setNote(e.message || "发送失败", false);
  } finally {
    busy.value = false;
  }
}

async function submitReset() {
  if (busy.value) return;
  const name = username.value.trim();
  if (!/^\d{6}$/.test(code.value.trim())) {
    setNote("请输入邮件里的 6 位数字验证码", false);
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
  try {
    const res = await post("/api/auth/password/reset/confirm", {
      username: name,
      code: code.value.trim(),
      password: password.value
    });
    password.value = "";
    confirm.value = "";
    code.value = "";
    emit("reset-done", res.message || "密码已重置，请使用令牌 + 密码登录");
  } catch (e) {
    setNote(e.message || "重置失败", false);
  } finally {
    busy.value = false;
  }
}

onBeforeUnmount(() => timer && clearInterval(timer));
</script>

<template>
  <div class="login-wrap auth-bg">
    <div class="auth-card wide">
      <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>
      <h1>重置密码</h1>

      <template v-if="!emailEnabled">
        <p class="sub">通过邮箱验证重置密码</p>
        <div class="auth-hint compact">
          <p><strong>邮箱服务未开启，不进行邮箱验证。</strong></p>
          <p>如需重置密码，请联系管理员在服务器上运行令牌工具生成重置凭据令牌：</p>
          <code>python server/token_tool.py reset &lt;用户名&gt;</code>
          <p>拿到令牌后回到登录页的「首次绑定 / 邀请令牌」，输入令牌并设置新密码。</p>
        </div>
        <div class="auth-links center">
          <button type="button" class="link-btn" @click="emit('back')">← 返回登录</button>
        </div>
      </template>

      <template v-else>
        <p class="sub">重置密码需要验证绑定的邮箱；未绑定或未验证邮箱的账号无法通过此方式重置。</p>
        <div class="auth-hint compact">
          <p>验证码会发送到账号已绑定并验证的邮箱。普通成员必须先完成邮箱绑定；管理员如遇紧急情况可联系服务器管理员用令牌工具重置。</p>
        </div>

        <form autocomplete="off" @submit.prevent>
          <label for="forgot-username">用户名</label>
          <div class="field-row">
            <input
              id="forgot-username"
              v-model="username"
              type="text"
              autocomplete="username"
              autocapitalize="none"
              spellcheck="false"
              maxlength="32"
              placeholder="要重置密码的账号用户名"
              @input="sent = false; msg = ''"
            />
            <button type="button" :disabled="busy || cooldown > 0 || !username.trim()" @click="requestCode">
              {{ cooldown > 0 ? cooldown + "s 后重发" : sent ? "重新发送" : "发送邮箱验证码" }}
            </button>
          </div>

          <template v-if="sent">
            <label for="forgot-code">邮箱验证码</label>
            <input
              id="forgot-code"
              v-model="code"
              class="code-input"
              type="text"
              inputmode="numeric"
              pattern="[0-9]*"
              maxlength="6"
              autocomplete="one-time-code"
              placeholder="6 位数字"
            />

            <label for="forgot-password">新密码</label>
            <div class="field-row">
              <input
                id="forgot-password"
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                autocomplete="new-password"
                placeholder="设置一个新的强密码"
              />
              <button type="button" class="ghost" @click="showPassword = !showPassword">
                {{ showPassword ? "隐藏" : "显示" }}
              </button>
            </div>
            <PasswordRules :password="password" />

            <label for="forgot-confirm">确认新密码</label>
            <input
              id="forgot-confirm"
              v-model="confirm"
              :type="showPassword ? 'text' : 'password'"
              autocomplete="new-password"
              placeholder="再次输入新密码"
            />

            <button type="button" class="primary auth-submit" :disabled="busy" @click="submitReset">
              {{ busy ? "正在重置…" : "验证邮箱并重置密码" }}
            </button>
          </template>
        </form>
        <div class="login-note" :class="ok ? 'ok' : 'err'" role="status">{{ msg }}</div>
        <p class="login-note muted-block">重置成功后会退出该账号的所有已登录会话，之后请使用「新的登录令牌 + 新密码」重新登录。</p>

        <div class="auth-links center">
          <button type="button" class="link-btn" @click="emit('back')">← 返回登录</button>
        </div>
      </template>
    </div>
  </div>
</template>
