"""better_tela — pick a ComfyUI LoRA and make it loadable by tela.

tela's HTTP API only accepts a **bare model identifier** for a LoRA (any path
separator is rejected: "'lora' must be a bare model identifier without path
separators"). tela then looks the name up in ``<models>/loras`` — with
``--models D:\\AI\\Tela`` that is ``D:\\AI\\Tela\\loras``.

Rather than juggling one link per file, the whole ComfyUI LoRA folder is linked
over: ``D:\\AI\\Tela\\loras`` becomes a directory link (symbolic link if the
process is allowed to create one, otherwise a junction, which needs no admin)
pointing at the ComfyUI loras directory. No bytes are duplicated and every LoRA
in that folder is visible to tela by its bare filename.

This node lists ComfyUI's LoRAs (folder_paths), ensures that folder link exists
and outputs the spec string ``<name>:<strength>:<mode>`` for the first/last
frame node's ``lora`` socket.
"""

from __future__ import annotations

import os
import subprocess
import time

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


def _is_link(path):
    """True for a symlink or a junction (directory reparse point)."""
    try:
        if os.path.islink(path):
            return True
        isj = getattr(os.path, "isjunction", None)
        if isj is not None and isj(path):
            return True
    except OSError:
        pass
    return False


def _create_junction(link, target):
    """Directory junction via `mklink /J` — works without administrator rights."""
    r = subprocess.run(
        ["cmd", "/c", "mklink", "/J", link, target],
        capture_output=True, text=True, errors="replace",
    )
    if r.returncode != 0 or not os.path.isdir(link):
        raise OSError(f"mklink /J failed ({r.returncode}): {(r.stdout or '')}{(r.stderr or '')}")


def ensure_tela_loras_link(source_dir, models_dir=None):
    """Point tela's loras folder at ``source_dir`` (a directory link). Returns the link path.

    * already a link to the same folder -> no-op
    * a link to somewhere else      -> the link itself is replaced (target untouched)
    * a plain directory             -> renamed to ``loras.old-<timestamp>`` first, so
                                      nothing is lost, then the link is created
    """
    link = tela_loras_dir(models_dir)
    src = os.path.abspath(source_dir)
    if not os.path.isdir(src):
        raise FileNotFoundError(f"Better Tela Load LoRA: ComfyUI loras 目录不存在: {src}")
    os.makedirs(os.path.dirname(link) or ".", exist_ok=True)

    if os.path.lexists(link):
        if _is_link(link):
            try:
                if os.path.isdir(link) and os.path.samefile(link, src):
                    return link
            except OSError:
                pass
            # points somewhere else: remove the link only (never its target)
            os.rmdir(link) if os.path.isdir(link) else os.remove(link)
        elif os.path.isdir(link):
            backup = f"{link}.old-{time.strftime('%Y%m%d-%H%M%S')}"
            os.rename(link, backup)
        else:
            os.remove(link)

    try:
        os.symlink(src, link, target_is_directory=True)
    except OSError:
        _create_junction(link, src)   # no admin -> junction, same folder-link effect
    return link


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
        src = folder_paths.get_full_path("loras", lora_name)
        if not src or not os.path.isfile(src):
            raise FileNotFoundError(f"Better Tela Load LoRA: ComfyUI 里找不到 {lora_name!r}")
        ensure_tela_loras_link(os.path.dirname(os.path.abspath(src)))
        return (f"{os.path.basename(src)}:{float(strength):g}:{mode}",)


NODE_CLASS_MAPPINGS = {NODE_ID: BetterTelaLoraLoader}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "lora_names",
    "ensure_tela_loras_link",
    "BetterTelaLoraLoader",
    "MODES",
    "NODE_ID",
]
