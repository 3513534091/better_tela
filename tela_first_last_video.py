"""better_tela — first/last-frame video generation against a running ``tela serve``.

The official ComfyUI nodes only expose ``prompt / size / frames / seed / audio /
model / quant / steps / cfg / input_reference``.  Since tela 0.5.18 the HTTP API
also accepts ``first_frame`` and ``last_frame``, but nothing in ComfyUI surfaces
them -- an image has to be shipped as a **data URI**, and it only works on the
FL2VA checkpoint.  This node closes that gap:

    first_frame 鈹€鈹?                 鈹溾攢鈻?POST /v1/videos 鈹€鈻?poll 鈹€鈻?GET .../content 鈹€鈻?output/ + preview
    last_frame  鈹€鈹?
What the two images mean (they are *not* reference images):

* ``first_frame`` only  -> image-to-video: frame 0 is exactly this picture.
* ``last_frame`` only   -> the clip resolves into this picture.
* both                  -> a transition; the same image twice gives a seamless loop.

Reference images (``refs`` / ``input_reference``) are a different feature: they
preserve identity or material and leave the composition free.
"""

from __future__ import annotations

import base64
import http.client
import io as _io
import json
import os
import time
import urllib.error
import urllib.request

from .tela_save_video import _next_target, _preview_payload

NODE_ID = "TelaFirstLastFrameVideo"
DISPLAY_NAME = "Better Tela First/Last Frame Video"
NODE_CATEGORY = "better_tela"

#: ``tela serve`` on this machine listens on 8765; upstream's default is 8080.
DEFAULT_SERVER_URL = "http://127.0.0.1:8765"
#: first/last frame support lives in the FL2VA checkpoint.
DEFAULT_MODEL = "minimax-h3-fl2va-nvfp4.safetensors"
DEFAULT_PREFIX = "better_tela/fl2v"

#: The ten samplers tela 0.5.25 accepts over HTTP (the same list the official
#: TelaAdvancedOptions node offers). Before 0.5.25 only euler/lcm/piflow worked.
SAMPLERS = ("euler", "lcm", "piflow", "res_multistep", "res_2s", "er_sde",
            "euler_ancestral", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_3m_sde")
#: ``forced`` ("reuse the sound already inside the input clip") is deliberately
#: absent: this node feeds tela two still images, which carry no sound, so tela
#: answers "the render needs the clip's sound (forced audio)". Offering a value
#: that cannot ever work is worse than not offering it.
AUDIO_MODES = ("none", "generate")
SPARK_MODES = ("auto", "on", "off")
#: tri-state for the 0.5.20 toggles: "auto" means "do not send the key at all",
#: which is the only honest default when the server-side default is unknown.
TRISTATE = ("auto", "on", "off")
PIX_FMTS = ("default", "yuv420p", "yuv444p")
#: tela 0.5.24's LiteCa step cache; "" = do not send the option.
STEP_CACHES = ("", "off", "reuse", "tea", "taylor", "reuse+tea", "reuse+taylor")
WINDOW_ROPES = ("", "local", "global")

#: tela 0.5.25 warns that <=6 steps without a LoRA comes out under-denoised and
#: suggests 20-30. 20 is the new default; raise it if you have no distilled LoRA.
DEFAULT_STEPS = 20

RETRY_BUDGET_S = 30.0
RETRY_BACKOFF_INITIAL_S = 0.25
RETRY_BACKOFF_MAX_S = 2.0


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def _http_request(url, method="GET", body=None, content_type=None, timeout=900,
                  retry_budget_s=0.0):
    headers = {}
    if content_type:
        headers["Content-Type"] = content_type
    deadline = time.monotonic() + float(retry_budget_s)
    delay_s = RETRY_BACKOFF_INITIAL_S
    while True:
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"{DISPLAY_NAME}: tela serve HTTP {exc.code} for {url}: {detail}"
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError,
                http.client.HTTPException) as exc:
            remaining_s = deadline - time.monotonic()
            if remaining_s <= 0.0:
                reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                raise RuntimeError(
                    f"{DISPLAY_NAME}: tela serve unreachable at {url}: {reason}. "
                    f"Start it with D:\\Tela\\鍚姩Tela.bat and check /health."
                ) from exc
            time.sleep(min(delay_s, remaining_s))
            delay_s = min(delay_s * 2.0, RETRY_BACKOFF_MAX_S)


