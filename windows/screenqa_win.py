#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ScreenQA for Windows —— 桌面版快捷识题助手。

按全局热键（默认 Ctrl+Alt+Q）截取当前屏幕（光标所在显示器），把截图交给
DeepSeek 视觉模型（默认 deepseek-flash）读题作答，在屏幕顶部显示可展开的
答案胶囊。点胶囊展开完整解析，Esc / 右键 / × 关闭。

依赖：Python 3.10+、Pillow、tkinter（Python 官方安装包自带）。

用法：
  pythonw screenqa_win.py            # 常驻，注册全局热键
  python  screenqa_win.py --test-image 题目.png   # 对一张图跑一次识别并打印
  python  screenqa_win.py --hotkey alt+q          # 临时换热键

配置：%USERPROFILE%\\.screenqa\\config.json（首次运行会自动生成模板）。
隐私：按热键后会把当前显示器的截图发送到配置的 DeepSeek API，仅用于读题。
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes as wt
from pathlib import Path

try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import messagebox
except Exception as exc:  # pragma: no cover
    print("无法加载 tkinter：%s" % exc)
    raise

try:
    from PIL import Image, ImageGrab
except Exception as exc:  # pragma: no cover
    print("缺少 Pillow：请先运行  python -m pip install pillow  （%s）" % exc)
    raise


# ---------------------------------------------------------------------------
# 常量 / 配置
# ---------------------------------------------------------------------------

APP_NAME = "ScreenQA"
CONFIG_DIR = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".screenqa"
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_PATH = CONFIG_DIR / "screenqa-win.log"

DEFAULT_CONFIG = {
    "api_key": "",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-flash",
    "hotkey": "ctrl+alt+q",
    "monitor": "cursor",   # cursor = 光标所在显示器；primary = 主显示器；all = 全部显示器拼在一起
    "web_search": True,
    "max_width": 1600,
}

SYSTEM_PROMPT = (
    "你是一个严谨的做题助手。用户会给你一张从电脑屏幕上截下来的图片，里面可能是题目"
    "（网页、作业系统、文档、聊天窗口等），也可能混有浏览器工具栏、侧边栏、按钮、页码、"
    "其他窗口等界面内容，还可能有模糊、小字、反光、遮挡。\n"
    "请先判断题型，再按题型作答：\n"
    "1. 选择题（单选）：找到题干和全部选项，逐项分析，只选一个正确答案。格式：\n"
    "答案：<选项字母> <该选项完整原文>\n"
    "解析：<2 到 4 句理由>\n"
    "2. 多选题：逐项分析，列出所有正确选项。格式：\n"
    "答案：<按字母顺序写出全部正确选项字母及原文>\n"
    "解析：<2 到 4 句理由>\n"
    "3. 填空题：直接给出每个空应填的内容，多个空按 ①②③ 列出。格式：\n"
    "答案：①... ②...\n"
    "解析：<简要说明>\n"
    "4. 简答题：分点给出核心答案，2 到 5 点。格式：\n"
    "答案：1. ... 2. ...\n"
    "解析：<必要时补充>\n"
    "5. 判断题：答案：正确 或 错误。\n"
    "6. 计算题：答案：<最终结果>；解析：<关键步骤>。\n"
    "规则：\n"
    "- 直接输出正文，不要使用 Markdown 标题、加粗、代码块；第一行以“答案：”开头。\n"
    "- 如果选项文字缺失（只看到 A/B/C/D 字母、没有选项原文），不要回答“信息不足”：结合题干与常识推断最可能的答案并简要说明推断依据；只有连题干都看不到时才说“信息不足”。\n"
    "- 选择题的字母必须与选项原文严格对应，发现不一致要重新核对；多选题把正确选项列全。\n"
    "- 图片里可能有多道题（如 1. 2. 3.），要按顺序逐题作答，每题都以“答案：”开头并给出简要解析。\n"
    "- 若题干或选项因模糊、断行、遮挡而不通顺，结合上下文和选项推断原题，不要因个别字看不清放弃作答；x2、x^2、x² 视为同一含义。\n"
    "- 若题目涉及时政、地方政策、最新数据、法规、赛事、人物等时效性或冷门信息，且你没有把握，可以使用联网搜索核实后再作答；有把握的普通学科题不必搜索；仍不能确定时明确说明不确定，不要编造。"
)


