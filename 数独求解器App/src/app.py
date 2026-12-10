# -*- coding: utf-8 -*-
"""
数独求解器 · 可直接运行的 exe 入口
==================================
1) 在 127.0.0.1 随机端口启动本地 HTTP 服务（server.py）；
2) 用系统 Edge / Chrome 的 --app 独立窗口打开界面（无地址栏，形似原生小游戏）；
3) 前端每 4 秒发送心跳；窗口关闭、心跳停止后自动退出，无需手动关控制台。

说明：程序为单文件 exe，内嵌全部网页资源、数字模板与实验报告；
所有求解、实验与图片识别均在本机离线完成，不访问外网。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser


def _fix_stdio() -> None:
    """PyInstaller --windowed 时 sys.stdout/stderr 可能为 None，重定向避免任何 print 崩溃。"""
    class _Null:
        def write(self, *args): pass
        def flush(self): pass
        def isatty(self): return False
    if sys.stdout is None:
        sys.stdout = _Null()  # type: ignore
    if sys.stderr is None:
        sys.stderr = _Null()  # type: ignore


_fix_stdio()

import server  # noqa: E402  （必须在 _fix_stdio 之后导入）


def find_browser() -> str:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    ]
    for p in candidates:
        p = os.path.expandvars(p)
        if os.path.isfile(p):
            return p
    for name in ("msedge", "chrome", "chromium", "msedge.exe", "chrome.exe"):
        p = shutil.which(name)
        if p:
            return p
    return ""


def launch(browser: str, url: str) -> None:
    if not browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return
    args = [
        browser,
        "--app=" + url,
        "--window-size=1480,980",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=msEdgeSplitScreen",
    ]
    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         close_fds=True)
    except Exception:
        try:
            webbrowser.open(url)
        except Exception:
            pass


def main() -> int:
    httpd, port = server.make_server("127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/" % port

    # 自动化测试辅助：仅在设置环境变量时生效，普通双击运行完全不受影响
    port_file = os.environ.get("SUDOKU_PORT_FILE")
    if port_file:
        try:
            with open(port_file, "w", encoding="utf-8") as f:
                f.write(str(port))
        except Exception:
            pass
    if not os.environ.get("SUDOKU_NO_BROWSER"):
        launch(find_browser(), url)

    launch_time = time.time()
    try:
        while True:
            time.sleep(1)
            now = time.time()
            if server.PING_COUNT == 0:
                # 页面从未连上：给浏览器充足启动时间（45s）后放弃
                if now - launch_time > 45:
                    break
            else:
                # 心跳停止 15s（窗口已关闭）后自动退出
                if now - server.LAST_PING > 15:
                    break
    except KeyboardInterrupt:
        pass
    finally:
        try:
            httpd.shutdown()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
