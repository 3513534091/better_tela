"""better_tela — a button node that hands tela's VRAM back to Windows.

Unlike every other node this one is not driven by the queue: the web extension
in ``web/free_vram.js`` adds a button to the node and calls the ComfyUI route
``POST /better_tela/free_vram`` directly when it is pressed.

Refuses (HTTP 409 + a JSON error) when tela is currently rendering: /free while a
job is running would fight the job for VRAM, so the node checks ``/health``
(``jobs_in_progress`` / ``jobs_queued``) and the ``/v1/videos`` list first and
only frees when everything is idle.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

#: NOT "TelaFreeVRAM": tela's official ComfyUI pack already registers that id
#: (its own VRAM-free node). Registering the same key loses the race and our
#: node silently never appears -- the official one overwrites it.
NODE_ID = "BetterTelaFreeVRAM"
DISPLAY_NAME = "Free tela VRAM"
NODE_CATEGORY = "better_tela"
DEFAULT_SERVER_URL = "http://127.0.0.1:8765"

ROUTE_PATH = "/better_tela/free_vram"

#: local calls must not go through a system proxy
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class TelaBusyError(RuntimeError):
    """tela is rendering (or has a queued job), so freeing VRAM is refused."""


def _http_json(url, method="GET", payload=None, timeout=15):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"tela HTTP {exc.code}: {detail[:300]}") from exc
    except Exception as exc:
        raise RuntimeError(f"tela 连不上（{url}）: {exc}") from exc


def tela_health(server_url=DEFAULT_SERVER_URL):
    return _http_json(server_url.rstrip("/") + "/health", timeout=10)


def _busy_now(base, health):
    """Return (busy, message). Busy if health or the job list says a job is active."""
    inflight = int(health.get("jobs_in_progress") or 0)
    queued = int(health.get("jobs_queued") or 0)
    if inflight or queued:
        return True, (f"tela 正在跑视频（进行中 {inflight}，排队 {queued}）——"
                      f"等它跑完再释放显存")
    try:
        listing = _http_json(base + "/v1/videos", timeout=10)
    except Exception:
        listing = {}
    active = []
    for job in (listing.get("data") or []):
        if isinstance(job, dict) and job.get("status") in ("queued", "in_progress"):
            active.append(job.get("id") or "?")
    if active:
        return True, (f"tela 还有 {len(active)} 个任务在跑（{', '.join(map(str, active[:3]))}）——"
                      f"等它跑完再释放显存")
    return False, ""


def free_tela_vram(server_url=DEFAULT_SERVER_URL):
    """POST /free on tela if it is idle. Raises TelaBusyError when a job is active."""
    base = (server_url or DEFAULT_SERVER_URL).rstrip("/")
    health = tela_health(base)
    busy, why = _busy_now(base, health)
    if busy:
        raise TelaBusyError(why)
    result = _http_json(base + "/free", method="POST", payload={}, timeout=60)
    if not isinstance(result, dict):
        result = {"raw": result}
    result.setdefault("ok", True)
    return result


# --------------------------------------------------------------------------- #
# ComfyUI HTTP route (the button calls this)
# --------------------------------------------------------------------------- #
async def free_vram_handler(request):
    """aiohttp handler for POST /better_tela/free_vram  {server_url}."""
    try:
        from aiohttp import web
    except Exception:  # pragma: no cover
        return None
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    server_url = str(data.get("server_url") or DEFAULT_SERVER_URL).strip()
    try:
        result = free_tela_vram(server_url)
    except TelaBusyError as exc:
        return web.json_response({"ok": False, "code": "busy", "error": str(exc)}, status=409)
    except Exception as exc:
        return web.json_response({"ok": False, "code": "error", "error": str(exc)}, status=502)
    return web.json_response(result)


def _register_routes():
    try:
        from server import PromptServer
        routes = PromptServer.instance.routes
    except Exception:
        return False
    try:
        routes.post(ROUTE_PATH)(free_vram_handler)
        return True
    except Exception:
        return False


_ROUTE_REGISTERED = _register_routes()


# --------------------------------------------------------------------------- #
# Node — never queued; the button in web/free_vram.js does the work
# --------------------------------------------------------------------------- #
class TelaFreeVRAM:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "server_url": ("STRING", {"default": DEFAULT_SERVER_URL}),
            }
        }

    RETURN_TYPES = ()
    RETURN_NAMES = ()
    FUNCTION = "noop"
    OUTPUT_NODE = True
    CATEGORY = NODE_CATEGORY

    def noop(self, server_url=DEFAULT_SERVER_URL):
        # Deliberately does nothing when queued: the VRAM release is the button,
        # not a queue side effect. Returns an empty UI payload so ComfyUI is happy.
        return {"ui": {}}


NODE_CLASS_MAPPINGS = {NODE_ID: TelaFreeVRAM}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "free_tela_vram",
    "TelaBusyError",
    "TelaFreeVRAM",
    "ROUTE_PATH",
]