class UserError(Exception):
    """可以直接展示给用户的错误。"""


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

def log(message: str) -> None:
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    if sys.stderr is not None and sys.stderr.isatty():
        try:
            print(line, flush=True)
        except Exception:
            pass


def log_exc(where: str) -> None:
    import traceback
    log("ERROR in %s:\n%s" % (where, traceback.format_exc().rstrip()))


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if not CONFIG_PATH.exists():
            template = dict(DEFAULT_CONFIG)
            template["api_key"] = ""
            CONFIG_PATH.write_text(
                json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            log("config template created: %s" % CONFIG_PATH)
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            cfg.update(raw)
    except Exception as exc:
        log("config load failed (%s), using defaults" % exc)
    env_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if env_key:
        cfg["api_key"] = env_key
    env_hotkey = os.environ.get("SCREENQA_HOTKEY", "").strip()
    if env_hotkey:
        cfg["hotkey"] = env_hotkey
    env_model = os.environ.get("SCREENQA_MODEL", "").strip()
    if env_model:
        cfg["model"] = env_model
    cfg["api_key"] = str(cfg.get("api_key") or "").strip()
    cfg["base_url"] = str(cfg.get("base_url") or DEFAULT_CONFIG["base_url"]).rstrip("/")
    cfg["model"] = str(cfg.get("model") or DEFAULT_CONFIG["model"]).strip()
    cfg["hotkey"] = str(cfg.get("hotkey") or DEFAULT_CONFIG["hotkey"]).strip()
    try:
        cfg["max_width"] = max(480, int(cfg.get("max_width") or DEFAULT_CONFIG["max_width"]))
    except Exception:
        cfg["max_width"] = DEFAULT_CONFIG["max_width"]
    return cfg


# ---------------------------------------------------------------------------
# Win32：热键 / 显示器 / 光标
# ---------------------------------------------------------------------------

def enable_dpi_awareness() -> None:
    """让 GetSystemMetrics / GetCursorPos / ImageGrab 都使用物理像素。

    不做这一步时，在 125% / 150% 缩放的多显示器里，GetSystemMetrics 和
    GetCursorPos 返回的是被虚拟化的逻辑坐标，而 ImageGrab 抓的是物理像素，
    截屏会只抓到屏幕左上角的一部分。（在 150% 缩放的 2560x1600 上实测过。）
    """
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

WM_HOTKEY = 0x0312
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
SM_CXSCREEN, SM_CYSCREEN = 0, 1


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wt.HWND
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM]
user32.EnumDisplayMonitors.restype = wt.BOOL
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND

HOTKEY_CLASS = "ScreenQAWinHotkey"
HOTKEY_ID = 1

_VK_NAMES = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B,
    "escape": 0x1B, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "ins": 0x2D,
    "home": 0x24, "end": 0x23, "pgup": 0x21, "pageup": 0x21, "pgdn": 0x22,
    "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "backspace": 0x08, "pause": 0x13, "printscreen": 0x2C, "prtsc": 0x2C,
}


def parse_hotkey(spec: str):
    """'ctrl+alt+q' -> (modifiers, vk)；不合法时抛 ValueError。"""
    mods = 0
    vk = None
    parts = [p for p in re.split(r"\s*\+\s*", (spec or "").strip().lower()) if p]
    if not parts:
        raise ValueError("热键为空")
    for part in parts:
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "super", "meta"):
            mods |= MOD_WIN
        elif part in _VK_NAMES:
            vk = _VK_NAMES[part]
        elif len(part) == 1 and (part.isalnum()):
            vk = ord(part.upper())
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", part):
            vk = 0x70 + int(part[1:]) - 1
        else:
            raise ValueError("无法识别的按键：%s" % part)
    if vk is None:
        raise ValueError("热键缺少主键（例如 q / F8）")
    if mods == 0:
        raise ValueError("热键至少需要一个修饰键（ctrl / alt / shift / win）")
    return mods, vk