def _json_request(url, method="GET", payload=None, timeout=900, retry_budget_s=0.0):
    raw = json.dumps(payload).encode("utf-8") if payload is not None else None
    _, data = _http_request(
        url,
        method=method,
        body=raw,
        content_type="application/json" if raw else None,
        timeout=timeout,
        retry_budget_s=retry_budget_s,
    )
    return json.loads(data.decode("utf-8"))


def _delete_job(base, job_id):
    try:
        _http_request(f"{base}/v1/videos/{job_id}", method="DELETE", timeout=10)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# images
# --------------------------------------------------------------------------- #
def _tensor_to_data_uri(image):
    """ComfyUI IMAGE tensor -> ``data:image/png;base64,...``.

    tela 0.5.18 refuses file paths for first_frame / last_frame, so the pixels
    have to travel inside the JSON body.
    """
    import numpy as np
    from PIL import Image

    if image is None:
        return None
    if getattr(image, "dim", lambda: 0)() == 4:  # a batch
        image = image[0]
    arr = image.detach().cpu().numpy() if hasattr(image, "detach") else image
    rgb = (np.clip(arr, 0.0, 1.0) * 255.0).round().astype(np.uint8)
    if rgb.ndim == 2:  # grayscale
        rgb = np.stack([rgb] * 3, axis=-1)
    elif rgb.shape[-1] == 4:  # drop alpha
        rgb = rgb[..., :3]
    buf = _io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# --------------------------------------------------------------------------- #
# request building (kept free of torch so it can be tested on its own)
# --------------------------------------------------------------------------- #
def validate_geometry(width, height):
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError(f"{DISPLAY_NAME}: width/height must be positive, got {width}x{height}")
    if width % 32 or height % 32:
        near_w = max(32, round(width / 32) * 32)
        near_h = max(32, round(height / 32) * 32)
        raise ValueError(
            f"{DISPLAY_NAME}: width/height must be multiples of 32, got {width}x{height}. "
            f"Nearest legal size is {near_w}x{near_h}."
        )
    return width, height


def legal_frame_counts(limit=256):
    """tela only renders 17*n+5 frames: 5, 22, 39, 56, 73, 90, 107, 124, ..."""
    return [5 + 17 * n for n in range(limit) if 5 + 17 * n <= 4096]


