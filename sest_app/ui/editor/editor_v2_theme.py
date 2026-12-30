# -*- coding: utf-8 -*-
"""Theme resolution for the experimental editor.

Default policy is ``system`` (Windows AppsUseLightTheme). A future settings
dialog can set ``theme`` to ``light`` or ``dark`` without touching the UI
widgets, because all widget colors are created from the resolved palette.
"""
from __future__ import annotations

import os

THEME_MODES = ("system", "light", "dark")

DARK = {
    "TOPBAR": "#14161a",
    "MENU_BG": "#1c1f25",
    "BG": "#1a1c21",
    "PANEL": "#22252c",
    "PANEL_2": "#2a2e36",
    "BORDER": "#3a404b",
    "TEXT": "#e8ebf1",
    "MUTED": "#9da7b7",
    "ACCENT": "#5aa9ff",
    "ACCENT_2": "#e5b94b",
    "BLUE": "#2f6fde",
    "BLUE_DARK": "#1f4fa8",
    "TREE_SELECT": "#2d4f78",
    "ROW_EVEN": "#24272e",
    "ROW_ODD": "#1f2228",
    "ROW_PLAYING": "#27445c",
    "DANGER": "#ff7b72",
    "MENU_DISABLED": "#6a7382",
    "MENU_BUTTON_BG": "#2a2e36",
    "INPUT_BG": "#262a32",
    "BUTTON_BG": "#2d323b",
    "BUTTON_FG": "#c9e8ff",
    "BUTTON_ACTIVE": "#3d4c5f",
    "TREE_HEAD_BG": "#1b1e24",
    "TREE_HEAD_ACTIVE": "#2a313c",
    "TAB_BG": "#1b1e24",
    "TAB_SELECTED": "#2a3748",
    "SCROLLBAR_BG": "#3a4250",
    "SCALE_TROUGH": "#2a303a",
    "VIDEO_BG": "#0c0e11",
}

# Light palette inspired by the Nosub-style light navigation bar.
LIGHT = {
    "TOPBAR": "#f3f4f6",
    "MENU_BG": "#ffffff",
    "BG": "#f3f4f6",
    "PANEL": "#ffffff",
    "PANEL_2": "#eef1f5",
    "BORDER": "#d6dde7",
    "TEXT": "#1f2937",
    "MUTED": "#667085",
    "ACCENT": "#2563eb",
    "ACCENT_2": "#b45309",
    "BLUE": "#2f6fde",
    "BLUE_DARK": "#1e4fa3",
    "TREE_SELECT": "#2f6fde",
    "ROW_EVEN": "#f7f9fc",
    "ROW_ODD": "#ffffff",
    "ROW_PLAYING": "#e6f0ff",
    "DANGER": "#c62828",
    "MENU_DISABLED": "#98a2b3",
    "MENU_BUTTON_BG": "#eef1f5",
    "INPUT_BG": "#ffffff",
    "BUTTON_BG": "#e8edf4",
    "BUTTON_FG": "#1f2937",
    "BUTTON_ACTIVE": "#d5e2f5",
    "TREE_HEAD_BG": "#e9edf3",
    "TREE_HEAD_ACTIVE": "#dce5ef",
    "TAB_BG": "#eef1f4",
    "TAB_SELECTED": "#ffffff",
    "SCROLLBAR_BG": "#c7ced8",
    "SCALE_TROUGH": "#dde3ea",
    "VIDEO_BG": "#000000",
}

THEMES = {"dark": DARK, "light": LIGHT}


def system_theme() -> str:
    """Return the Windows app light/dark preference; fall back to light."""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
        except Exception:
            pass
    return "light"


def resolve_theme_name(preference: str = "system") -> str:
    """Resolve system/light/dark, with an environment override for tests."""
    override = str(
        os.environ.get("SEST_EDITOR_THEME")
        or os.environ.get("SUBTITLELEARN_EDITOR_THEME", "")).strip().lower()
    if override in ("light", "dark"):
        return override
    preference = str(preference or "system").strip().lower()
    if preference in ("light", "dark"):
        return preference
    return system_theme()


def ui_palette(theme_name: str) -> dict:
    return dict(THEMES.get(str(theme_name), LIGHT))
