"""better_tela — pick a ComfyUI LoRA and make it loadable by tela.

tela's HTTP API only accepts a **bare model identifier** for a LoRA (any path
separator is rejected: "'lora' must be a bare model identifier without path
separators"). tela then looks the name up in ``<models>/loras`` — with
``--models D:\\AI\\Tela`` that is ``D:\\AI\\Tela\\loras``.

ComfyUI keeps its LoRAs elsewhere (on this machine ``D:\\AI\\AIGC_Models\\loras``
plus the two Desktop folders). This node bridges the two: it picks the file
from ComfyUI's loras list, hard-links it into tela's loras folder (same volume:
zero extra bytes) or copies it (cross volume), and outputs the spec string
``<name>:<strength>:<mode>`` for the first/last-frame node's ``lora`` socket.
"""

from __future__ import annotations

import hashlib
import os
import shutil

try:  # Provided by ComfyUI at runtime.
    import folder_paths  # type: ignore
except Exception:  # pragma: no cover - importable standalone
    folder_paths = None  # type: ignore

NODE_ID = "BetterTelaLoraLoader"
DISPLAY_NAME = "Load LoRA (Better Tela)"
NODE_CATEGORY = "better_tela"

#: tela's model root for this machine (where `--models` points). Its LoRA folder
#: is <root>/loras.
DEFAULT_TELA_MODELS = os.environ.get("TELA_MODELS") or r"D:\AI\Tela"

#: tela's LoRA application modes.
#:   branch — runtime BF16 branch, no re-quantisation. REQUIRED for INT4/NVFP4
#:            checkpoints (ours: minimax-h3-fl2va-nvfp4).
#:   fold   — merge into weights at load time; only for INT8/BF16 checkpoints.
#:   ref    — the CodecOPSD reference-row LoRA used by --ref-tokens codec.
MODES = ("branch", "fold", "ref")


def lora_names():
    """ComfyUI's LoRA filenames (empty list when folder_paths is unavailable)."""
    if folder_paths is None:
        return []
    try:
        return list(folder_paths.get_filename_list("loras"))
    except Exception:
        return []


def tela_loras_dir(models_dir=None):
    return os.path.join(models_dir or DEFAULT_TELA_MODELS, "loras")


def link_lora_into_tela(lora_name, models_dir=None):
    """Make ComfyUI's LoRA visible to tela; return the bare name tela accepts.

    Hard link if possible (same volume, zero extra bytes), else copy.
    A different file that already owns the target name is NOT overwritten: the
    new one is linked under a ``bt_<hash>_`` name instead.
    """
    if folder_paths is None:
        raise RuntimeError("Better Tela Load LoRA: folder_paths 不可用（只能在 ComfyUI 里用）")
    src = folder_paths.get_full_path("loras", lora_name)
    if not src or not os.path.isfile(src):
        raise FileNotFoundError(f"Better Tela Load LoRA: ComfyUI 里找不到 {lora_name!r}")

    dest_dir = tela_loras_dir(models_dir)
    os.makedirs(dest_dir, exist_ok=True)

    name = os.path.basename(src)          # HTTP wants no path separators
    dest = os.path.join(dest_dir, name)
    if os.path.exists(dest):
        try:
            if os.path.samefile(src, dest):
                return name
        except OSError:
            pass
        digest = hashlib.sha1(os.path.abspath(src).lower().encode("utf-8")).hexdigest()[:8]
        name = f"bt_{digest}_{name}"
        dest = os.path.join(dest_dir, name)
        if os.path.exists(dest):
            try:
                if os.path.samefile(src, dest):
                    return name
            except OSError:
                pass
            raise RuntimeError(f"Better Tela Load LoRA: tela loras 目录里已有同名文件 {dest}")

    try:
        os.link(src, dest)        # same volume -> hard link, zero extra bytes
    except OSError:
        shutil.copy2(src, dest)   # cross volume -> copy
    return name


class BetterTelaLoraLoader:
    @classmethod
    def INPUT_TYPES(cls):
        names = lora_names()
        options = names if names else ["<no LoRAs found in ComfyUI>"]
        return {
            "required": {
                "lora_name": (options, {"default": options[0]}),
                "strength": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 5.0, "step": 0.05}),
                "mode": (list(MODES), {"default": "branch"}),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("lora",)
    FUNCTION = "load_lora"
    CATEGORY = NODE_CATEGORY

    def load_lora(self, lora_name, strength=1.0, mode="branch"):
        if lora_name not in lora_names():
            raise ValueError(
                f"Better Tela Load LoRA: {lora_name!r} 不在 ComfyUI 的 loras 列表里"
            )
        if mode not in MODES:
            raise ValueError(f"Better Tela Load LoRA: mode 必须是 {MODES} 之一，得到 {mode!r}")
        name = link_lora_into_tela(lora_name)
        return (f"{name}:{float(strength):g}:{mode}",)


NODE_CLASS_MAPPINGS = {NODE_ID: BetterTelaLoraLoader}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "lora_names",
    "link_lora_into_tela",
    "BetterTelaLoraLoader",
    "MODES",
    "NODE_ID",
]
