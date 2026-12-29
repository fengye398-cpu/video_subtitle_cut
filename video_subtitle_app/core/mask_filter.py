# -*- coding: utf-8 -*-
"""Shared FFmpeg filter for the MPV hard-subtitle blur mask.

The blur follows the local selection-blur.lua algorithm: full luma+chroma
boxblur, radius capped at 25px, with a small overscan crop so the blur has
surrounding pixels at the mask edge. The app's 1..20 control is retained;
20 maps to the same effective 25px radius as selection-blur.lua.
"""


def _effective_blur(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = 20.0
    n = max(1.0, min(20.0, n))
    return max(1, min(25, int(n * 1.25 + 0.5)))


def build_mask_filter(mask_cfg, safe_chroma=False):
    """Build the crop + boxblur + overlay filter used by the MPV mask.

    ``safe_chroma`` drops the chroma blur; used as a retry for low-resolution
    videos whose chroma plane is too small for the requested boxblur radius.
    """
    if not isinstance(mask_cfg, dict):
        return ''
    try:
        x = max(0.0, min(1.0, float(mask_cfg.get('x', 0)) / 100.0))
        y = max(0.0, min(1.0, float(mask_cfg.get('y', 72)) / 100.0))
        w = max(0.001, min(1.0 - x, float(mask_cfg.get('w', 100)) / 100.0))
        h = max(0.001, min(1.0 - y, float(mask_cfg.get('h', 24)) / 100.0))
    except (TypeError, ValueError):
        return ''
    blur = _effective_blur(mask_cfg.get('blur', 20))
    style = str(mask_cfg.get('style') or 'blur').lower()
    if style == 'frost':
        color = str(mask_cfg.get('color') or '#2B2D31').lower()
        color = color.lstrip('#')
        if color.startswith('0x'):
            color = color[2:]
        if len(color) != 6 or any(c not in '0123456789abcdef' for c in color):
            color = '202020'
        return (
            f"split=2[base][fg];"
            f"[fg]crop=iw*{w:.6f}:ih*{h:.6f}:iw*{x:.6f}:ih*{y:.6f},"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=0x{color}@1:t=fill,"
            f"noise=alls=6:allf=p[panel];"
            f"[base][panel]overlay=W*{x:.6f}:H*{y:.6f}"
        )
    pad = (blur + 1) // 2
    crop_w = f"min(iw-iw*{x:.6f},iw*{w:.6f}+{pad})"
    crop_h = f"min(ih-ih*{y:.6f},ih*{h:.6f}+{pad})"
    blur_part = (
        f"boxblur={blur}:2:0:0" if safe_chroma else f"boxblur={blur}"
    )
    return (
        f"split=2[base][fg];"
        f"[fg]crop='{crop_w}':'{crop_h}':'iw*{x:.6f}':'ih*{y:.6f}',"
        f"{blur_part}[blur];"
        f"[base][blur]overlay=W*{x:.6f}:H*{y:.6f}"
    )