def build_payload(prompt, width, height, frames, seed, steps, sampler, audio,
                  first_frame_uri=None, last_frame_uri=None, cfg=0.0,
                  prompt_neg="", model=DEFAULT_MODEL, shift="", knots="",
                  spark="auto", window_frames=0, spark_reblock_reuse="auto",
                  keyframe_until=0.0, pins="", crf=-1, pix_fmt="default",
                  lora="", extra_options="", window_overlap=0, window_blend="",
                  window_rope="", step_cache="", spark_topk=0.0):
    """Assemble the JSON body for ``POST /v1/videos``.

    Only keys the server actually understands are emitted -- anything unknown
    comes back as HTTP 400. Every optional key also has a "leave it alone"
    default (0 / -1 / auto / default / empty), so nothing here silently
    overrides a server-side setting.
    """
    width, height = validate_geometry(width, height)

    if sampler not in SAMPLERS:
        raise ValueError(
            f"{DISPLAY_NAME}: sampler must be one of {SAMPLERS}, got {sampler!r}. "
            f"(tela rejects 'pika_6' over HTTP even though the CLI accepts it.)"
        )
    if audio not in AUDIO_MODES:
        raise ValueError(
            f"{DISPLAY_NAME}: audio must be one of {AUDIO_MODES}, got {audio!r}. "
            f"'forced' is not offered: it means \"reuse the sound inside the input "
            f"clip\", and first/last frames carry no sound."
        )
    if spark not in SPARK_MODES:
        raise ValueError(f"{DISPLAY_NAME}: spark must be one of {SPARK_MODES}, got {spark!r}")
    if spark_reblock_reuse not in TRISTATE:
        raise ValueError(
            f"{DISPLAY_NAME}: spark_reblock_reuse must be one of {TRISTATE}, "
            f"got {spark_reblock_reuse!r}"
        )
    if pix_fmt not in PIX_FMTS:
        raise ValueError(
            f"{DISPLAY_NAME}: pix_fmt must be one of {PIX_FMTS}, got {pix_fmt!r}"
        )
    if int(crf) > 51:
        raise ValueError(f"{DISPLAY_NAME}: crf must be -1..51, got {crf}")
    window_frames = int(window_frames)
    if window_frames < 0:
        raise ValueError(f"{DISPLAY_NAME}: window_frames must be >= 0, got {window_frames}")
    window_overlap = int(window_overlap)
    if window_overlap < 0:
        raise ValueError(f"{DISPLAY_NAME}: window_overlap must be >= 0, got {window_overlap}")
    if window_rope not in WINDOW_ROPES:
        raise ValueError(
            f"{DISPLAY_NAME}: window_rope must be one of {WINDOW_ROPES}, got {window_rope!r}"
        )
    if step_cache not in STEP_CACHES:
        raise ValueError(
            f"{DISPLAY_NAME}: step_cache must be one of {STEP_CACHES}, got {step_cache!r}"
        )
    spark_topk = float(spark_topk)
    if not 0.0 <= spark_topk <= 0.95:
        raise ValueError(f"{DISPLAY_NAME}: spark_topk must be 0..0.95, got {spark_topk}")
    keyframe_until = float(keyframe_until)
    if not 0.0 <= keyframe_until <= 1.0:
        raise ValueError(
            f"{DISPLAY_NAME}: keyframe_until must be 0..1, got {keyframe_until}"
        )

    payload = {
        "prompt": prompt,
        "size": f"{width}x{height}",
        "frames": int(frames),
        "seed": int(seed),
        "steps": int(steps),
        "sampler": sampler,
        "audio": audio,
    }
    if cfg and float(cfg) > 0.0:
        payload["cfg"] = float(cfg)
    if first_frame_uri:
        payload["first_frame"] = first_frame_uri
    if last_frame_uri:
        payload["last_frame"] = last_frame_uri
    if prompt_neg and prompt_neg.strip():
        payload["prompt_neg"] = prompt_neg
    if model and model.strip():
        payload["model"] = model.strip()
    if shift and str(shift).strip():
        # NOTE: a string like "12/3"; sending the number 12 is a 400.
        payload["shift"] = str(shift).strip()
    if knots and str(knots).strip():
        payload["knots"] = str(knots).strip()
    if spark == "on":
        payload["spark"] = True
    elif spark == "off":
        payload["spark"] = False

    # --- 0.5.20 passthroughs, all "omit unless asked" --------------------- #
    if window_frames > 0:
        # The server snaps this to 17j+5 (minimum 39) and streams the clip in
        # constant VRAM windows instead of one pass.
        payload["window_frames"] = window_frames
    if spark_reblock_reuse == "on":
        payload["spark_reblock_reuse"] = True
    elif spark_reblock_reuse == "off":
        payload["spark_reblock_reuse"] = False
    if keyframe_until > 0.0:
        payload["keyframe_until"] = keyframe_until
    if pins and str(pins).strip():
        payload["pins"] = str(pins).strip()
    if int(crf) >= 0:
        payload["crf"] = int(crf)
    if pix_fmt != "default":
        payload["pix_fmt"] = pix_fmt

    # --- 0.5.25 additions -------------------------------------------------- #
    # window triplet (window_frames above is the first of the four)
    if window_overlap > 0:
        payload["window_overlap"] = window_overlap
    if window_blend and str(window_blend).strip():
        # e.g. "auto", "average", "pin", "warmup:4:5" -- free-form string on
        # purpose: the parameterised forms are part of the CLI grammar.
        payload["window_blend"] = str(window_blend).strip()
    if window_rope.strip():
        payload["window_rope"] = window_rope.strip()
    if spark_topk > 0.0:
        # the official Advanced node sends this hyphenated key at top level
        payload["spark-topk"] = spark_topk

    # Per-request `options` list: this is where LoRA switching and step-cache
    # live (tela 0.5.23+). Startup --lora persists, so to use a different LoRA
    # we must send lora=none first and the new spec second.
    options = []
    if lora and str(lora).strip():
        spec = str(lora).strip()
        if spec.lower() != "none":
            options.append("lora=none")
            options.append("lora=" + spec)
        else:
            options.append("lora=none")
    if step_cache:
        options.append("step-cache=" + step_cache)
    if extra_options and str(extra_options).strip():
        for line in str(extra_options).splitlines():
            s = line.strip()
            if s and s not in options:
                options.append(s)
    if options:
        payload["options"] = options
    return payload


# --------------------------------------------------------------------------- #
# progress
# --------------------------------------------------------------------------- #
def _safe(callback, job):
    """Call a progress callback and never let it break a render."""
    if callback is None:
        return
    try:
        callback(job)
    except Exception:
        pass


