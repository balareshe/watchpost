<script setup>
import { ref, onBeforeUnmount } from "vue";
import { post } from "../api";

const props = defineProps({
  initialEmail: { type: String, default: "" }
});
const emit = defineEmits(["verified"]);

const email = ref(props.initialEmail || "");
const code = ref("");
const msg = ref("");
const ok = ref(false);
const sending = ref(false);
const verifying = ref(false);
const cooldown = ref(0);
let timer = null;

function note(text, good) {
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

async function sendCode() {
  if (sending.value || cooldown.value > 0) return;
  const addr = email.value.trim();
  if (!addr || !addr.includes("@")) {
    note("请填写正确的邮箱地址", false);
    return;
  }
  sending.value = true;
  try {
    const res = await post("/api/auth/email/request", { email: addr });
    note(res.message || "验证码已发送，请查收邮箱", true);
    startCooldown(60);
  } catch (e) {
    const wait = /(\d+)\s*秒后再试/.exec(e.message || "");
    if (wait) startCooldown(parseInt(wait[1], 10));
    note(e.message || "发送失败", false);
  } finally {
    sending.value = false;
  }
}

async function verify() {
  if (verifying.value) return;
  const addr = email.value.trim();
  const value = code.value.trim();
  if (!addr || !addr.includes("@")) {
    note("请填写正确的邮箱地址", false);
    return;
  }
  if (!/^\d{6}$/.test(value)) {
    note("请输入邮件里的 6 位数字验证码", false);
    return;
  }
  verifying.value = true;
  try {
    const res = await post("/api/auth/email/verify", { email: addr, code: value });
    note("邮箱验证成功", true);
    code.value = "";
    emit("verified", res.user || null);
  } catch (e) {
    note(e.message || "验证失败", false);
  } finally {
    verifying.value = false;
  }
}

onBeforeUnmount(() => timer && clearInterval(timer));
</script>

<template>
  <div class="email-form">
    <label for="bind-email">邮箱地址</label>
    <div class="field-row">
      <input
        id="bind-email"
        v-model="email"
        type="email"
        autocomplete="email"
        inputmode="email"
        placeholder="you@example.com"
        :disabled="verifying"
        @keydown.enter.prevent="sendCode"
      />
      <button type="button" :disabled="sending || cooldown > 0 || verifying" @click="sendCode">
        {{ cooldown > 0 ? cooldown + "s 后重发" : sending ? "发送中…" : "发送验证码" }}
      </button>
    </div>

    <label for="bind-email-code">邮箱验证码</label>
    <div class="field-row">
      <input
        id="bind-email-code"
        v-model="code"
        class="code-input"
        type="text"
        inputmode="numeric"
        pattern="[0-9]*"
        maxlength="6"
        autocomplete="one-time-code"
        placeholder="6 位数字"
        :disabled="verifying"
        @keydown.enter.prevent="verify"
      />
      <button type="button" class="primary" :disabled="verifying || !code.trim()" @click="verify">
        {{ verifying ? "验证中…" : "验证并绑定" }}
      </button>
    </div>
    <p class="field-hint">验证码 10 分钟内有效，60 秒内只能发送一次；同一邮箱每小时最多 5 次。</p>
    <div v-if="msg" class="msg" :class="ok ? 'ok' : 'err'" role="status">{{ msg }}</div>
  </div>
</template>
