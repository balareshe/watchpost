#!/bin/sh
# 上线验收：在新机器上执行 sh verify.sh status.example.com
DOMAIN="${1:-status.example.com}"
FAIL=0

check() {
  label="$1"; want="$2"; got="$3"
  if [ "$got" = "$want" ]; then
    printf '  [OK]   %-34s %s\n' "$label" "$got"
  else
    printf '  [FAIL] %-34s 期望 %s，实际 %s\n' "$label" "$want" "$got"
    FAIL=$((FAIL+1))
  fi
}

code() { curl -sk -o /dev/null -w '%{http_code}' --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN$1"; }

echo "== 1. 页面可访问 =="
check "首页" 200 "$(code /)"
check "后台" 200 "$(code /admin/)"
check "事件详情页" 200 "$(code /incident.html)"
check "RSS" 200 "$(code /feed.xml)"

echo "== 2. 敏感路径必须 404 =="
for p in /.env /data/status-data.json /config/gatus/config.yaml /.git/config; do
  check "$p" 404 "$(code "$p")"
done

echo "== 3. 鉴权 =="
check "匿名读用户" 401 "$(code /api/users)"
check "匿名读完整设置" 401 "$(code /api/settings/full)"
anon_post=$(curl -sk -o /dev/null -w '%{http_code}' -X POST --resolve "$DOMAIN:443:127.0.0.1" \
  "https://$DOMAIN/api/incidents" -H 'Content-Type: application/json' -d '{}')
check "匿名建事件" 401 "$anon_post"
anon_token=$(curl -sk -o /dev/null -w '%{http_code}' -X POST --resolve "$DOMAIN:443:127.0.0.1" \
  "https://$DOMAIN/api/auth/tokens" -H 'Content-Type: application/json' -d '{"purpose":"login","username":"admin"}')
check "匿名签发令牌" 401 "$anon_token"
check "匿名读系统更新" 401 "$(code /api/system/update)"
apply_anon=$(curl -sk -o /dev/null -w '%{http_code}' -X POST --resolve "$DOMAIN:443:127.0.0.1" \
  "https://$DOMAIN/api/system/update/apply" -H 'Content-Type: application/json' -d '{"confirm":true}')
check "匿名触发自动更新" 401 "$apply_anon"
legacy_login=$(curl -sk -o /dev/null -w '%{http_code}' -X POST --resolve "$DOMAIN:443:127.0.0.1" \
  "https://$DOMAIN/api/auth/request-code" -H 'Content-Type: application/json' -d '{"email":"x@example.com"}')
check "旧邮箱验证码登录已下线" 410 "$legacy_login"
auth_status=$(curl -sk --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/api/auth/status")
case "$auth_status" in
  *'"tokenDigits": 5'*'"passwordMin": 30'*'"passwordMax": 128'*)
    printf '  [OK]   %-34s 5 位令牌 / 30–128 位密码\n' "v0.2 认证策略" ;;
  *)
    printf '  [FAIL] %-34s 未返回 v0.2 认证策略：%s\n' "v0.2 认证策略" "$auth_status"; FAIL=$((FAIL+1)) ;;
esac
case "$auth_status" in
  *'"type": "totp"'*'"digits": 6'*'"period": 30'*)
    printf '  [OK]   %-34s TOTP 6 位 / 30 秒\n' "v0.4 令牌 App 标准" ;;
  *)
    printf '  [FAIL] %-34s 认证状态未声明标准 TOTP：%s\n' "v0.4 令牌 App 标准" "$auth_status"; FAIL=$((FAIL+1)) ;;
esac

echo "== 4. 安全头 =="
for h in strict-transport-security x-content-type-options x-frame-options content-security-policy referrer-policy; do
  if curl -skI --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/" | grep -qi "^$h"; then
    printf '  [OK]   %-34s 存在\n' "$h"
  else
    printf '  [FAIL] %-34s 缺失\n' "$h"; FAIL=$((FAIL+1))
  fi
done

echo "== 5. 容器（应为 5 个：caddy/api/watcher/collector/gatus）=="
cd /opt/watchpost || exit 1
running=$(docker compose ps --status running --format '{{.Name}}' | wc -l)
check "运行中的容器数" 5 "$running"
for name in status-caddy status-api status-watcher status-collector status-gatus; do
  if docker compose ps --format '{{.Name}}' | grep -qx "$name"; then
    printf '  [OK]   %s 存在\n' "$name"
  else
    printf '  [FAIL] %s 缺失\n' "$name"; FAIL=$((FAIL+1))
  fi
done
if [ -f /etc/cron.d/status-collector ]; then
  printf '  [WARN] 宿主机仍有 status-collector cron（与容器重复，建议删除）\n'
fi

echo "== 6. 密钥与权限 =="
perm=$(stat -c '%a' /opt/watchpost/.env 2>/dev/null)
check ".env 权限" 600 "$perm"
if grep -q '^ADMIN_TOKEN=change-me' /opt/watchpost/.env 2>/dev/null; then
  printf '  [FAIL] %-34s 仍是模板默认值\n' "ADMIN_TOKEN 已修改"; FAIL=$((FAIL+1))
else
  printf '  [OK]   %-34s 非模板默认值\n' "ADMIN_TOKEN 已修改"
fi

echo
if [ "$FAIL" -eq 0 ]; then
  echo "全部通过 ✅"
else
  echo "有 $FAIL 项未通过 ❌"
fi
exit "$FAIL"