class _TelaProgress:
    """Feed tela's own 0-100 ``progress`` into ComfyUI's progress bar.

    ComfyUI drives the bar from ``comfy.utils.ProgressBar``, which reports through
    ``PROGRESS_BAR_HOOK`` (100 ms / 0.5 % throttle). That hook only exists inside a
    node execution, so outside ComfyUI this quietly degrades to a no-op and
    ``render_first_last_video`` stays usable from a plain script.
    """

    def __init__(self, total=100):
        self._bar = None
        try:
            import comfy.utils  # noqa: F401  (only importable inside ComfyUI)
            self._bar = comfy.utils.ProgressBar(total)
        except Exception:
            self._bar = None

    @property
    def active(self):
        return self._bar is not None

    def __call__(self, job):
        if self._bar is None or not isinstance(job, dict):
            return
        pct = job.get("progress")
        if pct is None:
            return
        self._bar.update_absolute(max(0.0, min(float(self._bar.total), float(pct))))

    def finish(self):
        if self._bar is not None:
            self._bar.update_absolute(self._bar.total)


# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #
def render_first_last_video(prompt, width=512, height=768, frames=22, seed=0,
                            steps=DEFAULT_STEPS, cfg=0.0, sampler="euler", audio="none",
                            first_frame=None, last_frame=None, prompt_neg="",
                            model=DEFAULT_MODEL, shift="12/3", knots="",
                            spark="auto", filename_prefix=DEFAULT_PREFIX,
                            server_url=DEFAULT_SERVER_URL, poll_interval_s=0.5,
                            timeout_s=1800, progress=None, window_frames=0,
                            spark_reblock_reuse="auto", keyframe_until=0.0,
                            pins="", crf=-1, pix_fmt="default",
                            lora="", extra_options="", window_overlap=0,
                            window_blend="", window_rope="", step_cache="",
                            spark_topk=0.0):
    """Queue one FL2VA job, wait for it, save the MP4 and return a result dict."""
    base = (server_url or DEFAULT_SERVER_URL).rstrip("/")
    deadline = time.monotonic() + float(timeout_s)

    payload = build_payload(
        prompt, width, height, frames, seed, steps, sampler, audio,
        first_frame_uri=_tensor_to_data_uri(first_frame),
        last_frame_uri=_tensor_to_data_uri(last_frame),
        cfg=cfg, prompt_neg=prompt_neg, model=model, shift=shift, knots=knots,
        spark=spark, window_frames=window_frames,
        spark_reblock_reuse=spark_reblock_reuse, keyframe_until=keyframe_until,
        pins=pins, crf=crf, pix_fmt=pix_fmt,
        lora=lora, extra_options=extra_options, window_overlap=window_overlap,
        window_blend=window_blend, window_rope=window_rope,
        step_cache=step_cache, spark_topk=spark_topk,
    )
    if "first_frame" not in payload and "last_frame" not in payload:
        # Not an error -- FL2VA still does plain text-to-video -- but it is
        # almost never what someone wiring this node up meant to do.
        print(f"[{DISPLAY_NAME}] warning: neither first_frame nor last_frame is connected; "
              f"this will run as plain text-to-video.")

    job = _json_request(f"{base}/v1/videos", method="POST", payload=payload)
    job_id = job.get("id")
    if not job_id:
        raise RuntimeError(f"{DISPLAY_NAME}: tela did not return a job id: {job!r}")

    try:
        _safe(progress, job)  # queued, 0 %
        while job.get("status") in ("queued", "in_progress"):
            if time.monotonic() > deadline:
                _delete_job(base, job_id)
                raise RuntimeError(
                    f"{DISPLAY_NAME}: job {job_id} still {job.get('status')} after "
                    f"{timeout_s}s; it was cancelled on the server."
                )
            time.sleep(float(poll_interval_s))
            job = _json_request(f"{base}/v1/videos/{job_id}", retry_budget_s=RETRY_BUDGET_S)
            _safe(progress, job)

        if job.get("status") != "completed":
            if job.get("status") == "failed":
                _delete_job(base, job_id)
            err = (job.get("error") or {}).get("message", "unknown error")
            raise RuntimeError(f"{DISPLAY_NAME}: job {job_id} failed: {err}")

        _, mp4_bytes = _http_request(
            f"{base}/v1/videos/{job_id}/content", retry_budget_s=RETRY_BUDGET_S
        )
    finally:
        # The bytes are ours now; the server-side temp file and its index entry
        # are not needed either way.
        _delete_job(base, job_id)

    if not mp4_bytes:
        raise RuntimeError(f"{DISPLAY_NAME}: job {job_id} completed but returned 0 bytes")

    folder, filename, subfolder = _next_target(filename_prefix, "mp4")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, filename)
    with open(dest, "wb") as fh:
        fh.write(mp4_bytes)

    return {
        "path": dest,
        "subfolder": subfolder,
        "filename": filename,
        "bytes": len(mp4_bytes),
        "job_id": job_id,
        "size": payload["size"],
        "frames": payload["frames"],
    }


