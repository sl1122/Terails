from __future__ import annotations

import argparse
import socket
import threading
import time

import uvicorn


def _find_free_port(preferred: int = 8766) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class DesktopBridge:
    """暴露给前端的原生 Windows 系统对话框桥接 API。"""

    def __init__(self) -> None:
        self._window = None

    def attach(self, window) -> None:
        self._window = window

    def pick_folder(self) -> str:
        if self._window is None:
            return ""
        import webview

        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if result and len(result) > 0:
            return str(result[0])
        return ""


def _start_backend(port: int) -> None:
    uvicorn.run("meridian.server:app", host="127.0.0.1", port=port, log_level="warning")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="meridian", description="Meridian Desktop GIS Studio")
    parser.add_argument("--web-only", action="store_true", help="仅启动本地 HTTP 服务，不拉起桌面窗口")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)

    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}/"

    if args.web_only:
        print(f"Meridian running at {url}")
        uvicorn.run("meridian.server:app", host="127.0.0.1", port=port, reload=False)
        return 0

    t = threading.Thread(target=_start_backend, args=(port,), daemon=True)
    t.start()
    time.sleep(0.8)

    import webview

    bridge = DesktopBridge()
    win = webview.create_window(
        title="Meridian",
        url=url,
        width=1440,
        height=900,
        min_size=(1080, 680),
        js_api=bridge,
        background_color="#111318",
    )
    bridge.attach(win)
    webview.start(debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
