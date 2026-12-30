<script setup>
import { computed } from "vue";

const props = defineProps({
  password: { type: String, default: "" }
});

const rules = computed(() => {
  const p = props.password || "";
  return [
    { key: "len", ok: p.length >= 30 && p.length <= 128, text: "长度 30–128 个字符" },
    { key: "upper", ok: /[A-Z]/.test(p), text: "包含英文大写字母 A–Z" },
    { key: "lower", ok: /[a-z]/.test(p), text: "包含英文小写字母 a–z" },
    { key: "digit", ok: /[0-9]/.test(p), text: "包含数字 0–9" }
  ];
});
</script>

<template>
  <div class="pw-rules" aria-label="密码规则">
    <div class="pw-rules-head">
      <span>密码规则</span>
      <span class="pw-count" :class="{ ok: rules[0].ok, bad: password && password.length > 128 }">
        {{ password ? password.length : 0 }} / 128
      </span>
    </div>
    <ul>
      <li v-for="r in rules" :key="r.key" :class="{ ok: r.ok }">
        <i aria-hidden="true"></i>{{ r.text }}
      </li>
    </ul>
  </div>
</template>
