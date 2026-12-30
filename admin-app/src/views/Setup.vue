<script setup>
import { ref, computed } from "vue";
import { post } from "../api";
import PasswordRules from "../components/PasswordRules.vue";
import TotpEnroll from "../components/TotpEnroll.vue";

const emit = defineEmits(["done"]);

const step = ref(1);
const token = ref("");
const username = ref("");
const enrollment = ref(null);
const password = ref("");
const confirm = ref("");
const totp = ref("");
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

async function beginEnroll() {
  if (busy.value || step.value !== 1) return;
  const code = token.value.trim();
  if (!/^\d{5}$/.test(code)) {
    note("请输入令牌工具生成的 5 位数字绑定邀请码", false);
    return;
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$/.test(username.value.trim())) {
    note("用户名需为 3–32 位，仅限字母、数字、下划线、点或连字符，且以字母或数字开头", false);
    return;
  }
  busy.value = true;
  note("", false);
  try {
    const res = await post("/api/auth/bootstrap/begin", { token: code, username: username.value.trim() });
    enrollment.value = res;
    step.value = 2;
    note("绑定二维码已生成。请在绑定 App 后输入 App 当前显示的 6 位动态码（不要使用旧动态码）。", true);
  } catch (e) {
    note(e.message || "验证绑定邀请码失败", false);
  } finally {
    busy.value = false;
  }
}

function backToStep1() {
  step.value = 1;
  enrollment.value = null;
  totp.value = "";
  note("请重新输入绑定邀请码以生成新的二维码；旧二维码已作废。", false);
}

async function completeBind() {
  if (busy.value) return;
  if (!enrollment.value) {
    note("绑定二维码已失效，请返回上一步重新开始", false);
    return;
  }
  const code = totp.value.trim();
  if (!/^\d{6}$/.test(code)) {
    note("请输入令牌 App 当前显示的 6 位数字动态码", false);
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
  note("", false);
  try {
    await post("/api/auth/bootstrap/complete", {
      enrollmentId: enrollment.value.enrollmentId,
      password: password.value,
      totp: code
    });
    note("管理员初始化与令牌 App 绑定完成，正在进入后台…", true);
    password.value = "";
    confirm.value = "";
    totp.value = "";
    enrollment.value = null;
    emit("done");
  } catch (e) {
    note(e.message || "完成绑定失败", false);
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
        <h1>初始化管理员</h1>
        <p class="sub">首次使用：用服务器绑定邀请码，把令牌 App 绑定到管理员账号，再设置用户名与密码。</p>

        <div class="auth-hint">
          <div class="auth-hint-title">第 1 步 · 在服务器获取一次性绑定邀请码</div>
          <code>python server/token_tool.py bootstrap</code>
          <p>Docker：<code>docker compose exec status-api python token_tool.py bootstrap</code></p>
          <p>这只是一个 5 位邀请码，用来证明你有服务器权限并开始绑定令牌 App；它不是日常登录令牌。</p>
        </div>

        <form autocomplete="off" @submit.prevent="beginEnroll">
          <label for="setup-token">绑定邀请码（5 位数字）</label>
          <input id="setup-token" v-model="token" class="code-input token-look" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="5" autocomplete="one-time-code" placeholder="00000" />

          <label for="setup-username">管理员用户名</label>
          <input id="setup-username" v-model="username" type="text" maxlength="32" autocomplete="username" autocapitalize="none" spellcheck="false" placeholder="例如 admin" />

          <button class="primary auth-submit" type="submit" :disabled="busy">
            {{ busy ? "正在验证邀请码…" : "下一步：绑定令牌 App" }}
          </button>
        </form>
        <div class="login-note" :class="msgOk ? 'ok' : 'err'" role="status">{{ msg }}</div>
      </template>

      <template v-else>
        <h1>绑定令牌 App</h1>
        <p class="sub">管理员账号：<strong>{{ enrollment && enrollment.username }}</strong>。请用手机令牌 App 扫描二维码，设置密码后提交 App 当前显示的 6 位动态码。</p>

        <TotpEnroll v-if="enrollment" :enrollment="enrollment" />

        <div class="auth-hint compact totp-apps">
          <p><strong>推荐 App：</strong>Google Authenticator、Microsoft Authenticator、1Password 等任意支持 TOTP 标准的令牌 App。</p>
          <p>二维码与手动密钥只在本次绑定有效，请勿截图分享。令牌 App 每 30 秒生成一个新动态码，每个动态码只能使用一次。</p>
        </div>

        <form autocomplete="off" @submit.prevent="completeBind">
          <label for="setup-password">管理员密码</label>
          <div class="field-row">
            <input id="setup-password" v-model="password" :type="showPassword ? 'text' : 'password'" autocomplete="new-password" placeholder="设置一个强密码" />
            <button type="button" class="ghost" @click="showPassword = !showPassword">{{ showPassword ? "隐藏" : "显示" }}</button>
          </div>
          <PasswordRules :password="password" />

          <label for="setup-confirm">确认密码</label>
          <input id="setup-confirm" v-model="confirm" :type="showPassword ? 'text' : 'password'" autocomplete="new-password" placeholder="再次输入密码" />

          <label for="setup-totp">令牌 App 动态码（当前 6 位数字）</label>
          <input id="setup-totp" v-model="totp" class="code-input totp-code-input" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="6" autocomplete="one-time-code" placeholder="000000" />

          <button class="primary auth-submit" type="submit" :disabled="busy">{{ busy ? "正在校验并绑定…" : "完成绑定并进入后台" }}</button>
        </form>
        <div class="login-note" :class="msgOk ? 'ok' : 'err'" role="status">{{ msg }}</div>
        <div class="auth-links center spaced-top">
          <button type="button" class="link-btn" @click="backToStep1">← 重新输入邀请码</button>
        </div>
      </template>

      <p class="auth-foot">管理员不强制验证邮箱；若邮箱服务已开启，系统会每小时提醒一次绑定验证。</p>
    </div>
  </div>
</template>