# --------------------------------------------------------------------------- #
# New-style node (comfy_api v3)
# --------------------------------------------------------------------------- #
# The tooltips have to live in the schema: the right-hand info panel renders
# whatever `/object_info` reports and never consults the i18n store, so text only
# present in locales/ shows up as an empty cell there. The zh locale still covers
# the node name, the node description and the socket hover.
_INPUT_HELP = {
    "server_url": "Where `tela serve` listens. This machine runs it on 8765; "
                  "upstream's default is 8080.",
    "prompt": "What happens between the frames. Frame 0 is locked to your image, "
              "so describe how what is already there moves.",
    "width": "Must be a multiple of 32.",
    "height": "Must be a multiple of 32.",
    "frames": "tela rounds this up to 17*n+5 (5, 22, 39, 56, 73, 90, 107, 124, ...).",
    "cfg": "0 = do not send the field at all, letting the server use its own default.",
    "first_frame": "IMAGE for frame 0. With only this it behaves as image-to-video. "
                   "Sent as a data URI.",
    "last_frame": "IMAGE the clip resolves into. Both frames given = a transition; "
                  "the same image in both = a seamless loop, but the picture will "
                  "barely move.",
    "prompt_neg": "Negative prompt. The JSON key is `prompt_neg`, not `negative_prompt`.",
    "model": "Must be an FL2VA checkpoint for first/last frames. Switching reloads "
             "weights (~3-4 s).",
    "shift": "Video shift as a STRING pair like \"12/3\" or \"6/3\". "
             "Sending a bare number is a 400.",
    "knots": "Optional knot curve, e.g. \"1.0,0.9,0.7,0.4,0.0\". Empty = omit.",
    "spark": "Spark sparse attention: auto = leave the server default alone.",
    "filename_prefix": "Slash makes a subfolder; a counter is appended and nothing "
                       "is overwritten.",
    "timeout_s": "Cancel the job if it is still running after this; the server-side "
                 "entry is deleted too.",
    "window_frames": "0 = off. Above 0 the clip is rendered in constant-VRAM windows "
                     "of this many frames (snapped to 17n+5, minimum 39) instead of one "
                     "pass -- the lever for long clips that would otherwise swap.",
    "spark_reblock_reuse": "Spark reblock reuse (tela 0.5.20). auto = do not send the "
                           "key, leaving the server default alone.",
    "keyframe_until": "0 = no limit. Above 0, how far into the clip the keyframes keep "
                      "steering before the model is let go.",
    "pins": "Optional keyframe pins, e.g. \"f0,none,...\". Empty = omit.",
    "crf": "-1 leaves it to the server (its default is 16). 0-51 is x264 CRF: higher "
           "means smaller and rougher.",
    "pix_fmt": "default = leave it to the server. yuv444p keeps more chroma than "
               "yuv420p at a larger file size.",
    "steps": "Default 20. tela 0.5.25 warns that ~6 steps with no LoRA comes out "
             "under-denoised; 20-30 is the range it suggests (less with a turbo/"
             "distilled LoRA).",
    "lora": "Per-request LoRA (tela 0.5.23+). Leave empty to keep the server's "
            "startup state. \"none\" unloads it. Otherwise give spec "
            "<file.safetensors>[:strength[:branch|fold|ref]] -- the node sends "
            "lora=none first, then lora=<spec>.",
    "extra_options": "Raw `options` lines (one per line), e.g. lora=... or "
                     "step-cache=tea. Passed straight through as the JSON "
                     "`options` array.",
    "window_overlap": "Overlap between windows in frames (0 = server default). "
                      "Only meaningful together with window_frames, e.g. 124 + 22.",
    "window_blend": "How overlapping frames are blended: auto / average / pin / "
                    "warmup, optionally parameterised, e.g. warmup:4:5 or pin:carry.",
    "window_rope": "local = time resets per window (default on the CLI); "
                   "global = one continuous clock.",
    "step_cache": "LiteCa step cache (tela 0.5.24, 1.7-1.8x faster multistep). "
                  "Empty = don't send it. Sent as options entry step-cache=<v>.",
    "spark_topk": "Spark top-k fraction, 0-0.95. 0 = don't send it.",
}