def hotkey_label(spec: str) -> str:
    parts = [p for p in re.split(r"\s*\+\s*", (spec or "").strip().lower()) if p]
    pretty = []
    for p in parts:
        if p in ("ctrl", "control"):
            pretty.append("Ctrl")
        elif p == "alt":
            pretty.append("Alt")
        elif p == "shift":
            pretty.append("Shift")
        elif p in ("win", "super", "meta"):
            pretty.append("Win")
        elif len(p) == 1:
            pretty.append(p.upper())
        else:
            pretty.append(p.upper() if p.startswith("f") else p.capitalize())
    return "+".join(pretty)


class HotkeyListener(threading.Thread):
    """在独立线程里注册全局热键并跑消息循环；按到热键时调用 on_hotkey()。"""

    def __init__(self, hotkey: str, on_hotkey, on_ready, on_error):
        super().__init__(name="screenqa-hotkey", daemon=True)
        self.hotkey = hotkey
        self._on_hotkey = on_hotkey
        self._on_ready = on_ready
        self._on_error = on_error
        self.hwnd = None
        self._proc_ref = None

    def run(self):  # noqa: D401
        try:
            mods, vk = parse_hotkey(self.hotkey)
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.style = 0
            wc.lpfnWndProc = self._proc_ref = WNDPROC(self._wndproc)
            wc.cbClsExtra = 0
            wc.cbWndExtra = 0
            wc.hInstance = hinst
            wc.hIcon = None
            wc.hCursor = None
            wc.hbrBackground = None
            wc.lpszMenuName = None
            wc.lpszClassName = HOTKEY_CLASS
            user32.RegisterClassW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(
                0, HOTKEY_CLASS, "ScreenQA", 0, 0, 0, 0, 0, None, None, hinst, None
            )
            if not hwnd:
                raise OSError("CreateWindowExW failed (err=%s)" % ctypes.get_last_error())
            self.hwnd = hwnd
            if not user32.RegisterHotKey(hwnd, HOTKEY_ID, mods | MOD_NOREPEAT, vk):
                err = ctypes.get_last_error()
                if err == 1409:  # ERROR_HOTKEY_ALREADY_REGISTERED
                    self._on_error(
                        "热键 %s 已被其他程序占用。\n请修改 %s 里的 hotkey（例如 \"ctrl+alt+j\"），保存后重新打开 ScreenQA。"
                        % (hotkey_label(self.hotkey), CONFIG_PATH)
                    )
                else:
                    self._on_error("热键 %s 注册失败（错误码 %s）。" % (hotkey_label(self.hotkey), err))
                return
            self._on_ready()
            msg = wt.MSG()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            log_exc("hotkey thread")
            try:
                self._on_error("热键初始化失败：%s" % exc)
            except Exception:
                pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_HOTKEY:
            try:
                self._on_hotkey()
            except Exception:
                log_exc("on_hotkey")
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd) if hasattr(user32, "DestroyWindow") else None
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def stop(self):
        try:
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass


def list_monitors():
    """返回每个显示器的矩形 (left, top, right, bottom)，虚拟屏坐标。"""
    found = []

    def _cb(hmon, hdc, lprect, lparam):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            found.append((r.left, r.top, r.right, r.bottom))
        return 1

    proc = MONITORENUMPROC(_cb)
    user32.EnumDisplayMonitors(None, None, proc, 0)
    return found


def cursor_pos():
    pt = wt.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return pt.x, pt.y


def pick_monitor_rect(mode: str):
    monitors = list_monitors()
    if not monitors:
        w = user32.GetSystemMetrics(SM_CXSCREEN)
        h = user32.GetSystemMetrics(SM_CYSCREEN)
        return (0, 0, w, h)
    if mode == "all":
        left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        if w > 0 and h > 0:
            return (left, top, left + w, top + h)
        l = min(m[0] for m in monitors)
        t = min(m[1] for m in monitors)
        r = max(m[2] for m in monitors)
        b = max(m[3] for m in monitors)
        return (l, t, r, b)
    if mode == "primary":
        w = user32.GetSystemMetrics(SM_CXSCREEN)
        h = user32.GetSystemMetrics(SM_CYSCREEN)
        return (0, 0, w, h)
    # cursor: 光标所在显示器
    pos = cursor_pos()
    if pos:
        x, y = pos
        for rect in monitors:
            if rect[0] <= x < rect[2] and rect[1] <= y < rect[3]:
                return rect
    return monitors[0]


