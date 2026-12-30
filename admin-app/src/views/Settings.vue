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
        角色：{{ roleLabel(session.role) }} · 登录有效期 7 天，到期后需用新的登录令牌重新验证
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
      <li>每次登录都需要 <strong>用户名 + 密码 + 5 位一次性登录令牌</strong>；令牌默认 5 分钟内有效，用后即失效。</li>
      <li>密码长度为 <strong>30–128 个字符</strong>，必须同时包含英文大写字母、英文小写字母和数字。</li>
      <li>新成员由管理员创建后处于「待绑定」，需本人使用绑定令牌设置密码；管理员不能代设或查看密码。</li>
      <li>邮箱服务开启时，普通成员首次登录后必须绑定并验证邮箱才能使用后台；管理员可跳过验证，每小时提醒一次。</li>
      <li>邮箱服务未开启时不进行邮箱验证，也不会弹出管理员提醒；忘记密码可由管理员用令牌工具签发重置令牌。</li>
    </ul>
  </div>
</template>