def _build_v3_node():
    from comfy_api.latest import io, ui

    class TelaFirstLastFrameVideo(io.ComfyNode):
        @classmethod
        def define_schema(cls):
            opt = dict(optional=True)
            adv = dict(optional=True, advanced=True)
            return io.Schema(
                node_id=NODE_ID,
                display_name=DISPLAY_NAME,
                category=NODE_CATEGORY,
                description=(
                    "Renders a video from a first frame and/or a last frame through a "
                    "running tela serve, then saves it into ComfyUI's output folder "
                    "with a preview. Fills the gap the official nodes leave open."
                ),
                is_output_node=True,
                inputs=[
                    io.String.Input("server_url", default=DEFAULT_SERVER_URL,
                                    tooltip=_INPUT_HELP["server_url"]),
                    io.String.Input("prompt", multiline=True, default="",
                                    tooltip=_INPUT_HELP["prompt"]),
                    io.Int.Input("width", default=512, min=32, max=4096, step=32,
                                 tooltip=_INPUT_HELP["width"]),
                    io.Int.Input("height", default=768, min=32, max=4096, step=32,
                                 tooltip=_INPUT_HELP["height"]),
                    io.Int.Input("frames", default=22, min=5, max=1024,
                                 tooltip=_INPUT_HELP["frames"]),
                    io.Int.Input("seed", default=0, min=0, max=0xFFFFFFFF,
                                 control_after_generate=True),
                    io.Int.Input("steps", default=DEFAULT_STEPS, min=1, max=100,
                                 tooltip=_INPUT_HELP["steps"]),
                    io.Float.Input("cfg", default=0.0, min=0.0, max=20.0, step=0.1,
                                   tooltip=_INPUT_HELP["cfg"]),
                    io.Combo.Input("sampler", options=list(SAMPLERS), default="euler"),
                    io.Combo.Input("audio", options=list(AUDIO_MODES), default="none"),
                    io.Image.Input("first_frame", **opt,
                                   tooltip=_INPUT_HELP["first_frame"]),
                    io.Image.Input("last_frame", **opt,
                                   tooltip=_INPUT_HELP["last_frame"]),
                    io.String.Input("prompt_neg", multiline=True, default="", **opt,
                                    tooltip=_INPUT_HELP["prompt_neg"]),
                    io.String.Input("model", default=DEFAULT_MODEL, **opt,
                                    tooltip=_INPUT_HELP["model"]),
                    io.String.Input("shift", default="12/3", **adv,
                                    tooltip=_INPUT_HELP["shift"]),
                    io.String.Input("knots", default="", **adv,
                                    tooltip=_INPUT_HELP["knots"]),
                    io.Combo.Input("spark", options=list(SPARK_MODES), default="auto", **adv,
                                   tooltip=_INPUT_HELP["spark"]),
                    # --- 0.5.20 passthroughs (all advanced) ------------------ #
                    io.Int.Input("window_frames", default=0, min=0, max=1024, step=1, **adv,
                                 tooltip=_INPUT_HELP["window_frames"]),
                    io.Combo.Input("spark_reblock_reuse", options=list(TRISTATE),
                                   default="auto", **adv,
                                   tooltip=_INPUT_HELP["spark_reblock_reuse"]),
                    io.Float.Input("keyframe_until", default=0.0, min=0.0, max=1.0,
                                   step=0.01, **adv,
                                   tooltip=_INPUT_HELP["keyframe_until"]),
                    io.String.Input("pins", default="", **adv,
                                    tooltip=_INPUT_HELP["pins"]),
                    io.Int.Input("crf", default=-1, min=-1, max=51, step=1, **adv,
                                 tooltip=_INPUT_HELP["crf"]),
                    io.Combo.Input("pix_fmt", options=list(PIX_FMTS), default="default", **adv,
                                   tooltip=_INPUT_HELP["pix_fmt"]),
                    # --- 0.5.25 additions (all advanced) ---------------------- #
                    io.String.Input("lora", default="", **adv,
                                    tooltip=_INPUT_HELP["lora"]),
                    io.String.Input("extra_options", multiline=True, default="", **adv,
                                    tooltip=_INPUT_HELP["extra_options"]),
                    io.Int.Input("window_overlap", default=0, min=0, max=128, step=1, **adv,
                                 tooltip=_INPUT_HELP["window_overlap"]),
                    io.String.Input("window_blend", default="", **adv,
                                    tooltip=_INPUT_HELP["window_blend"]),
                    io.Combo.Input("window_rope", options=list(WINDOW_ROPES),
                                   default="", **adv,
                                   tooltip=_INPUT_HELP["window_rope"]),
                    io.Combo.Input("step_cache", options=list(STEP_CACHES),
                                   default="", **adv,
                                   tooltip=_INPUT_HELP["step_cache"]),
                    io.Float.Input("spark_topk", default=0.0, min=0.0, max=0.95,
                                   step=0.05, **adv,
                                   tooltip=_INPUT_HELP["spark_topk"]),
                    io.String.Input("filename_prefix", default=DEFAULT_PREFIX, **opt,
                                    tooltip=_INPUT_HELP["filename_prefix"]),
                    io.Float.Input("poll_interval_s", default=0.5, min=0.1, max=10.0,
                                   step=0.1, **opt),
                    io.Int.Input("timeout_s", default=1800, min=30, max=86400, **opt,
                                 tooltip=_INPUT_HELP["timeout_s"]),
                ],
                outputs=[io.String.Output("video_path", display_name="video_path",
                                          tooltip="Absolute path of the saved MP4.")],
            )

        @classmethod
        def execute(cls, server_url=DEFAULT_SERVER_URL, prompt="", width=512, height=768,
                    frames=22, seed=0, steps=DEFAULT_STEPS, cfg=0.0, sampler="euler",
                    audio="none",
                    first_frame=None, last_frame=None, prompt_neg="",
                    model=DEFAULT_MODEL, shift="12/3", knots="", spark="auto",
                    window_frames=0, spark_reblock_reuse="auto", keyframe_until=0.0,
                    pins="", crf=-1, pix_fmt="default",
                    lora="", extra_options="", window_overlap=0, window_blend="",
                    window_rope="", step_cache="", spark_topk=0.0,
                    filename_prefix=DEFAULT_PREFIX, poll_interval_s=0.5, timeout_s=1800):
            bar = _TelaProgress()
            res = render_first_last_video(
                prompt=prompt, width=width, height=height, frames=frames, seed=seed,
                steps=steps, cfg=cfg, sampler=sampler, audio=audio,
                first_frame=first_frame, last_frame=last_frame, prompt_neg=prompt_neg,
                model=model, shift=shift, knots=knots, spark=spark,
                window_frames=window_frames, spark_reblock_reuse=spark_reblock_reuse,
                keyframe_until=keyframe_until, pins=pins, crf=crf, pix_fmt=pix_fmt,
                lora=lora, extra_options=extra_options, window_overlap=window_overlap,
                window_blend=window_blend, window_rope=window_rope,
                step_cache=step_cache, spark_topk=spark_topk,
                filename_prefix=filename_prefix, server_url=server_url,
                poll_interval_s=poll_interval_s, timeout_s=timeout_s,
                progress=bar,
            )
            bar.finish()
            return io.NodeOutput(
                res["path"],
                ui=ui.PreviewVideo([
                    ui.SavedResult(res["filename"], res["subfolder"], io.FolderType.output)
                ]),
            )

    return TelaFirstLastFrameVideo


