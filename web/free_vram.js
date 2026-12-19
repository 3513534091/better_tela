// better_tela — adds the "释放显存" button to the TelaFreeVRAM node.
// The button calls the ComfyUI route registered in tela_free_vram.py
// (POST /better_tela/free_vram), which frees tela's VRAM only if tela is idle.

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_TYPE = "BetterTelaFreeVRAM";
const BUTTON_LABEL = "释放显存";
const DEFAULT_SERVER = "http://127.0.0.1:8765";
const ROUTE = "/better_tela/free_vram";

function flash(message, isError) {
  const el = document.createElement("div");
  el.textContent = message;
  el.style.cssText =
    "position:fixed;top:16px;left:50%;transform:translateX(-50%);" +
    "z-index:2147483647;padding:8px 16px;border-radius:6px;font-size:14px;" +
    "color:#fff;box-shadow:0 2px 10px rgba(0,0,0,.35);max-width:70vw;" +
    "background:" + (isError ? "#c62828" : "#2e7d32") + ";";
  document.body.appendChild(el);
  setTimeout(() => el.remove(), isError ? 6000 : 3500);
}

app.registerExtension({
  name: "better_tela.free_vram",
  nodeCreated(node) {
    if ((node.comfyClass || node.type) !== NODE_TYPE) return;

    let busy = false;
    const onClick = async () => {
      if (busy) return;
      busy = true;
      try {
        const w = node.widgets?.find((x) => x.name === "server_url");
        const server_url = String(w?.value || DEFAULT_SERVER).trim() || DEFAULT_SERVER;
        const resp = await api.fetchApi(ROUTE, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ server_url }),
        });
        let data = {};
        try { data = await resp.json(); } catch (e) { /* non-JSON error */ }
        if (!resp.ok) {
          flash("释放失败：" + (data.error || ("HTTP " + resp.status)), true);
        } else {
          const mb = data.vram_free_mb ?? "?";
          flash("已释放 tela 显存 · 当前空闲 " + mb + " MB");
        }
      } catch (err) {
        flash("释放失败：" + (err?.message || err), true);
      } finally {
        busy = false;
      }
    };

    const btn = node.addWidget("button", BUTTON_LABEL, null, onClick, { serialize: false });
    if (btn) btn.serialize = false;
    node.size = [Math.max(node.size?.[0] || 240, 260), node.size?.[1] || 90];
  },
});
