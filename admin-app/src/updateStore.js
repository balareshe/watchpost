// 系统更新状态（仅管理员后台使用）；App 侧栏提示与「系统更新」页共享。
import { reactive } from "vue";
import { get } from "./api";

export const updateState = reactive({
  loaded: false,
  loading: false,
  data: null,
  error: ""
});

export async function checkUpdate(refresh = false, silent = false) {
  if (!silent) updateState.loading = true;
  try {
    const res = await get("/api/system/update" + (refresh ? "?refresh=1" : ""));
    updateState.data = res;
    updateState.error = "";
    updateState.loaded = true;
    return res;
  } catch (e) {
    updateState.error = e.message || "检查更新失败";
    return null;
  } finally {
    updateState.loading = false;
  }
}

export function resetUpdateState() {
  updateState.loaded = false;
  updateState.loading = false;
  updateState.data = null;
  updateState.error = "";
}
