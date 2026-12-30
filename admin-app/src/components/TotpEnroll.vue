<script setup>
import { ref, watchEffect } from "vue";
import QRCode from "qrcode";

const props = defineProps({
  enrollment: { type: Object, required: true }
});

const qrDataUrl = ref("");
const qrError = ref("");
const copied = ref(false);

watchEffect(async () => {
  qrDataUrl.value = "";
  qrError.value = "";
  if (!props.enrollment || !props.enrollment.otpauthUri) return;
  try {
    qrDataUrl.value = await QRCode.toDataURL(props.enrollment.otpauthUri, {
      errorCorrectionLevel: "M",
      margin: 1,
      width: 240,
      color: { dark: "#1f2328", light: "#ffffff" }
    });
  } catch (e) {
    qrError.value = "二维码生成失败，请使用右侧的手动密钥";
  }
});

async function copySecret() {
  try {
    await navigator.clipboard.writeText(props.enrollment.secret);
    copied.value = true;
    setTimeout(() => { copied.value = false; }, 1800);
  } catch {
    copied.value = false;
  }
}
</script>

<template>
  <div class="totp-enroll">
    <div class="totp-qr-box">
      <img v-if="qrDataUrl" :src="qrDataUrl" width="224" height="224" alt="令牌 App 绑定二维码" />
      <div v-else class="totp-qr-placeholder">{{ qrError || "正在生成二维码…" }}</div>
    </div>
    <div class="totp-info">
      <div class="totp-kv"><span>发行方</span><b>{{ enrollment.issuer || "Watchpost" }}</b></div>
      <div class="totp-kv"><span>账号</span><b>{{ enrollment.account || enrollment.username }}</b></div>
      <div class="totp-kv"><span>类型</span><b>TOTP · SHA1 · {{ enrollment.digits || 6 }} 位 · {{ enrollment.period || 30 }} 秒</b></div>
      <div class="totp-manual-label">无法扫码？在令牌 App 选择「输入设置密钥」手动添加：</div>
      <div class="totp-secret" aria-label="手动绑定密钥">{{ enrollment.formattedSecret }}</div>
      <button type="button" class="link-btn totp-copy" @click="copySecret">
        {{ copied ? "已复制手动密钥" : "复制手动密钥" }}
      </button>
    </div>
  </div>
</template>
