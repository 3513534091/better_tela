from .tela_save_video import (
    NODE_CLASS_MAPPINGS as _SAVE_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _SAVE_NAMES,
)
from .tela_first_last_video import (
    NODE_CLASS_MAPPINGS as _FL2V_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _FL2V_NAMES,
)
from .tela_video_duration import (
    NODE_CLASS_MAPPINGS as _DUR_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _DUR_NAMES,
)
from .tela_free_vram import (
    NODE_CLASS_MAPPINGS as _FREE_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _FREE_NAMES,
)
from .tela_lora_loader import (
    NODE_CLASS_MAPPINGS as _LORA_CLASSES,
    NODE_DISPLAY_NAME_MAPPINGS as _LORA_NAMES,
)

#: better_tela nodes: render from a first/last frame, file a finished render
#: away, turn seconds into a legal frame count, a button that frees tela's VRAM,
#: and a ComfyUI-LoRA loader that hands the file to tela.
NODE_CLASS_MAPPINGS = {
    **_SAVE_CLASSES, **_FL2V_CLASSES, **_DUR_CLASSES, **_FREE_CLASSES, **_LORA_CLASSES,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    **_SAVE_NAMES, **_FL2V_NAMES, **_DUR_NAMES, **_FREE_NAMES, **_LORA_NAMES,
}

#: serves web/free_vram.js (the "释放显存" button for BetterTelaFreeVRAM)
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
