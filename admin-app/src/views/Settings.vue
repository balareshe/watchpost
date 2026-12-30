<script setup>
import { session, logout, roleLabel, refreshSession } from "../store";
import { useRouter } from "vue-router";
import EmailVerifyForm from "../components/EmailVerifyForm.vue";

const router = useRouter();

async function doLogout() {
  await logout();
  router.push({ name: "dash" });
}

async function onVerified() {
  await refreshSession();
}
</script>

<template>
  <div class="page-head"><h1>设置</h1></div>

  <div class="card">
    <h2>当前账号</h2>
    <div class="item">
      <div class="item-h">
        {{ session.name || session.username }}
        <span class="muted">@{{ session.username }}</span>
      </div>
      <div class="item-s">
        角色：{{ roleLabel(session.role) }} · 登录有效期 7 天，到期后需用令牌 App 当前动态码重新登录
      </div>
      <div class="user-mail" :class="session.mfaEnabled ? 'ok' : 'warn'">
        {{ session.mfaEnabled ? "令牌 App 已绑定（TOTP · 每 30 秒生成 6 位动态码）" : "令牌 App 尚未绑定，请联系管理员使用重置邀请码重新绑定" }}
      </div>
      <div class="user-mail" :class="{ ok: session.emailVerified, warn: session.emailServiceEnabled && !session.emailVerified }">
        <template v-if="!session.emailServiceEnabled">邮箱服务未开启 · 不进行邮箱验证</template>
        <template v-else-if="session.emailVerified">邮箱已验证 · {{ session.email }}</template>
        <template v-else>{{ session.email ? "邮箱未验证 · " + session.email : "尚未绑定邮箱" }} · 管理员可稍后验证，系统每小时提醒一次</template>
      </div>
    </div>
    <div class="row-actions">
      <button class="danger" @click="doLogout">退出登录</button>
    </div>
  </div>

  <div v-if="session.emailServiceEnabled && !session.emailVerified" class="card">
    <h2>绑定并验证邮箱</h2>
    <p class="field-hint">验证成功后，该邮箱可用于接收事件通知和重置密码，每小时提醒也会自动停止。</p>
    <EmailVerifyForm :initial-email="session.email" @verified="onVerified" />
  </div>

  <div class="card">
    <h2>安全说明</h2>
    <ul class="policy-list">
      <li>每次登录都需要 <strong>用户名 + 密码 + 令牌 App 当前显示的 6 位动态码</strong>。兼容 Google Authenticator、Microsoft Authenticator、1Password 等 TOTP App。</li>
      <li>动态码每 30 秒更新，服务器允许约 ±30 秒时钟偏差；同一时间步的动态码只能使用一次，重放会失败。</li>
      <li>密码长度为 <strong>30–128 个字符</strong>，必须同时包含英文大写字母、英文小写字母和数字。</li>
      <li>新成员由管理员创建后处于「待绑定」：本人用 5 位一次性邀请码打开绑定页，用令牌 App 扫码绑定，设置密码并提交 App 当前动态码。管理员不能代设密码或查看令牌密钥。</li>
      <li>5 位随机码只是绑定邀请码，不是日常登录令牌；遗失手机或令牌 App 时由服务器管理员签发重置邀请码重新绑定。</li>
      <li>邮箱服务开启时，普通成员首次登录后必须绑定并验证邮箱才能使用后台；管理员可跳过验证，每小时提醒一次。</li>
      <li>邮箱服务未开启时不进行邮箱验证，也不会弹出管理员提醒；忘记密码可由管理员用令牌工具签发重置令牌。</li>
    </ul>
  </div>
</template>
