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

#: better_tela is three nodes: render from a first/last frame, file a finished
#: render away, and turn seconds into a legal frame count.
NODE_CLASS_MAPPINGS = {**_SAVE_CLASSES, **_FL2V_CLASSES, **_DUR_CLASSES}
NODE_DISPLAY_NAME_MAPPINGS = {**_SAVE_NAMES, **_FL2V_NAMES, **_DUR_NAMES}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