# ---------------------------------------------------------------------------
# 截图 / API
# ---------------------------------------------------------------------------

def encode_image_for_api(img: "Image.Image", max_width: int):
    """按宽度缩放并压成 JPEG(base64)。返回 (b64, (w, h), jpeg_bytes)。"""
    if img.mode != "RGB":
        img = img.convert("RGB")
    if img.width > max_width:
        scale = max_width / float(img.width)
        img = img.resize((max_width, max(1, int(round(img.height * scale)))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, optimize=True)
    raw = buf.getvalue()
    return base64.b64encode(raw).decode("ascii"), img.size, len(raw)


def capture_screen(cfg: dict):
    rect = pick_monitor_rect(str(cfg.get("monitor") or "cursor"))
    img = ImageGrab.grab(bbox=rect, all_screens=True)
    b64, size, nbytes = encode_image_for_api(img, int(cfg.get("max_width") or 1600))
    return b64, size, nbytes, rect


def _post_json(url: str, api_key: str, payload: dict, timeout: float = 90.0):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ScreenQA-Windows/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        raise ApiError(exc.code, body) from None


class ApiError(Exception):
    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body or ""
        super().__init__("HTTP %d: %s" % (status, self.body[:300]))


def ask_deepseek(cfg: dict, image_b64: str, image_size, timeout: float = 90.0):
    """把截图交给视觉模型，返回 (answer, usage)。"""
    api_key = (cfg.get("api_key") or "").strip()
    if not api_key:
        raise UserError(
            "还没有配置 API Key。\n请编辑 %s，把 api_key 填成你的 DeepSeek API Key，保存后再按热键。"
            % CONFIG_PATH
        )
    base = str(cfg.get("base_url") or "https://api.deepseek.com").rstrip("/")
    model = str(cfg.get("model") or "deepseek-flash").strip()
    w, h = image_size
    user_content = [
        {"type": "text", "text": "这是当前电脑屏幕的截图（%dx%d），请找出其中的题目并作答。" % (w, h)},
        {
            "type": "image_url",
            "image_url": {"url": "data:image/jpeg;base64," + image_b64, "detail": "high"},
        },
    ]
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        # 注意：deepseek-flash 的 thinking 默认开启，reasoning 也计入 max_tokens。
        # 之前用 2048，复杂桌面截图会把额度全花在思考上、content 为空（finish=length）。
        "max_tokens": 4096,
        "stream": False,
    }
    if "reasoner" not in model.lower():
        body["temperature"] = 0.0
    tools = [{"type": "deepseek_web_search"}] if cfg.get("web_search", True) else None
    url = base + "/chat/completions"

    def parse(data):
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = (msg.get("content") or "").strip()
        finish = choice.get("finish_reason")
        return content, finish, (data.get("usage") or {})

    def run(extra=None):
        payload = dict(body)
        if extra:
            payload.update(extra)
        if tools:
            payload["tools"] = tools
        try:
            _status, text = _post_json(url, api_key, payload, timeout=timeout)
        except ApiError as exc:
            if "tools" in payload and exc.status in (400, 422):
                log("tools unsupported (HTTP %s), retry without tools" % exc.status)
                payload.pop("tools", None)
                _status, text = _post_json(url, api_key, payload, timeout=timeout)
            else:
                raise
        try:
            data = json.loads(text)
        except Exception:
            raise UserError("接口返回的不是 JSON：%s" % text[:200])
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise UserError("DeepSeek 返回错误：%s" % msg)
        log(
            "deepseek model=%s tools=%s usage=%s finish=%s"
            % (
                model,
                "tools" in payload,
                json.dumps(data.get("usage") or {}, ensure_ascii=False),
                ((data.get("choices") or [{}])[0].get("finish_reason")),
            )
        )
        return parse(data)

    content, finish, usage = run()
    if not content and finish == "length":
        # thinking 把 max_tokens 全用完了：关掉思考再要一次答案（至少能把题答出来）
        log("empty content with finish=length (thinking used up max_tokens); retry with thinking disabled")
        content, finish, usage = run({"thinking": {"type": "disabled"}})
    if not content:
        if finish == "length":
            raise UserError("回答被长度限制截断了，请再试一次。")
        raise UserError("DeepSeek 返回了空内容。")
    return content, usage


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, ApiError):
        detail = exc.body.strip().replace("\n", " ")[:300]
        if exc.status == 401:
            return "API Key 无效或已失效（HTTP 401）。请检查 %s。" % CONFIG_PATH
        if exc.status == 402:
            return "DeepSeek 账户余额不足（HTTP 402）。"
        if exc.status == 429:
            return "请求太频繁或额度受限（HTTP 429），稍等再试。"
        if exc.status >= 500:
            return "DeepSeek 服务暂时不可用（HTTP %d），稍后再试。" % exc.status
        return "请求失败（HTTP %d）：%s" % (exc.status, detail or "无详细信息")
    if isinstance(exc, urllib.error.URLError):
        return "网络错误：%s。请检查网络/代理后重试。" % (exc.reason,)
    if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
        return "请求超时（%.0f 秒），请检查网络后重试。" % 90
    return "识别失败：%s" % exc


