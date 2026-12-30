# -*- coding: utf-8 -*-
"""Verify the lookup assistant can start its WebView2 helper from Sest."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="sest_lookup_smoke_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
module.messagebox.showerror = lambda *a, **k: None
module.messagebox.showwarning = lambda *a, **k: None


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def main():
    root = TkinterDnD.Tk()
    app = module.EditorWindowV2(
        root,
        video_path=str(APP / "assets" / "preview_media.mp4"),
        subtitle_path=str(APP / "assets" / "preview_media.srt"),
    )

    def check():
        try:
            wait(root, 300)
            app._select_right_tab(1)
            wait(root, 4500)
            web = getattr(app, "_lookup_web", None)
            host = getattr(app, "_lookup_host", None)
            server = getattr(host, "_server", None) if host is not None else None
            hwnd = int(getattr(web, "hwnd", 0) or 0) if web is not None else 0
            title = body = ""
            if web is not None:
                title = str(web.execute_script("document.title", timeout=5) or "")
                body = str(web.execute_script(
                    "document.body ? document.body.innerText.slice(0, 120) : ''",
                    timeout=5) or "")
            print("SEST_LOOKUP", {
                "started": app._lookup_web_started,
                "error": app._lookup_web_error,
                "web": bool(web),
                "host": bool(host),
                "server": bool(server),
                "hwnd": hwnd,
                "title": title,
                "body": body,
            }, flush=True)
            if app._lookup_web_error or not server or not hwnd:
                raise SystemExit(2)
            if not body or "词典" not in body:
                raise SystemExit(3)

            # The page's "网页 AI" button posts /web-ai; the callback must
            # actually open the standalone Web AI window in this editor.
            import json
            parsed = urlparse(str(host.url))
            token = parse_qs(parsed.query).get("token", [""])[0]
            endpoint = f"{parsed.scheme}://{parsed.netloc}/web-ai?token={token}"
            payload = json.dumps({"text": "Sest lookup integration test"}).encode("utf-8")
            request = Request(
                endpoint, data=payload, method="POST",
                headers={"Content-Type": "application/json"},
            )
            import threading
            request_error = []

            def post_web_ai():
                try:
                    urlopen(request, timeout=5).read()
                except Exception as exc:
                    request_error.append(repr(exc))

            threading.Thread(target=post_web_ai, daemon=True).start()
            wait(root, 3000)
            if request_error:
                raise SystemExit(f"lookup /web-ai request failed: {request_error}")
            ai = getattr(app, "_web_ai_window", None)
            print("SEST_LOOKUP_WEB_AI", bool(ai and getattr(ai, "alive", False)),
                  flush=True)
            if ai is None or not getattr(ai, "alive", False):
                raise SystemExit(4)
            try:
                ai.close()
            except Exception:
                pass
        except Exception:
            traceback.print_exc()
            raise
        finally:
            app.document.dirty = False
            root.after(300, app.close)

    root.after(2200, check)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
