<script setup>
import { session, loadSession, logout } from "../store";
import EmailVerifyForm from "../components/EmailVerifyForm.vue";

async function onVerified() {
  await loadSession(false);
}

async function doLogout() {
  await logout();
}
</script>

<template>
  <div class="login-wrap auth-bg">
    <div class="auth-card wide">
      <div class="auth-brand">Watchpost <span>/ 哨塔</span></div>
      <h1>绑定并验证邮箱</h1>
      <p class="sub">你好，{{ session.name || session.username }}。邮箱服务已开启，首次登录后必须完成邮箱绑定，否则无法使用后台。</p>

      <div class="auth-hint compact">
        <p>请填写你的常用邮箱并输入收到的 6 位验证码。验证成功后即可进入后台；该邮箱也用于以后找回密码。</p>
      </div>

      <EmailVerifyForm :initial-email="session.email" @verified="onVerified" />

      <div class="auth-links center spaced-top">
        <button type="button" class="link-btn" @click="doLogout">退出登录</button>
      </div>
    </div>
  </div>
</template>
