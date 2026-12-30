<script setup>
import { ref, computed } from "vue";
import { post } from "../api";
import { loadSession } from "../store";
import PasswordRules from "../components/PasswordRules.vue";
import TotpEnroll from "../components/TotpEnroll.vue";

const emit = defineEmits(["back", "done", "reset-done"]);

const step = ref(1);
const token = ref("");
const enrollment = ref(null);
const password = ref("");
const confirm = ref("");
const totp = ref("");
const showPassword = ref(false);
const busy = ref(false);
const note = ref("");
const ok = ref(false);

const title = computed(() => enrollment.value && enrollment.value.mode === "reset" ? "重置密码并重新绑定令牌 App" : "首次绑定令牌 App");
const passwordOk = computed(() => {
  const p = password.value;
  return p.length >= 30 && p.length <= 128 && /[A-Z]/.test(p) && /[a-z]/.test(p) && /[0-9]/.test(p);
});

function setNote(text, good) {
  note.value = text || "";
  ok.value = !!good;
}

async function begin() {
  if (busy.value) return;
  const code = token.value.trim();
  if (!/^\d{5}$/.test(code)) {
    setNote("请输入 5 位数字绑定邀请码", false);
    return;
  }
  busy.value = true;
  setNote("", false);
  try {
    const res = await post("/api/auth/bind/begin", { token: code });
    enrollment.value = res;
    step.value = 2;
    setNote("绑定二维码已生成。请先把账号添加到令牌 App，再输入 App 当前显示的 6 位动态码。", true);
  } catch (e) {
    setNote(e.message || "验证绑定邀请码失败", false);
  } finally {
    busy.value = false;
  }
}

function backToStep1() {
  step.value = 1;
  enrollment.value = null;
  totp.value = "";
  note.value = "";
}

async function complete() {
  if (busy.value) return;
  if (!enrollment.value) {
    setNote("绑定二维码已失效，请返回上一步重新开始", false);
    return;
  }
  const code = totp.value.trim();
  if (!/^\d{6}$/.test(code)) {
    setNote("请输入令牌 App 当前显示的 6 位数字动态码", false);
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
    const res = await post("/api/auth/bind/complete", {
      enrollmentId: enrollment.value.enrollmentId,
      password: password.value,
      totp: code
    });
    const mode = res.kind || (enrollment.value && enrollment.value.mode);
    password.value = "";
    confirm.value = "";
    token.value = "";
    totp.value = "";
    enrollment.value = null;
    if (mode === "invite") {
      await loadSession();
      emit("done");
    } else {
      emit("reset-done", res.message || "密码与令牌 App 绑定已重置，请使用新的 6 位动态码 + 新密码登录");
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
    <div class="auth-card wide totp-card">
      <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>

      <template v-if="step === 1">
        <h1>首次绑定 / 重置令牌 App</h1>
        <p class="sub">输入管理员签发的一次性绑定邀请码，开始把令牌 App 绑定到你的账号。</p>

        <div class="auth-hint compact">
          <p>新成员首次加入：管理员在「用户」页创建成员后给你 5 位绑定邀请码。</p>
          <p>已有账号重置：管理员运行 <code>token_tool.py reset &lt;用户名&gt;</code>（或邮箱未开启时在用户页生成）给你 5 位重置邀请码。它会同时重置密码并要求重新绑定令牌 App。</p>
          <p>邀请码只是一次性入场券；绑定后每次登录用令牌 App 每 30 秒生成的 6 位动态码，不再需要运行服务器工具。</p>
        </div>

        <form autocomplete="off" @submit.prevent="begin">
          <label for="bind-token">绑定邀请码（5 位数字）</label>
          <input id="bind-token" v-model="token" class="code-input token-look" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="5" autocomplete="one-time-code" placeholder="00000" @input="note = ''" />
          <button class="primary auth-submit" type="submit" :disabled="busy">{{ busy ? "正在验证邀请码…" : "下一步：绑定令牌 App" }}</button>
        </form>
        <div class="login-note" :class="ok ? 'ok' : 'err'" role="status">{{ note }}</div>
        <div class="auth-links center spaced-top">
          <button type="button" class="link-btn" @click="emit('back')">← 返回登录</button>
        </div>
      </template>

      <template v-else>
        <h1>{{ title }}</h1>
        <p class="sub">账号：<strong>{{ enrollment && enrollment.username }}</strong>。请用手机令牌 App 扫码或手动输入密钥，然后设置密码并提交 App 当前显示的 6 位动态码。</p>

        <TotpEnroll v-if="enrollment" :enrollment="enrollment" />

        <div class="auth-hint compact totp-apps">
          <p><strong>推荐 App：</strong>Google Authenticator、Microsoft Authenticator、1Password 等支持 TOTP 标准的令牌 App。</p>
          <p>请勿把二维码或手动密钥分享给他人。若遗失手机，请联系管理员重新签发重置邀请码。</p>
        </div>

        <form autocomplete="off" @submit.prevent="complete">
          <label for="bind-password">{{ enrollment && enrollment.mode === "reset" ? "设置新密码" : "设置密码" }}</label>
          <div class="field-row">
            <input id="bind-password" v-model="password" :type="showPassword ? 'text' : 'password'" autocomplete="new-password" placeholder="设置一个强密码" />
            <button type="button" class="ghost" @click="showPassword = !showPassword">{{ showPassword ? "隐藏" : "显示" }}</button>
          </div>
          <PasswordRules :password="password" />

          <label for="bind-confirm">确认密码</label>
          <input id="bind-confirm" v-model="confirm" :type="showPassword ? 'text' : 'password'" autocomplete="new-password" placeholder="再次输入密码" />

          <label for="bind-totp">令牌 App 动态码（当前 6 位数字）</label>
          <input id="bind-totp" v-model="totp" class="code-input totp-code-input" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="6" autocomplete="one-time-code" placeholder="000000" />

          <button class="primary auth-submit" type="submit" :disabled="busy">{{ busy ? "正在校验并绑定…" : "绑定令牌 App 并继续" }}</button>
        </form>
        <div class="login-note" :class="ok ? 'ok' : 'err'" role="status">{{ note }}</div>
        <div class="auth-links center spaced-top">
          <button type="button" class="link-btn" @click="backToStep1">← 重新输入邀请码</button>
          <span class="dot-sep">·</span>
          <button type="button" class="link-btn" @click="emit('back')">返回登录</button>
        </div>
      </template>
    </div>
  </div>
</template>
