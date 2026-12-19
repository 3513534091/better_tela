"""better_tela — turn a clip length in seconds into tela's legal frame count.

tela renders at 24 fps and only accepts frame counts of the form ``17*n + 5``
(5, 22, 39, 56, 73, 90, 107, 124, ...).  Asking for ``seconds`` therefore means
asking for the smallest legal count whose running time is at least that long:
5 s -> 120 raw frames -> 124 legal frames (5.17 s).
"""

from __future__ import annotations

import math

NODE_ID = "TelaVideoDuration"
DISPLAY_NAME = "Video Duration"
NODE_CATEGORY = "better_tela"

#: tela's fixed output frame rate (ffprobe: r_frame_rate 24/1).
FPS = 24
FRAME_STEP = 17
FRAME_OFFSET = 5
MIN_FRAMES = FRAME_OFFSET


def seconds_to_frames(seconds, fps=FPS):
    """Smallest ``17*n+5`` frame count whose duration is >= ``seconds``.

    ``seconds`` must be a positive finite number.  A request shorter than the
    minimum clip (5 frames = 0.21 s) still returns the minimum, 5.
    """
    try:
        s = float(seconds)
    except (TypeError, ValueError):
        raise ValueError(f"{DISPLAY_NAME}: seconds must be a number, got {seconds!r}")
    if not math.isfinite(s) or s <= 0:
        raise ValueError(f"{DISPLAY_NAME}: seconds must be a positive number, got {seconds!r}")

    # tiny epsilon so 124/24 * 24 doesn't ceil to 125 by float dust
    need = int(math.ceil(s * float(fps) - 1e-9))
    if need <= MIN_FRAMES:
        return MIN_FRAMES
    n = int(math.ceil((need - FRAME_OFFSET) / FRAME_STEP))
    return FRAME_OFFSET + FRAME_STEP * n


def frames_to_seconds(frames, fps=FPS):
    """Actual running time of a legal frame count (handy for tests / tooltips)."""
    return float(frames) / float(fps)


def legal_frame_counts(limit=64):
    """The frames tela will accept: 5, 22, 39, ..."""
    return [FRAME_OFFSET + FRAME_STEP * n for n in range(limit)]


def _build_v3_node():
    from comfy_api.latest import io

    class TelaVideoDuration(io.ComfyNode):
        @classmethod
        def define_schema(cls):
            return io.Schema(
                node_id=NODE_ID,
                display_name=DISPLAY_NAME,
                category=NODE_CATEGORY,
                description=(
                    "Turns a length in seconds into the frame count for the frames input "
                    "of the first/last-frame node. tela runs at 24 fps and only accepts "
                    "17*n+5 frames (5, 22, 39, 56, 73, 90, 107, 124, ...), so this rounds "
                    "up to the smallest legal count that covers the requested duration."
                ),
                inputs=[
                    io.Float.Input("seconds", default=5.0, min=0.1, max=120.0, step=0.1,
                                   tooltip="Requested clip length in seconds. tela renders at 24 fps."),
                ],
                outputs=[io.Int.Output(
                    "frames", display_name="frames",
                    tooltip="Legal tela frame count (17*n+5), at least as long as the requested seconds.",
                )],
            )

        @classmethod
        def execute(cls, seconds=5.0):
            return io.NodeOutput(seconds_to_frames(seconds))

    return TelaVideoDuration


class TelaVideoDurationLegacy:
    """Fallback for older ComfyUI builds without comfy_api.latest."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "seconds": ("FLOAT", {"default": 5.0, "min": 0.1, "max": 120.0, "step": 0.1}),
            }
        }

    RETURN_TYPES = ("INT",)
    RETURN_NAMES = ("frames",)
    FUNCTION = "convert"
    CATEGORY = NODE_CATEGORY

    def convert(self, seconds=5.0):
        return (seconds_to_frames(seconds),)


def _load_node_class():
    try:
        return _build_v3_node()
    except Exception:  # pragma: no cover
        return TelaVideoDurationLegacy


NODE_CLASS_MAPPINGS = {NODE_ID: _load_node_class()}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "seconds_to_frames",
    "frames_to_seconds",
    "legal_frame_counts",
    "TelaVideoDurationLegacy",
]
