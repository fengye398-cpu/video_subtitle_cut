# -*- coding: utf-8 -*-
"""Shared FFmpeg filter for the MPV hard-subtitle blur mask."""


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
        blur = max(1, min(50, int(float(mask_cfg.get('blur', 20)))))
    except (TypeError, ValueError):
        return ''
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
    blur_part = f"boxblur={blur}:2" if not safe_chroma else f"boxblur={blur}:2:0:0"
    return (
        f"split=2[base][fg];"
        f"[fg]crop=iw*{w:.6f}:ih*{h:.6f}:iw*{x:.6f}:ih*{y:.6f},"
        f"{blur_part}[blur];"
        f"[base][blur]overlay=W*{x:.6f}:H*{y:.6f}"
    )