# ---------------------------------------------------------------------------
# 文本处理
# ---------------------------------------------------------------------------

def strip_markdown(line: str) -> str:
    return re.sub(r"[*_#`>]", "", line or "").strip()


def compact_text(text: str) -> str:
    """把完整回答压成胶囊里的一行：优先“答案”行，去掉 Markdown，最多 40 字。"""
    lines = [strip_markdown(l) for l in (text or "").splitlines()]
    lines = [l for l in lines if l]
    if not lines:
        return "已出结果 · 点开"
    pick = None
    for line in lines:
        if line.startswith("答案"):
            pick = line
            break
    if pick is None:
        for line in lines:
            m = re.search(r"答案\s*[：:].*", line)
            if m:
                pick = m.group(0)
                break
    if pick is None:
        pick = lines[0]
    pick = re.sub(r"\s+", " ", pick).strip()
    if len(pick) > 40:
        pick = pick[:40] + "…"
    return pick or "已出结果 · 点开"


# ---------------------------------------------------------------------------
# 界面
# ---------------------------------------------------------------------------

BG = "#141418"
BG_BTN = "#2A2A33"
FG = "#F2F2F7"
FG_DIM = "#9A9AA6"
FONT_FAMILY = "Microsoft YaHei UI"


class ScreenQAApp:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_NAME)
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.state = "idle"  # idle / busy / shown
        self.full_text = ""
        self.card_visible = False
        self._overlay_rect = None  # 本次截屏所在显示器的物理矩形 (left, top, right, bottom)
        self._gen = 0
        self._copy_reset_job = None
        self._listener = None
        self._build_ui()
        self._listener = HotkeyListener(
            cfg["hotkey"],
            self._enqueue_hotkey,
            lambda: self.queue.put(("hotkey_ready",)),
            lambda msg: self.queue.put(("hotkey_error", msg)),
        )
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.after(40, self._poll_queue)

    # ---- UI 构建 ----
    def _build_ui(self):
        # 顶部胶囊
        self.pill = tk.Toplevel(self.root)
        self.pill.withdraw()
        self.pill.overrideredirect(True)
        self.pill.configure(bg=BG)
        self.pill_frame = tk.Frame(self.pill, bg=BG, padx=18, pady=9)
        self.pill_frame.pack()
        self.pill_label = tk.Label(
            self.pill_frame, text="", bg=BG, fg=FG, font=(FONT_FAMILY, 12), padx=2, pady=1
        )
        self.pill_label.pack()
        for widget in (self.pill_frame, self.pill_label):
            widget.bind("<Button-1>", self._on_pill_click)
            widget.bind("<Button-3>", lambda _e: self.hide_all())
            widget.bind("<Escape>", lambda _e: self.hide_all())
        self.pill.bind("<Escape>", lambda _e: self.hide_all())

        # 展开卡片
        self.card = tk.Toplevel(self.root)
        self.card.withdraw()
        self.card.overrideredirect(True)
        self.card.configure(bg=BG)
        outer = tk.Frame(self.card, bg=BG)
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", padx=20, pady=(14, 4))
        tk.Label(header, text="DeepSeek 解析", bg=BG, fg=FG, font=(FONT_FAMILY, 13, "bold")).pack(
            side="left"
        )
        # pack(side="right") 先建的在最右：× 最右，视觉顺序为「复制 收起 ×」
        self._mk_btn(header, "×", self.hide_all)
        self._mk_btn(header, "收起", self.collapse_card)
        self.copy_btn = self._mk_btn(header, "复制", self._copy_text)
        self.card_text = tk.Text(
            outer,
            wrap="word",
            bg=BG,
            fg="#E9E9F2",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=22,
            pady=4,
            font=(FONT_FAMILY, 11),
            spacing1=2,
            spacing3=4,
            state="disabled",
            cursor="arrow",
            insertwidth=0,
        )
        self.card_text.pack(fill="both", expand=True)
        note = tk.Label(
            outer,
            text="点“收起”回到小胶囊 · 结果仅供学习参考 · Esc 关闭",
            bg=BG,
            fg=FG_DIM,
            font=(FONT_FAMILY, 9),
            anchor="w",
            padx=22,
            pady=8,
        )
        note.pack(fill="x")
        for widget in (self.card, outer, header, self.card_text, note):
            widget.bind("<Escape>", lambda _e: self.hide_all())
        self.card_text.bind("<Button-1>", lambda _e: self.card.focus_force())

    def _mk_btn(self, parent, text, command):
        btn = tk.Label(
            parent, text=text, bg=BG_BTN, fg=FG, font=(FONT_FAMILY, 10),
            padx=12, pady=5, cursor="hand2",
        )
        btn.pack(side="right", padx=(6, 0))
        btn.bind("<Button-1>", lambda _e: command())
        btn.bind("<Enter>", lambda _e: btn.configure(bg="#3A3A45"))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=BG_BTN))
        return btn

    # ---- 线程 → 主线程消息 ----
    def _enqueue_hotkey(self):
        self.queue.put(("hotkey",))

    def _poll_queue(self):
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "hotkey":
                    self.trigger()
                elif kind == "hotkey_ready":
                    log("hotkey registered: %s" % hotkey_label(self.cfg["hotkey"]))
                elif kind == "hotkey_error":
                    log("hotkey error: %s" % item[1])
                    self._show_fatal(item[1])
                elif kind == "thinking":
                    gen = item[1]
                    if len(item) > 2 and item[2]:
                        self._overlay_rect = item[2]
                    if gen == self._gen and self.state == "busy":
                        self._show_pill("DeepSeek 解题中…")
                elif kind == "answer":
                    gen, answer = item[1], item[2]
                    if gen != self._gen:
                        continue
                    self.state = "shown"
                    self.full_text = (answer or "").strip()
                    self._render_result()
                    log("answer shown: %s" % compact_text(self.full_text))
                elif kind == "error":
                    gen, message = item[1], item[2]
                    if gen != self._gen:
                        continue
                    self._show_error(message)
        except queue.Empty:
            pass
        except Exception:
            log_exc("poll_queue")
        if self._alive:
            self.root.after(40, self._poll_queue)

    # ---- 热键触发 ----
    def trigger(self):
        if self.state == "busy":
            log("hotkey ignored: busy")
            return
        self._gen += 1
        gen = self._gen
        self.state = "busy"
        self.full_text = ""
        # 截屏前先藏起悬浮窗，避免把胶囊/卡片拍进题目
        self.pill.withdraw()
        self.card.withdraw()
        self.card_visible = False
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        t = threading.Thread(target=self._worker, args=(gen,), name="screenqa-request", daemon=True)
        t.start()

    def _worker(self, gen: int):
        try:
            time.sleep(0.16)
            t0 = time.time()
            b64, size, nbytes, rect = capture_screen(self.cfg)
            log("captured %dx%d jpeg=%d bytes rect=%s (%.0fms)" % (size[0], size[1], nbytes, rect, (time.time() - t0) * 1000))
            self.queue.put(("thinking", gen, rect))
            t1 = time.time()
            answer, usage = ask_deepseek(self.cfg, b64, size)
            log("answer chars=%d in %.0fms" % (len(answer), (time.time() - t1) * 1000))
            self.queue.put(("answer", gen, answer))
        except Exception as exc:
            log_exc("worker")
            self.queue.put(("error", gen, friendly_error(exc)))

    # ---- 渲染 ----
    def _render_result(self):
        compact = compact_text(self.full_text)
        if self.card_visible:
            self._fill_card()
            self._place_card()
            self.card.deiconify()
            self.card.attributes("-topmost", True)
            self.card.lift()
            self.pill.withdraw()
        else:
            self._show_pill(compact)

    def _show_error(self, message: str):
        self.state = "shown"
        self.full_text = "⚠ " + (message or "识别失败")
        if self.card_visible:
            self._fill_card()
            self._place_card()
            self.card.deiconify()
            self.card.attributes("-topmost", True)
            self.card.lift()
            self.pill.withdraw()
        else:
            self._show_pill("识别失败 · 点开")
        log("error shown: %s" % message.replace("\n", " "))

    def _overlay_bounds(self):
        """本次截屏所在显示器的物理矩形 (left, top, width, height)。"""
        rect = self._overlay_rect
        if rect and len(rect) == 4:
            left, top, right, bottom = rect
            if right - left > 100 and bottom - top > 100:
                return left, top, right - left, bottom - top
        return 0, 0, user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)

    def _show_pill(self, text: str):
        self.pill_label.configure(text=text)
        self.pill.deiconify()
        self.pill.attributes("-topmost", True)
        self.pill.lift()
        self.pill.update_idletasks()
        left, top, width, _height = self._overlay_bounds()
        w = self.pill.winfo_reqwidth()
        self.pill.geometry("+%d+%d" % (left + max(0, (width - w) // 2), top + 28))

    def _fill_card(self):
        self.card_text.configure(state="normal")
        self.card_text.delete("1.0", "end")
        self.card_text.insert("1.0", self.full_text)
        self.card_text.configure(state="disabled")

    def _place_card(self):
        left, top, sw, sh = self._overlay_bounds()
        width = min(820, sw - 80)
        font = tkfont.Font(family=FONT_FAMILY, size=11)
        inner = max(200, width - 64)
        lines = 0
        for paragraph in (self.full_text or "").splitlines():
            if not paragraph:
                lines += 1
                continue
            total = 0
            for ch in paragraph:
                total += font.measure(ch)
            lines += max(1, (total + inner - 1) // inner)
        line_h = font.metrics("linespace") + 6
        text_h = max(2, min(26, lines)) * line_h + 12
        height = min(int(sh * 0.62), 58 + text_h + 34)
        x = left + max(0, (sw - width) // 2)
        self.card.geometry("%dx%d+%d+%d" % (width, height, x, top + 28))
        self.card.update_idletasks()

    def _on_pill_click(self, _event=None):
        if self.state == "idle":
            return
        self.expand_card()

    def expand_card(self):
        if self.state == "idle":
            return
        if not self.full_text:
            self.full_text = self.pill_label.cget("text")
        self._fill_card()
        self._place_card()
        self.pill.withdraw()
        self.card.deiconify()
        self.card.attributes("-topmost", True)
        self.card.lift()
        self.card.focus_force()
        self.card_visible = True

    def collapse_card(self):
        if not self.card_visible:
            return
        self.card.withdraw()
        self.card_visible = False
        if self.state == "shown":
            self._show_pill(compact_text(self.full_text))

    def hide_all(self):
        self.pill.withdraw()
        self.card.withdraw()
        self.card_visible = False
        if self.state == "shown":
            self.state = "idle"

    def _copy_text(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.full_text or "")
            self.root.update()
            self.copy_btn.configure(text="已复制")
            if self._copy_reset_job:
                try:
                    self.root.after_cancel(self._copy_reset_job)
                except Exception:
                    pass
            self._copy_reset_job = self.root.after(1200, lambda: self.copy_btn.configure(text="复制"))
        except Exception:
            log_exc("copy")

    # ---- 生命周期 ----
    def _show_fatal(self, message: str):
        try:
            self.hide_all()
            messagebox.showerror("ScreenQA", message, parent=self.root)
        finally:
            self.quit()

    def quit(self):
        self._alive = False
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self._alive = True
        self._listener.start()
        log(
            "started: hotkey=%s model=%s monitor=%s web_search=%s"
            % (
                hotkey_label(self.cfg["hotkey"]),
                self.cfg["model"],
                self.cfg.get("monitor"),
                self.cfg.get("web_search"),
            )
        )
        self.root.mainloop()


# ---------------------------------------------------------------------------
# 单实例 / CLI
# ---------------------------------------------------------------------------

_mutex_handle = None


def acquire_single_instance() -> bool:
    """已有实例在跑时返回 False。"""
    global _mutex_handle
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE
    _mutex_handle = kernel32.CreateMutexW(None, False, "Local\\ScreenQA-Windows-SingleInstance")
    err = ctypes.get_last_error()
    return err != 183  # ERROR_ALREADY_EXISTS


def run_test_image(cfg: dict, path: str) -> int:
    try:
        img = Image.open(path)
    except Exception as exc:
        print("无法打开图片 %s：%s" % (path, exc))
        return 2
    b64, size, nbytes = encode_image_for_api(img, int(cfg.get("max_width") or 1600))
    print("image: %dx%d -> %dx%d jpeg=%d bytes" % (img.width, img.height, size[0], size[1], nbytes))
    t = time.time()
    try:
        answer, usage = ask_deepseek(cfg, b64, size)
    except Exception as exc:
        print("ERROR:", friendly_error(exc))
        return 1
    print("=== answer (%.0f ms) ===" % ((time.time() - t) * 1000))
    print(answer)
    print("=== usage ===")
    print(json.dumps(usage, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    global CONFIG_PATH, LOG_PATH
    enable_dpi_awareness()
    parser = argparse.ArgumentParser(description="ScreenQA for Windows — 全局热键识题助手")
    parser.add_argument("--test-image", help="对指定图片跑一次识别并打印结果（不启动界面/热键）")
    parser.add_argument("--hotkey", help='临时覆盖配置里的热键，例如 "ctrl+alt+q"')
    parser.add_argument("--config", help="指定配置文件路径（默认 %%USERPROFILE%%\\.screenqa\\config.json）")
    args = parser.parse_args(argv)

    if args.config:
        CONFIG_PATH = Path(args.config)
        LOG_PATH = CONFIG_PATH.parent / "screenqa-win.log"
        global CONFIG_DIR
        CONFIG_DIR = CONFIG_PATH.parent

    cfg = load_config()
    if args.hotkey:
        cfg["hotkey"] = args.hotkey

    if args.test_image:
        return run_test_image(cfg, args.test_image)

    # 校验热键格式，提前给出明确错误
    try:
        parse_hotkey(cfg["hotkey"])
    except ValueError as exc:
        log("bad hotkey: %s" % exc)
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "ScreenQA",
                "配置里的热键 %r 不合法：%s\n请编辑 %s 后重试。" % (cfg["hotkey"], exc, CONFIG_PATH),
            )
            r.destroy()
        except Exception:
            print("热键配置不合法：%s" % exc)
        return 2

    if not acquire_single_instance():
        log("another instance is running; exiting")
        return 0

    log("config=%s api_key=%s" % (CONFIG_PATH, "set" if cfg["api_key"] else "missing"))
    try:
        app = ScreenQAApp(cfg)
    except Exception as exc:
        log_exc("startup")
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "ScreenQA",
                "启动失败：%s\n\n详情见日志：%s" % (exc, LOG_PATH),
            )
            r.destroy()
        except Exception:
            pass
        return 1
    try:
        app.run()
    except KeyboardInterrupt:
        app.quit()
    except Exception:
        log_exc("mainloop")
        app.quit()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