# --------------------------------------------------------------------------- #
# Legacy node (INPUT_TYPES) — fallback for older ComfyUI builds.
# --------------------------------------------------------------------------- #
class TelaFirstLastFrameVideoLegacy:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "server_url": ("STRING", {"default": DEFAULT_SERVER_URL}),
                "prompt": ("STRING", {"multiline": True, "default": ""}),
                "width": ("INT", {"default": 512, "min": 32, "max": 4096, "step": 32}),
                "height": ("INT", {"default": 768, "min": 32, "max": 4096, "step": 32}),
                "frames": ("INT", {"default": 22, "min": 5, "max": 1024}),
                "seed": ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFF}),
                "steps": ("INT", {"default": DEFAULT_STEPS, "min": 1, "max": 100}),
                "cfg": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 20.0, "step": 0.1}),
                "sampler": (list(SAMPLERS), {"default": "euler"}),
                "audio": (list(AUDIO_MODES), {"default": "none"}),
            },
            "optional": {
                "first_frame": ("IMAGE",),
                "last_frame": ("IMAGE",),
                "prompt_neg": ("STRING", {"multiline": True, "default": ""}),
                "model": ("STRING", {"default": DEFAULT_MODEL}),
                "shift": ("STRING", {"default": "12/3", "advanced": True}),
                "knots": ("STRING", {"default": "", "advanced": True}),
                "spark": (list(SPARK_MODES), {"default": "auto", "advanced": True}),
                "window_frames": ("INT", {"default": 0, "min": 0, "max": 1024, "advanced": True}),
                "spark_reblock_reuse": (list(TRISTATE), {"default": "auto", "advanced": True}),
                "keyframe_until": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0,
                                             "step": 0.01, "advanced": True}),
                "pins": ("STRING", {"default": "", "advanced": True}),
                "crf": ("INT", {"default": -1, "min": -1, "max": 51, "advanced": True}),
                "pix_fmt": (list(PIX_FMTS), {"default": "default", "advanced": True}),
                "lora": ("STRING", {"default": "", "advanced": True}),
                "extra_options": ("STRING", {"multiline": True, "default": "", "advanced": True}),
                "window_overlap": ("INT", {"default": 0, "min": 0, "max": 128, "advanced": True}),
                "window_blend": ("STRING", {"default": "", "advanced": True}),
                "window_rope": (list(WINDOW_ROPES), {"default": "", "advanced": True}),
                "step_cache": (list(STEP_CACHES), {"default": "", "advanced": True}),
                "spark_topk": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 0.95,
                                         "step": 0.05, "advanced": True}),
                "filename_prefix": ("STRING", {"default": DEFAULT_PREFIX}),
                "poll_interval_s": ("FLOAT", {"default": 0.5, "min": 0.1, "max": 10.0, "step": 0.1}),
                "timeout_s": ("INT", {"default": 1800, "min": 30, "max": 86400}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("video_path",)
    FUNCTION = "render"
    OUTPUT_NODE = True
    CATEGORY = NODE_CATEGORY

    def render(self, server_url=DEFAULT_SERVER_URL, prompt="", width=512, height=768,
               frames=22, seed=0, steps=DEFAULT_STEPS, cfg=0.0, sampler="euler",
               audio="none",
               first_frame=None, last_frame=None, prompt_neg="",
               model=DEFAULT_MODEL, shift="12/3", knots="", spark="auto",
               window_frames=0, spark_reblock_reuse="auto", keyframe_until=0.0,
               pins="", crf=-1, pix_fmt="default",
               lora="", extra_options="", window_overlap=0, window_blend="",
               window_rope="", step_cache="", spark_topk=0.0,
               filename_prefix=DEFAULT_PREFIX, poll_interval_s=0.5, timeout_s=1800):
        bar = _TelaProgress()
        res = render_first_last_video(
            prompt=prompt, width=width, height=height, frames=frames, seed=seed,
            steps=steps, cfg=cfg, sampler=sampler, audio=audio,
            first_frame=first_frame, last_frame=last_frame, prompt_neg=prompt_neg,
            model=model, shift=shift, knots=knots, spark=spark,
            window_frames=window_frames, spark_reblock_reuse=spark_reblock_reuse,
            keyframe_until=keyframe_until, pins=pins, crf=crf, pix_fmt=pix_fmt,
            lora=lora, extra_options=extra_options, window_overlap=window_overlap,
            window_blend=window_blend, window_rope=window_rope,
            step_cache=step_cache, spark_topk=spark_topk,
            filename_prefix=filename_prefix, server_url=server_url,
            poll_interval_s=poll_interval_s, timeout_s=timeout_s,
            progress=bar,
        )
        bar.finish()
        return {
            "ui": {"gifs": [_preview_payload(res["filename"], res["subfolder"], res["path"])]},
            "result": (res["path"],),
        }


def _load_node_class():
    try:
        return _build_v3_node()
    except Exception:  # pragma: no cover - older ComfyUI without comfy_api.latest
        return TelaFirstLastFrameVideoLegacy


NODE_CLASS_MAPPINGS = {NODE_ID: _load_node_class()}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "render_first_last_video",
    "build_payload",
    "validate_geometry",
    "legal_frame_counts",
    "TelaFirstLastFrameVideoLegacy",
]
