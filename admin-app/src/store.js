// Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
// Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
// 本项目禁止商业使用；分发须保留本声明与授权协议，并署名 Watchpost。
import { reactive } from "vue";
import { get, post } from "./api";

export const session = reactive({
  id: "",
  username: "",
  name: "",
  email: "",
  emailVerified: false,
  mfaEnabled: false,
  emailServiceEnabled: false,
  emailVerificationRequired: false,
  emailReminderDue: false,
  allNodes: false,
  managedNodeIds: [],
  role: "",
  ready: false,
  authed: false
});

export const ROLE_LABEL = {
  admin: "管理员",
  maintainer: "维护人员",
  viewer: "只读"
};

function applyMe(me) {
  session.id = me.id || "";
  session.username = me.username || "";
  session.name = me.name || "";
  session.email = me.email || "";
  session.emailVerified = !!me.emailVerified;
  session.mfaEnabled = !!me.mfaEnabled;
  session.emailServiceEnabled = !!me.emailServiceEnabled;
  session.emailVerificationRequired = !!me.emailVerificationRequired;
  session.emailReminderDue = !!me.emailReminderDue;
  session.allNodes = !!me.allNodes;
  session.managedNodeIds = Array.isArray(me.managedNodeIds) ? me.managedNodeIds.map(String) : [];
  session.role = me.role || "viewer";
  session.authed = true;
}

export function resetSession() {
  session.id = "";
  session.username = "";
  session.name = "";
  session.email = "";
  session.emailVerified = false;
  session.mfaEnabled = false;
  session.emailServiceEnabled = false;
  session.emailVerificationRequired = false;
  session.emailReminderDue = false;
  session.allNodes = false;
  session.managedNodeIds = [];
  session.role = "";
  session.authed = false;
}

/** 初次进入 / 登录后拉取身份；静默刷新用于每小时提醒与邮箱验证状态更新。 */
export async function loadSession(initial = true) {
  try {
    const me = await get("/api/auth/me");
    applyMe(me);
    return me;
  } catch (e) {
    if (e.status === 401) resetSession();
    return null;
  } finally {
    if (initial) session.ready = true;
  }
}

export const refreshSession = () => loadSession(false);

export async function logout() {
  try {
    await post("/api/auth/logout", {});
  } finally {
    resetSession();
  }
}

/** 管理员：全部权限（含用户管理） */
export const isAdmin = () => session.role === "admin";

/** 可写：管理员 + 维护人员（事件 / 公告 / 维护 / 节点） */
export const canWrite = () => session.role === "admin" || session.role === "maintainer";

/** 只读：只能看概览 */
export const isViewer = () => session.role === "viewer";

/** 节点范围：管理员或旧版未限制账号可管理全部节点；其余仅能管理显式分配的节点。 */
export const hasAllNodes = () => session.role === "admin" || !!session.allNodes;
export const canManageNode = (id) => hasAllNodes() || session.managedNodeIds.includes(String(id));

export const roleLabel = (role) => ROLE_LABEL[role] || role;
