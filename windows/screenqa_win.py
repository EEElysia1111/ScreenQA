#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ScreenQA for Windows —— 便携桌面版快捷识题助手。

特性：
  * 全局热键截取当前屏幕（光标所在显示器，可改主屏/全部屏幕），把截图交给
    DeepSeek 视觉模型（默认 deepseek-flash）读题作答，屏幕顶部显示可展开的
    答案胶囊；点胶囊展开完整解析，Esc / 右键 / × 关闭。
  * 设置窗口（仿手机版）：API Key / 地址 / 视觉模型 / 联网搜索、热键（可录制）、
    监控屏幕、卡片宽度 / 最大高度 / 字号、本地知识库（题库匹配 + 资料检索）、
    开机自启动。关闭窗口后缩到后台，热键继续有效；再次运行会重新打开设置窗口。
  * 本地知识库：data/kb 目录下的 txt / md 文件。题库每行 `题目<TAB>答案`（也支持
    | / ｜ / => / -> / 答案：），命中直接返回；普通资料自动切段，按相关度作为
    参考交给模型作答（不联网搜索）。
  * 便携：exe（或脚本）旁边的 data/ 放配置、知识库、日志，整个文件夹拷到 U 盘
    即可携带；密钥由 Windows 当前用户加密保护，换账户或电脑后需要重新输入。

依赖：Python 3.10+、Pillow、tkinter（官方安装包自带）。（打包成 exe 后用户无需 Python。）
运行（源码）：  pythonw screenqa_win.py
打包：          python -m PyInstaller --onefile --windowed --name ScreenQA ...
配置：          <程序所在目录>/data/config.json
隐私：按热键后会把当前显示器的截图发送到配置的 DeepSeek API，仅用于读题作答。
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import hashlib
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import credentials
from ctypes import wintypes as wt
from pathlib import Path

try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, messagebox
except Exception as exc:  # pragma: no cover
    print("无法加载 tkinter：%s" % exc)
    raise

try:
    from PIL import Image, ImageGrab
    try:
        from PIL import ImageTk
    except Exception:  # 没有 Tk 支持时停用框选
        ImageTk = None
except Exception as exc:  # pragma: no cover
    print("缺少 Pillow：请先运行  python -m pip install pillow  （%s）" % exc)
    raise

try:
    from knowledge import KnowledgeBase, MAX_FILE_BYTES, TEXT_EXTENSIONS
except Exception:  # pragma: no cover - 知识库模块缺失时降级
    KnowledgeBase = None
    MAX_FILE_BYTES = 2_000_000
    TEXT_EXTENSIONS = (".txt", ".md", ".text")


# ---------------------------------------------------------------------------
# 常量 / 便携路径
# ---------------------------------------------------------------------------

APP_NAME = "ScreenQA"
APP_VERSION = "1.0.2"

LEGACY_DIR = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".screenqa"
DATA_DIR: Path = Path.cwd() / "data"
CONFIG_PATH: Path = DATA_DIR / "config.json"
LOG_PATH: Path = DATA_DIR / "screenqa-win.log"
KB_DIR: Path = DATA_DIR / "kb"
_command_hotkey = ""

DEFAULT_CONFIG = {
    "api_key": "",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-flash",
    "hotkey": "ctrl+alt+q",
    "monitor": "cursor",        # cursor = 光标所在显示器；primary = 主显示器；all = 全部显示器
    "capture_mode": "monitor",  # monitor = 按 monitor 设置抓整屏；region = 只抓 capture_region 框选区域
    "capture_region": None,     # [x, y, w, h] 屏幕物理像素（左上角 + 宽高），由设置里「录制选区」生成
    "web_search": True,
    "max_width": 1600,
    "card_width": 820,          # 答案卡片宽度（px）
    "card_max_height": 0,       # 答案卡片最大高度（px，0 = 自动：屏幕高度 62%）
    "font_size": 11,            # 答案卡片字号（pt）
    "kb_enabled": True,
    "autostart": False,
}


def normalize_region(value):
    """把 [x, y, w, h] 规整为 4 个 int；无效时返回 None。"""
    if (not isinstance(value, (list, tuple)) or len(value) != 4
            or any(isinstance(v, bool) for v in value)):
        return None
    try:
        x, y, w, h = (int(round(float(v))) for v in value)
    except Exception:
        return None
    if w < 24 or h < 24 or w > 20000 or h > 20000 or abs(x) > 100000 or abs(y) > 100000:
        return None
    return [x, y, w, h]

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
    "- 如果用户消息里带有【本地资料摘录】，优先依据摘录作答，不要联网搜索。\n"
    "- 没有本地资料时，若题目涉及时政、地方政策、最新数据、法规、赛事、人物等时效性或冷门信息，且你没有把握，可以使用联网搜索核实后再作答；有把握的普通学科题不必搜索；仍不能确定时明确说明不确定，不要编造。"
)

EXTRACT_PROMPT = (
    "请把这张电脑屏幕截图里的题目文字完整转录出来（题干、题号、选项等），"
    "只输出题目文字本身，不要作答、不要解释、不要用 Markdown 代码块。"
    "若截图里没有题目，只输出：无题目。"
)


class UserError(Exception):
    """可以直接展示给用户的错误。"""


class CaptureError(UserError):
    """本地截屏已停止，未向 API 发送图片。"""


def _script_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def init_paths(data_dir=None) -> Path:
    """确定便携数据目录：<程序目录>/data，可用 --data-dir 或 SCREENQA_DATA_DIR 覆盖。"""
    global DATA_DIR, CONFIG_PATH, LOG_PATH, KB_DIR
    if data_dir:
        DATA_DIR = Path(data_dir).expanduser().resolve()
    elif os.environ.get("SCREENQA_DATA_DIR"):
        DATA_DIR = Path(os.environ["SCREENQA_DATA_DIR"]).expanduser().resolve()
    else:
        DATA_DIR = _script_dir() / "data"
    CONFIG_PATH = DATA_DIR / "config.json"
    LOG_PATH = DATA_DIR / "screenqa-win.log"
    KB_DIR = DATA_DIR / "kb"
    return DATA_DIR


init_paths()


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

def log(message: str) -> None:
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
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
    # Exception messages and tracebacks can include headers, paths and API bodies.
    log("ERROR in %s: %s" % (where, type(sys.exc_info()[1]).__name__))


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def _flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return value is True or value == 1


def normalize_config(cfg: dict) -> dict:
    out = dict(DEFAULT_CONFIG)
    out.update(cfg or {})
    out["api_key"] = str(out.get("api_key") or "").strip()
    for key in ("base_url", "model", "hotkey"):
        out[key] = str(out.get(key) or "").strip() or DEFAULT_CONFIG[key]
    out["base_url"] = out["base_url"].rstrip("/") or out["base_url"]
    out["hotkey"] = out["hotkey"].lower()
    if cfg and "capture_mode" not in cfg and cfg.get("capture_region") is not None:
        out["capture_mode"] = "region"
    mode = str(out.get("capture_mode")).strip().lower()
    if mode not in ("monitor", "region"):
        mode, out["capture_region"] = "region", None
    if out.get("monitor") not in ("cursor", "primary", "all"):
        if mode == "monitor":
            mode, out["capture_region"] = "region", None
        out["monitor"] = "cursor"
    out["capture_mode"] = mode
    # 选区损坏时保留 region，避免擅自扩大用户授权的截屏范围。
    out["capture_region"] = normalize_region(out.get("capture_region"))
    for key in ("web_search", "kb_enabled", "autostart"):
        out[key] = _flag(out[key])
    ranges = (
        ("max_width", 1600, 800, 2560),
        ("card_width", 820, 400, 1600),
        ("card_max_height", 0, 0, 2000),
        ("font_size", 11, 8, 20),
    )
    for key, default, lo, hi in ranges:
        try:
            val = int(out.get(key) if out.get(key) is not None else default)
        except Exception:
            val = default
        if key == "card_max_height":
            val = 0 if val <= 0 else max(200, min(hi, val))
        else:
            val = max(lo, min(hi, val))
        out[key] = val
    return out


def _migrate_legacy_config() -> None:
    """首次运行：把旧的 %USERPROFILE%\\.screenqa\\config.json（及 kb 目录）迁移到便携目录。"""
    if CONFIG_PATH.exists() or DATA_DIR != _script_dir() / "data":
        return
    legacy = LEGACY_DIR / "config.json"
    if not legacy.exists():
        return
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        raw = json.loads(legacy.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("invalid legacy config")
        merged = normalize_config(raw)
        merged["api_key"] = _stored_key(raw, LEGACY_DIR)
        save_config(merged, preserve_overrides=False)
        log("migrated legacy config")
    except (OSError, UserError, credentials.CredentialError, ValueError, RecursionError) as exc:
        # An unreadable legacy selection is not permission to grab a full monitor.
        raise UserError("旧配置无法迁移，已停止截屏。请检查旧文件或手动保存新配置。") from exc
    try:
        old_kb = LEGACY_DIR / "kb"
        if old_kb.is_dir():
            KB_DIR.mkdir(parents=True, exist_ok=True)
            for f in old_kb.iterdir():
                if not f.is_symlink() and f.is_file() and f.suffix.lower() in TEXT_EXTENSIONS:
                    dest = KB_DIR / f.name
                    if not dest.exists():
                        shutil.copy2(f, dest)
    except Exception:
        log_exc("migrate legacy knowledge")


def _runtime_overrides() -> dict:
    values = {
        "api_key": os.environ.get("DEEPSEEK_API_KEY", "").strip(),
        "hotkey": (_command_hotkey or os.environ.get("SCREENQA_HOTKEY", "")).strip().lower(),
        "model": os.environ.get("SCREENQA_MODEL", "").strip(),
    }
    return {key: value for key, value in values.items() if value}


def _read_saved_config() -> dict:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError()
        return raw
    except (ValueError, RecursionError) as exc:
        raise UserError("config.json 格式错误，已停止截屏。请保留原文件并修正或更名后重启。") from exc


class _LoadedConfig(dict):
    """Keep the on-disk revision out of the settings and any outgoing requests."""

    def __init__(self, values, revision):
        super().__init__(values)
        self.revision = revision


def _revision(raw):
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode("ascii")).digest()


def _stored_key(raw, root):
    if "credential_id" in raw or raw.get("api_key"):
        endpoint = raw.get("base_url", DEFAULT_CONFIG["base_url"])
        if not isinstance(endpoint, str) or not endpoint.strip():
            raise credentials.CredentialError("API 地址已损坏，请核对地址后重新输入密钥。")
        try:
            completion_url(endpoint)
        except UserError as exc:
            raise credentials.CredentialError(str(exc)) from None
    if "credential_id" in raw:
        if raw.get("api_key"):
            raise credentials.CredentialError("发现冲突的密钥配置，请保留原文件并重新输入密钥。")
        return credentials.read(root, raw["credential_id"], normalize_config(raw)["base_url"])
    if raw.get("api_key") is not None and not isinstance(raw["api_key"], str):
        raise credentials.CredentialError("旧密钥格式不正确，请重新输入密钥。")
    return (raw.get("api_key") or "").strip()


def load_config() -> dict:
    revision = None
    cfg = dict(DEFAULT_CONFIG)
    try:
        _migrate_legacy_config()
        if not CONFIG_PATH.exists():
            save_config(cfg)
            log("config template created")
        saved = _read_saved_config()
        revision = _revision(saved)
        cfg = normalize_config(saved)
        cfg.pop("credential_id", None)
        cfg.pop("_credential_error", None)
        cfg.pop("_config_error", None)
        try:
            cfg["api_key"] = _stored_key(saved, DATA_DIR)
            if saved.get("api_key"):
                # Preserve every other legacy field, even unknown settings.
                migrated = dict(saved)
                _publish_config(saved, migrated, cfg["api_key"], cfg["base_url"])
                revision = _revision(migrated)
                log("migrated API credential")
        except (OSError, UserError, credentials.CredentialError, ValueError):
            # Do not silently use the plaintext or replace an unreadable record.
            log_exc("credential unavailable")
            cfg["api_key"] = ""
            cfg["_credential_error"] = True
    except (OSError, UserError):
        log_exc("config load failed, capture disabled")
        cfg.update(capture_mode="region", capture_region=None, _config_error=True)
    overrides = _runtime_overrides()
    if cfg.get("_credential_error") or cfg.get("_config_error"):
        overrides.pop("api_key", None)
    cfg.update(overrides)
    return _LoadedConfig(normalize_config(cfg), revision)


def save_config(cfg: dict, *, preserve_overrides=True, replace_unreadable=False,
                expected_revision=None) -> bytes:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        saved = _read_saved_config()
    except FileNotFoundError:
        saved = {}
    if expected_revision is not None and _revision(saved) != expected_revision:
        raise UserError("其他进程已修改配置。请退出程序后重新打开，避免覆盖新设置。")
    disk = normalize_config(cfg)
    disk.pop("credential_id", None)
    disk.pop("_config_error", None)
    failed = disk.pop("_credential_error", False)
    prior = None
    try:
        try:
            old_key = _stored_key(saved, DATA_DIR)
            prior = saved.get("credential_id")
        except credentials.CredentialError:
            if not replace_unreadable:
                raise
            old_key = None
        overrides = _runtime_overrides() if preserve_overrides else {}
        key = disk["api_key"]
        if (failed or old_key is None) and (
                not replace_unreadable or not key or key == overrides.get("api_key")):
            raise UserError("密钥无法读取，原配置已保留。请修复后重启或重新输入密钥。")
        same_endpoint = normalize_config(saved)["base_url"] == disk["base_url"]
        if key and key == overrides.get("api_key"):
            if old_key is None or (old_key and not same_endpoint):
                raise UserError("请先取消环境变量中的临时密钥，再更改本地密钥或 API 地址。")
            key = old_key
        for name in ("model", "hotkey"):
            if disk[name] == overrides.get(name):
                disk[name] = saved.get(name, DEFAULT_CONFIG[name])
        reuse = prior if same_endpoint and key == old_key else None
        if key:
            completion_url(disk["base_url"])
        _publish_config(saved, disk, key, disk["base_url"], reuse)
    except credentials.CredentialError as exc:
        raise UserError(str(exc)) from None
    if prior and prior != reuse and not credentials.discard(DATA_DIR, prior):
        log("retired credential cleanup failed")
    return _revision(disk)


def _publish_config(saved, disk, key, endpoint, reuse=None):
    disk.pop("api_key", None)
    disk.pop("credential_id", None)
    created = None
    if key:
        if not reuse:
            created = credentials.create(DATA_DIR, key, endpoint)
        disk["credential_id"] = reuse or created
    else:
        disk["api_key"] = ""
    try:
        _write_config(saved, disk)
    except Exception:
        if created:
            credentials.discard(DATA_DIR, created)
        raise


def _write_config(saved, disk):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA_DIR,
                                         prefix=".config-", suffix=".tmp", delete=False) as fh:
            tmp = Path(fh.name)
            json.dump(disk, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        current = _read_saved_config() if CONFIG_PATH.exists() else {}
        if current != saved:
            raise UserError("其他进程已修改配置，请重新打开设置。")
        tmp.replace(CONFIG_PATH)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 开机自启动（启动文件夹快捷方式）
# ---------------------------------------------------------------------------

def _startup_dir() -> Path:
    override = os.environ.get("SCREENQA_STARTUP_DIR")
    if override:
        return Path(override).expanduser()
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _autostart_lnk() -> Path:
    return _startup_dir() / "ScreenQA.lnk"


def autostart_target():
    """返回 (target_exe, arguments, working_dir)。"""
    exe = Path(sys.executable).resolve()
    args = "--minimized"
    if DATA_DIR != _script_dir() / "data":
        args += ' --data-dir "%s"' % DATA_DIR
    if getattr(sys, "frozen", False):
        return str(exe), args, str(exe.parent)
    pythonw = exe.with_name("pythonw.exe")
    if not pythonw.exists():
        pythonw = exe
    return str(pythonw), '"%s" %s' % (Path(__file__).resolve(), args), str(_script_dir())


def _shortcut_matches(*, allow_legacy=False) -> bool:
    """Only manage shortcuts for this specific program and data directory."""
    try:
        lnk = _autostart_lnk()
        if not lnk.exists():
            return False
        target, args, _workdir = autostart_target()
        ps = (
            "$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut(%s); "
            "Write-Output ($sc.TargetPath + '|' + $sc.Arguments)"
            % _ps_quote(str(lnk))
        )
        encoded = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", timeout=20, creationflags=flags,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode != 0 or "|" not in out:
            return False
        actual_target, actual_args = out.split("|", 1)
        if actual_target.strip().casefold() != target.casefold():
            return False
        expected = {args.casefold()}
        if allow_legacy and args.endswith(" --minimized"):
            expected.add(args.removesuffix(" --minimized").casefold())
        return actual_args.strip().casefold() in expected
    except Exception:
        return False


def is_autostart_enabled() -> bool:
    return _shortcut_matches()


def set_autostart(enabled: bool):
    """创建/删除启动快捷方式。返回 (ok, message)。"""
    lnk = _autostart_lnk()
    try:
        if lnk.is_symlink() or (lnk.exists() and not _shortcut_matches(allow_legacy=True)):
            return False, "存在同名启动项，无法确认它属于当前程序和数据目录，已保留原快捷方式。"
        if not enabled:
            if lnk.exists():
                lnk.unlink()
            return True, "已关闭开机自启动"
        lnk.parent.mkdir(parents=True, exist_ok=True)
        target, args, workdir = autostart_target()
        ps = (
            "$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut(%s); "
            "$sc.TargetPath = %s; $sc.Arguments = %s; $sc.WorkingDirectory = %s; "
            "$sc.WindowStyle = 1; $sc.Description = 'ScreenQA'; $sc.Save()"
            % (
                _ps_quote(str(lnk)),
                _ps_quote(target),
                _ps_quote(args),
                _ps_quote(workdir),
            )
        )
        encoded = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", timeout=30, creationflags=flags,
        )
        if proc.returncode != 0 or not lnk.exists():
            detail = (proc.stderr or proc.stdout or "").strip()[:200]
            return False, "无法创建启动快捷方式：%s" % (detail or "未知错误")
        return True, "已开启开机自启动"
    except Exception as exc:
        log_exc("set_autostart")
        return False, "设置开机自启动失败：%s" % exc


def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


# ---------------------------------------------------------------------------
# Win32：DPI / 热键 / 显示器 / 光标
# ---------------------------------------------------------------------------

def enable_dpi_awareness() -> None:
    """让 GetSystemMetrics / GetCursorPos / ImageGrab 都使用物理像素。"""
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
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

WM_HOTKEY = 0x0312
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_APP_RELOAD = 0x8000 + 1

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
user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
user32.UnregisterClassW.restype = wt.BOOL
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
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
user32.PostQuitMessage.argtypes = [ctypes.c_int]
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
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL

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
    parts = re.split(r"\s*\+\s*", (spec or "").strip().lower())
    if not all(parts):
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
        elif vk is not None:
            raise ValueError("热键只能包含一个主键")
        elif part in _VK_NAMES:
            vk = _VK_NAMES[part]
        elif len(part) == 1 and part.isascii() and part.isalnum():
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
    """独立线程注册全局热键并跑消息循环；支持运行时 reload() 切换热键。"""

    def __init__(self, hotkey: str, on_hotkey, on_ready, on_error):
        super().__init__(name="screenqa-hotkey", daemon=True)
        self.hotkey = ""  # 仅代表当前确实已注册的热键
        self._pending_spec = hotkey
        self._hotkey_id = HOTKEY_ID
        self._on_hotkey = on_hotkey
        self._on_ready = on_ready
        self._on_error = on_error
        self.hwnd = None
        self._proc_ref = None
        self._stopping = threading.Event()

    def reload(self, new_spec: str) -> None:
        """空字符串表示暂停。界面收到回执后才允许下一次切换。"""
        self._pending_spec = (new_spec or "").strip().lower()
        if not self.hwnd or not user32.PostMessageW(self.hwnd, WM_APP_RELOAD, 0, 0):
            self._pending_spec = None
            self._on_error("热键服务不可用，请退出后重新启动 ScreenQA。")

    def run(self):  # noqa: D401
        if self._stopping.is_set():
            return
        registered = False
        try:
            hinst = kernel32.GetModuleHandleW(None)
            if not hinst:
                raise ctypes.WinError(ctypes.get_last_error())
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
            registered = bool(user32.RegisterClassW(ctypes.byref(wc)))
            if not registered:
                raise ctypes.WinError(ctypes.get_last_error())
            hwnd = user32.CreateWindowExW(
                0, HOTKEY_CLASS, "ScreenQA", 0, 0, 0, 0, 0, None, None, hinst, None
            )
            if not hwnd:
                raise OSError("CreateWindowExW failed (err=%s)" % ctypes.get_last_error())
            self.hwnd = hwnd
            if self._stopping.is_set():
                return
            self._reload_now()
            msg = wt.MSG()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret < 0:
                    raise ctypes.WinError(ctypes.get_last_error())
                if ret == 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            log_exc("hotkey thread")
            try:
                self._on_error("热键初始化失败：%s" % exc)
            except Exception:
                pass
        finally:
            self._release_window()
            if registered:
                user32.UnregisterClassW(HOTKEY_CLASS, hinst)

    def _release_window(self):
        hwnd, self.hwnd = self.hwnd, None
        spec, self.hotkey = self.hotkey, ""
        if hwnd:
            if spec:
                user32.UnregisterHotKey(hwnd, self._hotkey_id)
            user32.DestroyWindow(hwnd)

    def _reload_now(self) -> None:
        if self._stopping.is_set():
            return
        spec = self._pending_spec
        self._pending_spec = None
        if spec is None:
            return
        if not spec:
            if self.hotkey and not user32.UnregisterHotKey(self.hwnd, self._hotkey_id):
                self._on_error("未能释放热键（错误码 %s），请退出 ScreenQA。" % ctypes.get_last_error())
                return
            self.hotkey = ""
            self._on_ready("")
            return
        try:
            mods, vk = parse_hotkey(spec)
            if self.hotkey and parse_hotkey(self.hotkey) == (mods, vk):
                self.hotkey = spec
                self._on_ready(spec)
                return
        except ValueError as exc:
            self._on_error("热键不合法：%s（例：ctrl+alt+q）" % exc)
            return
        # 新组合注册成功后再释放旧组合，避免冲突导致原热键也丢失。
        new_id = HOTKEY_ID + 1 if self.hotkey and self._hotkey_id == HOTKEY_ID else HOTKEY_ID
        if not user32.RegisterHotKey(self.hwnd, new_id, mods | MOD_NOREPEAT, vk):
            err = ctypes.get_last_error()
            reason = "已被其他程序占用" if err == 1409 else "注册失败（错误码 %s）" % err
            self._on_error("热键 %s %s，请换一个组合。" % (hotkey_label(spec), reason))
            return
        if self.hotkey and not user32.UnregisterHotKey(self.hwnd, self._hotkey_id):
            user32.UnregisterHotKey(self.hwnd, new_id)
            self._on_error("无法释放原热键，已取消切换。")
            return
        self._hotkey_id = new_id
        self.hotkey = spec
        self._on_ready(spec)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_HOTKEY:
            if not self._stopping.is_set() and self.hotkey and wparam == self._hotkey_id:
                try:
                    self._on_hotkey()
                except Exception:
                    log_exc("on_hotkey")
            return 0
        if msg == WM_APP_RELOAD:
            try:
                self._reload_now()
            except Exception:
                log_exc("reload hotkey")
                self._on_error("切换热键失败，请退出后重新启动 ScreenQA。")
            return 0
        if msg == WM_CLOSE:
            self._stopping.set()
            self._release_window()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def stop(self):
        self._stopping.set()
        try:
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass


# 让第二个实例唤起已有实例的设置窗口
SHOW_EVENT_NAME = "Local\\ScreenQA-Windows-Show"


def signal_show() -> bool:
    try:
        kernel32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
        kernel32.OpenEventW.restype = wt.HANDLE
        kernel32.SetEvent.argtypes = [wt.HANDLE]
        kernel32.SetEvent.restype = wt.BOOL
        handle = kernel32.OpenEventW(0x0002, False, SHOW_EVENT_NAME)  # EVENT_MODIFY_STATE
        if handle:
            try:
                return bool(kernel32.SetEvent(handle))
            finally:
                kernel32.CloseHandle(handle)
    except Exception:
        log_exc("signal_show")
    return False


def _show_event_loop(stop_event: threading.Event, on_show) -> None:
    try:
        kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        kernel32.CreateEventW.restype = wt.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        kernel32.WaitForSingleObject.restype = wt.DWORD
        handle = kernel32.CreateEventW(None, False, False, SHOW_EVENT_NAME)
        if not handle:
            return
        try:
            while not stop_event.is_set():
                ret = kernel32.WaitForSingleObject(handle, 500)
                if ret == 258:  # WAIT_TIMEOUT
                    continue
                if ret != 0:  # WAIT_FAILED or an unexpected status
                    log("show event wait failed")
                    break
                try:
                    on_show()
                except Exception:
                    log_exc("show event")
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        log_exc("show event thread")


def list_monitors():
    """返回每个显示器的矩形 (left, top, right, bottom)，物理像素。"""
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


def virtual_screen_rect():
    """整个虚拟桌面（所有显示器并集）的矩形 (left, top, right, bottom)，物理像素。"""
    left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    if w <= 0 or h <= 0:
        w = user32.GetSystemMetrics(SM_CXSCREEN)
        h = user32.GetSystemMetrics(SM_CYSCREEN)
        left, top = 0, 0
    return left, top, left + w, top + h


def valid_screen_region(region):
    """选区必须在虚拟桌面内并与实际显示器相交，不平移或放大选区。"""
    reg = normalize_region(region)
    if reg is None:
        return None
    vx1, vy1, vx2, vy2 = virtual_screen_rect()
    x, y, w, h = reg
    if x < vx1 or y < vy1 or x + w > vx2 or y + h > vy2:
        return None
    if not any(x < right and x + w > left and y < bottom and y + h > top
               for left, top, right, bottom in list_monitors()):
        return None
    return reg


def monitor_for_rect(rect):
    """返回包含矩形中心点的显示器矩形；找不到时取最近的显示器，再不行返回 rect 本身。"""
    try:
        left, top, right, bottom = rect
        cx, cy = (left + right) // 2, (top + bottom) // 2
        monitors = list_monitors()
        for m in monitors:
            if m[0] <= cx < m[2] and m[1] <= cy < m[3]:
                return m
        if monitors:
            def _dist(m):
                dx = 0 if m[0] <= cx < m[2] else min(abs(cx - m[0]), abs(cx - m[2]))
                dy = 0 if m[1] <= cy < m[3] else min(abs(cy - m[1]), abs(cy - m[3]))
                return dx * dx + dy * dy
            return min(monitors, key=_dist)
    except Exception:
        pass
    return rect


def pick_monitor_rect(mode: str):
    monitors = list_monitors()
    if not monitors:
        raise CaptureError("未能确认显示器，已停止截屏。请检查显示器连接。")
    if mode == "all":
        return virtual_screen_rect()
    if mode == "primary":
        for rect in monitors:
            if rect[:2] == (0, 0):
                return rect
        raise CaptureError("未能确认主显示器，已停止截屏。")
    if mode == "cursor":
        pos = cursor_pos()
        if pos:
            x, y = pos
            for rect in monitors:
                if rect[0] <= x < rect[2] and rect[1] <= y < rect[3]:
                    return rect
    raise CaptureError("未能确认光标所在的显示器，已停止截屏。请检查光标位置。")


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


def grab_checked(rect):
    """只用系统常规截图接口。失败或画面近乎纯色时停止，不尝试其他捕获方式。"""
    try:
        img = ImageGrab.grab(bbox=rect, all_screens=True)
    except PermissionError as exc:
        raise CaptureError("系统拒绝截屏。请返回允许截屏的普通桌面。") from exc
    except OSError as exc:
        raise CaptureError("无法截屏。请检查显示器和当前窗口是否允许截屏。") from exc
    if img.size != (rect[2] - rect[0], rect[3] - rect[1]) or not all(img.size):
        raise CaptureError("屏幕尺寸已变化，请检查显示器和选区。")
    if img.mode != "RGB":
        img = img.convert("RGB")
    if all(high - low <= 2 for low, high in img.getextrema()):
        raise CaptureError("截图为黑屏或近乎纯色，请检查选区和当前窗口的截屏限制。")
    return img


def capture_screen(cfg: dict):
    rect, _is_region = capture_target_rect(cfg)
    with grab_checked(rect) as img:
        b64, size, nbytes = encode_image_for_api(img, int(cfg.get("max_width") or 1600))
    return b64, size, nbytes, rect


def capture_target_rect(cfg: dict):
    """返回 (rect, is_region)。自定义选区无效时停止，绝不回退到整屏。"""
    mode = cfg.get("capture_mode", "region" if cfg.get("capture_region") is not None else "monitor")
    if mode == "region":
        reg = valid_screen_region(cfg.get("capture_region"))
        if reg is not None:
            x, y, w, h = reg
            return (x, y, x + w, y + h), True
        raise CaptureError("自定义选区无效或超出屏幕，请在设置里重新录制选区。")
    monitor = cfg.get("monitor", "cursor")
    if mode != "monitor" or monitor not in ("cursor", "primary", "all"):
        raise CaptureError("截屏配置无效，请在设置里重新选择截屏范围。")
    return pick_monitor_rect(monitor), False


def completion_url(base_url: str) -> str:
    """Validate the configured destination before attaching an image or key."""
    base = (base_url or DEFAULT_CONFIG["base_url"]).strip().rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(base)
        host = parsed.hostname
        local = host in ("localhost", "127.0.0.1", "::1")
        if (not host or parsed.port == 0 or parsed.username is not None
                or any(c.isspace() or ord(c) < 32 or c in "\\?#" for c in base)
                or not (parsed.scheme == "https" or (local and parsed.scheme == "http"))):
            raise ValueError()
    except ValueError:
        raise UserError("API 地址无效。请使用 HTTPS 地址，且不要附带账户、查询参数或片段。") from None
    suffix = "/chat/completions"
    return base if parsed.path.endswith(suffix) else base + suffix


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never relay authorization headers or screen contents to a new URL.
        return None


MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _post_json(url: str, api_key: str, payload: dict, timeout: float = 90.0):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ScreenQA-Windows/%s" % APP_VERSION,
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise UserError("API 响应过大，请检查接口地址和模型。")
            return resp.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        exc.close()
        raise ApiError(exc.code) from None


class ApiError(Exception):
    def __init__(self, status: int, body: str = ""):
        self.status = status
        super().__init__("HTTP %d" % status)


def call_chat(cfg: dict, messages: list, tools=None, max_tokens: int = 4096,
              timeout: float = 90.0, thinking=None, vision: bool = False, cancelled=None):
    """调用 /chat/completions，返回 (content, finish_reason, usage)。

    * 带 tools 时若接口返回 400/422，自动去掉 tools 重试一次（兼容不支持联网搜索的模型）。
    * thinking={"type":"disabled"} 可关闭思考（deepseek-flash 默认开启）。
    """
    api_key = (cfg.get("api_key") or "").strip()
    if not api_key:
        raise UserError(
            "还没有配置 API Key。\n双击打开 ScreenQA 设置窗口 → 填写「API Key」→ 点「保存并应用」。"
        )
    url = completion_url(cfg.get("base_url"))
    model = str(cfg.get("model") or "").strip() or DEFAULT_CONFIG["model"]
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": int(max_tokens),
        "stream": False,
    }
    if "reasoner" not in model.lower():
        body["temperature"] = 0.0
    if thinking:
        body["thinking"] = thinking

    def post(payload):
        if cancelled and cancelled():
            raise UserError("已停止本次识别")
        return _post_json(url, api_key, payload, timeout=timeout)

    payload = dict(body, tools=tools) if tools else body
    try:
        _status, text = post(payload)
    except ApiError as exc:
        if not tools or exc.status not in (400, 422):
            raise
        log("tools unsupported (HTTP %s), retry without tools" % exc.status)
        payload = body
        _status, text = post(payload)
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise UserError("API 响应不是有效的 JSON。请检查接口地址。") from None
    if not isinstance(data, dict) or data.get("error"):
        raise UserError("API 返回错误，请检查接口地址、模型和账户状态。")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise UserError("API 响应缺少有效的 choices。")
    choice = choices[0]
    msg = choice.get("message")
    finish = choice.get("finish_reason")
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, str) or not content.strip():
        if not (vision and finish == "length" and (content is None or isinstance(content, str))):
            raise UserError("API 返回了空内容或不支持的内容格式。")
        content = ""
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    counters = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                if type(usage.get(k)) is int}
    log("deepseek vision=%s tools=%s max_tokens=%d usage=%s truncated=%s"
        % (vision, "tools" in payload, body["max_tokens"], counters, finish == "length"))
    return content.strip(), finish, usage


def ask_vision(cfg: dict, image_b64: str, image_size, reference: str = "",
               allow_search=None, max_tokens: int = 4096, timeout: float = 90.0, cancelled=None):
    """把截图交给视觉模型作答，返回 (answer, usage)。reference 非空时作为参考、且不联网。"""
    w, h = image_size
    user_text = "这是当前电脑屏幕的截图（%dx%d），请找出其中的题目并作答。" % (w, h)
    if reference:
        user_text += "\n\n【本地资料摘录（可能相关，若无关请忽略）】\n" + reference
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + image_b64, "detail": "high"},
                },
            ],
        },
    ]
    if allow_search is None:
        allow_search = bool(cfg.get("web_search", True))
    if reference:
        allow_search = False  # 有本地资料时确定性不联网
    tools = [{"type": "deepseek_web_search"}] if allow_search else None
    content, finish, usage = call_chat(
        cfg, messages, tools=tools, max_tokens=max_tokens, timeout=timeout, vision=True, cancelled=cancelled
    )
    if not content and finish == "length":
        # thinking 把 max_tokens 全用完了：关掉思考再要一次答案（至少能把题答出来）
        log("empty content with finish=length (thinking used up max_tokens); retry with thinking disabled")
        content, finish, usage = call_chat(
            cfg, messages, tools=tools, max_tokens=max_tokens, timeout=timeout,
            thinking={"type": "disabled"}, vision=True, cancelled=cancelled,
        )
    if not content:
        if finish == "length":
            raise UserError("回答被长度限制截断了，请再试一次。")
        raise UserError("DeepSeek 返回了空内容。")
    return content, usage


def extract_question_text(cfg: dict, image_b64: str, image_size, timeout: float = 60.0, cancelled=None) -> str:
    """第一遍：只把截图里的题目文字转录出来（供本地知识库匹配）。"""
    w, h = image_size
    messages = [
        {"role": "system", "content": "你是 OCR 文字提取器，只做文字转录，不答题、不解释。"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": EXTRACT_PROMPT},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + image_b64, "detail": "high"},
                },
            ],
        },
    ]
    content, _finish, _usage = call_chat(
        cfg, messages, tools=None, max_tokens=1600, timeout=timeout,
        thinking={"type": "disabled"}, vision=True, cancelled=cancelled,
    )
    if _finish == "length":
        return ""  # Never match a partial transcription by containment.
    content = (content or "").strip()
    content = re.sub(r"^```[a-zA-Z]*\s*", "", content)
    content = re.sub(r"\s*```$", "", content).strip()
    if content in ("无题目", "无题目。", "没有题目", "没有题目。"):
        return ""
    return content


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, ApiError):
        if exc.status == 401:
            return "API Key 无效或已失效（HTTP 401）。请打开设置窗口检查「API Key」。"
        if exc.status == 402:
            return "DeepSeek 账户余额不足（HTTP 402）。"
        if exc.status == 404:
            return "接口地址不对（HTTP 404）。请检查设置里的「API 地址」（默认 https://api.deepseek.com）。"
        if exc.status == 429:
            return "请求太频繁或额度受限（HTTP 429），稍等再试。"
        if exc.status >= 500:
            return "DeepSeek 服务暂时不可用（HTTP %d），稍后再试。" % exc.status
        if 300 <= exc.status < 400:
            return "API 地址发生重定向（HTTP %d），请直接填写最终地址。" % exc.status
        return "请求失败（HTTP %d），请检查 API 地址和模型设置。" % exc.status
    if isinstance(exc, urllib.error.URLError):
        return "网络错误，请检查网络和代理后重试。"
    if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
        return "请求超时，请检查网络后重试。"
    return "识别失败，请检查配置后重试。"


# ---------------------------------------------------------------------------
# 文本处理
# ---------------------------------------------------------------------------

def strip_markdown(line: str) -> str:
    text = re.sub(r"^(?:(?:>+|#{1,6})\s+)+", "", (line or "").strip())
    # Only remove balanced Markdown delimiters. Preserve a_b, C#, > and *.
    return re.sub(r"(\*\*|__|`)(.+?)\1", r"\2", text).strip()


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


def format_kb_answer(answer: str) -> str:
    """本地题库命中时的答案文本。"""
    a = (answer or "").strip()
    if not re.match(r"^答案\s*[：:]", a):
        a = "答案：" + a
    return a + "\n\n（来自本地题库）"


# ---------------------------------------------------------------------------
# 知识库 & 答题流水线
# ---------------------------------------------------------------------------

def open_kb():
    if KnowledgeBase is None:
        return None
    try:
        KB_DIR.mkdir(parents=True, exist_ok=True)
        return KnowledgeBase(str(KB_DIR))
    except Exception:
        log_exc("open_kb")
        return None


def kb_file_name(item) -> str:
    if isinstance(item, dict):
        return str(item.get("name") or "")
    return str(item)


def kb_stats(kb) -> dict:
    """返回 {"files": [...], "qas": int, "chunks": int}；模块不可用时给出空值。"""
    info = {"files": [], "qas": 0, "chunks": 0}
    if kb is None:
        return info
    try:
        ensure = getattr(kb, "ensure", None)
        if callable(ensure):
            ensure()
    except Exception:
        log_exc("kb ensure")
    try:
        info["files"] = list(kb.file_list() or [])
    except Exception:
        log_exc("kb file_list")
    try:
        qas = getattr(kb, "qas", None)
        if callable(qas):
            info["qas"] = len(qas() or [])
    except Exception:
        pass
    try:
        chunks = getattr(kb, "chunks", None)
        if callable(chunks):
            info["chunks"] = len(chunks() or [])
    except Exception:
        pass
    return info


def answer_for_capture(cfg: dict, image_b64: str, image_size, kb=None, on_stage=None, cancelled=None):
    """核心答题流程（热键 worker 与 --test-image 复用）。返回 (answer_text, meta)。

    * 无本地知识库：一次视觉调用，按配置联网搜索。
    * 有本地知识库：先视觉转录题目（不思考、不联网）→ 题库匹配命中直接返回；
      否则检索资料片段作为参考再视觉作答（不联网）。
    """
    def stage(text):
        if on_stage is not None:
            try:
                on_stage(text)
            except Exception:
                pass

    meta = {"kb": False, "source": "model", "usage": None}
    has_kb = False
    if cfg.get("kb_enabled", True) and kb is not None:
        try:
            has_kb = bool(kb.has_content())
        except Exception:
            log_exc("kb has_content")
    meta["kb"] = has_kb

    if has_kb:
        stage("读取题目…")
        qtext = ""
        try:
            qtext = extract_question_text(cfg, image_b64, image_size, cancelled=cancelled)
        except ApiError as exc:
            if exc.status not in (400, 422) or (cancelled and cancelled()):
                raise
            log("kb extract unsupported: HTTP %s" % exc.status)
        qtext = (qtext or "").strip()
        log("kb extract chars=%d" % len(qtext))
        if len(qtext) >= 5:
            qa = None
            try:
                qa = kb.match(qtext)
            except Exception:
                log_exc("kb match")
            if qa:
                answer = qa[1]
                log("kb match")
                meta["source"] = "qa"
                return format_kb_answer(answer), meta
            ref = ""
            try:
                ref = kb.retrieve(qtext, 4, 2500) or ""
            except Exception:
                log_exc("kb retrieve")
            if ref:
                log("kb retrieve chars=%d" % len(ref))
                meta["source"] = "ref"
                stage("DeepSeek 解题中…")
                answer, usage = ask_vision(cfg, image_b64, image_size, reference=ref, cancelled=cancelled)
                meta["usage"] = usage
                return answer, meta
            log("kb miss (no qa match, no reference)")
        else:
            log("kb extract too short, skip knowledge")

    stage("DeepSeek 解题中…")
    answer, usage = ask_vision(cfg, image_b64, image_size, cancelled=cancelled)
    meta["usage"] = usage
    return answer, meta


# ---------------------------------------------------------------------------
# 界面
# ---------------------------------------------------------------------------

BG = "#141418"
CARD_BG = "#1B1B22"
CARD_BORDER = "#2E2E38"
FIELD_BG = "#26262F"
BG_BTN = "#2A2A33"
BG_BTN_HOVER = "#3A3A45"
ACCENT = "#8FA8FF"
ACCENT_BTN = "#4F6BED"
ACCENT_BTN_HOVER = "#617CFF"
DANGER = "#F0736A"
OK = "#5FD38D"
FG = "#F2F2F7"
FG_BODY = "#E4E4EE"
FG_DIM = "#9A9AA6"
FONT_FAMILY = "Microsoft YaHei UI"
MONITOR_LABELS = ["光标所在屏幕", "主屏", "全部屏幕"]
MONITOR_TO_MODE = {"光标所在屏幕": "cursor", "主屏": "primary", "全部屏幕": "all"}
MODE_TO_MONITOR = {v: k for k, v in MONITOR_TO_MODE.items()}
CAPTURE_SCOPE_LABELS = ["整屏（按上方监控屏幕）", "自定义框选区域"]
CAPTURE_SCOPE_TO_MODE = {"整屏（按上方监控屏幕）": "monitor", "自定义框选区域": "region"}
MODE_TO_CAPTURE_SCOPE = {v: k for k, v in CAPTURE_SCOPE_TO_MODE.items()}
SETTINGS_W, SETTINGS_H = 800, 900


class ScreenQAApp:
    def __init__(self, cfg: dict, show_window: bool = True):
        self.cfg = _LoadedConfig(normalize_config(cfg), getattr(cfg, "revision", None))
        self._show_on_start = show_window
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("ScreenQA — 设置")
        self.root.configure(bg=BG)
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.state = "idle"  # idle / busy / shown
        self.full_text = ""
        self.card_visible = False
        self._overlay_rect = None
        self._drag_off = None
        self._hotkey_pending = True
        self._active_hotkey = ""
        self._paused = False
        self._local_test = False
        self._gen = 0
        self._copy_reset_job = None
        self._alive = False
        self._stop_event = threading.Event()
        self._listener = None
        self.kb = None
        self._kb_files = []
        self._recording = None
        self._region = normalize_region(self.cfg.get("capture_region"))
        self._picking = False
        self._picker = None
        self._picker_canvas = None
        self._shot_img = None
        self._pick_start = None
        self._pick_rect_id = None
        self._pick_label_id = None
        self._pick_hint_text = ""
        self._pick_hint_text_id = None
        self._pick_cancel_fn = None
        self._apply_icon()
        self._build_overlay()
        self._build_settings()
        self._apply_overlay_style()
        self._listener = HotkeyListener(
            self.cfg["hotkey"],
            self._enqueue_hotkey,
            lambda spec: self.queue.put(("hotkey_ready", spec)),
            lambda msg: self.queue.put(("hotkey_error", msg)),
        )
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(40, self._poll_queue)
        self.root.update_idletasks()
        self._center_settings()
        self._refresh_kb()

    # ---- 图标 / 窗口位置 ----
    def _apply_icon(self):
        try:
            base = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else _script_dir()
            candidates = [
                base / "assets" / "screenqa.ico",
                _script_dir() / "assets" / "screenqa.ico",
            ]
            for icon in candidates:
                if icon.exists():
                    self.root.iconbitmap(default=str(icon))
                    break
        except Exception:
            pass

    def _center_settings(self):
        try:
            w, h = SETTINGS_W, SETTINGS_H
            sw = user32.GetSystemMetrics(SM_CXSCREEN)
            sh = user32.GetSystemMetrics(SM_CYSCREEN)
            x = max(0, (sw - w) // 2)
            y = max(20, (sh - h) // 2 - 20)
            self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))
            self.root.minsize(680, 560)
        except Exception:
            self.root.geometry("%dx%d" % (SETTINGS_W, SETTINGS_H))

    # ---- 悬浮胶囊 / 卡片 ----
    def _build_overlay(self):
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

        self.card = tk.Toplevel(self.root)
        self.card.withdraw()
        self.card.overrideredirect(True)
        self.card.configure(bg=BG)
        outer = tk.Frame(self.card, bg=BG)
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", padx=20, pady=(14, 4))
        title_lbl = tk.Label(
            header, text="DeepSeek 解析", bg=BG, fg=FG, font=(FONT_FAMILY, 13, "bold")
        )
        title_lbl.pack(side="left")
        # 拖动标题栏移动卡片（仿 Android 可拖动头部）
        for widget in (header, title_lbl):
            widget.bind("<ButtonPress-1>", self._card_drag_start, add="+")
            widget.bind("<B1-Motion>", self._card_drag_move, add="+")
        # pack(side="right") 先建的在最右：× 最右，视觉顺序为「复制 设置 收起 ×」
        self._mk_btn(header, "×", self.hide_all)
        self._mk_btn(header, "收起", self.collapse_card)
        self._mk_btn(header, "设置", self.show_settings)
        self.copy_btn = self._mk_btn(header, "复制", self._copy_text)
        self.card_text = tk.Text(
            outer,
            wrap="word",
            bg=BG,
            fg=FG_BODY,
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
        btn.bind("<Enter>", lambda _e: btn.configure(bg=BG_BTN_HOVER))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=BG_BTN))
        return btn

    def _apply_overlay_style(self):
        try:
            fs = int(self.cfg.get("font_size") or 11)
            self.card_text.configure(font=(FONT_FAMILY, fs), spacing3=max(3, fs // 3))
            self.pill_label.configure(font=(FONT_FAMILY, max(11, fs + 1)))
        except Exception:
            pass

    def _card_drag_start(self, event):
        try:
            self._drag_off = (event.x_root - self.card.winfo_x(), event.y_root - self.card.winfo_y())
        except Exception:
            self._drag_off = None

    def _card_drag_move(self, event):
        if not self._drag_off:
            return
        try:
            x = event.x_root - self._drag_off[0]
            y = event.y_root - self._drag_off[1]
            left, top, width, height = self._overlay_bounds()
            x = max(left, min(x, left + width - self.card.winfo_width()))
            y = max(top, min(y, top + height - self.card.winfo_height()))
            self.card.geometry("+%d+%d" % (x, y))
        except Exception:
            pass

    # ---- 设置窗口 ----
    def _build_settings(self):
        root = self.root
        # 顶部标题
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=26, pady=(18, 6))
        tk.Label(header, text="ScreenQA", bg=BG, fg=FG, font=(FONT_FAMILY, 17, "bold")).pack(side="left")
        tk.Label(
            header, text="v%s" % APP_VERSION, bg=BG, fg=FG_DIM, font=(FONT_FAMILY, 10)
        ).pack(side="left", padx=(10, 0), pady=(9, 0), anchor="s")
        self.hotkey_status = tk.Label(header, text="", bg=BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="e")
        self.pause_btn = self._button(header, "暂停识别", self.toggle_pause)
        self.pause_btn.configure(state="disabled")
        self.pause_btn.pack(side="right", padx=(12, 0))
        self.hotkey_status.pack(side="right", fill="x", expand=True, pady=(8, 0))
        self.hotkey_status.bind("<Configure>", lambda e: self.hotkey_status.configure(wraplength=max(80, e.width - 8)))

        # 底部固定操作栏
        bottom = tk.Frame(root, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=26, pady=(8, 14))
        self.status_label = tk.Label(
            bottom, text="", bg=BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="w", justify="left",
            wraplength=470,
        )
        self._button(bottom, "保存并应用", self.save_settings, kind="accent").pack(side="right")
        self._button(bottom, "退出程序", self.quit, kind="danger").pack(side="right", padx=(0, 10))
        self.status_label.pack(side="left", fill="x", expand=True)
        self.status_label.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(80, e.width - 8)))

        # 滚动区域
        scroll_wrap = tk.Frame(root, bg=BG)
        scroll_wrap.pack(fill="both", expand=True, padx=(26, 12), pady=(4, 0))
        self.canvas = tk.Canvas(scroll_wrap, bg=BG, highlightthickness=0, bd=0)
        vsb = tk.Scrollbar(
            scroll_wrap, orient="vertical", command=self.canvas.yview, width=10,
            bg=BG, troughcolor=BG, activebackground=BG_BTN, highlightthickness=0, bd=0, relief="flat",
        )
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", padx=(2, 0), pady=4)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self._inner_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind(
            "<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas.bind(
            "<Configure>", lambda e: self.canvas.itemconfigure(self._inner_id, width=e.width)
        )
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        tk.Label(
            self.inner,
            text="按全局热键截图 → DeepSeek 视觉读题 → 屏幕顶部胶囊显示答案；点胶囊展开解析。",
            bg=BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="w",
        ).pack(fill="x", padx=4, pady=(0, 10))

        self._build_api_section()
        self._build_trigger_section()
        self._build_kb_section()
        self._build_startup_section()

        tk.Label(
            self.inner,
            text="数据目录：%s   ·   日志：data\\screenqa-win.log   ·   关闭本窗口后仍在后台运行"
            % str(DATA_DIR),
            bg=BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="w", wraplength=700, justify="left",
        ).pack(fill="x", padx=4, pady=(4, 16))

    def _on_mousewheel(self, event):
        try:
            if event.widget.winfo_toplevel() is not self.root:
                return
            if isinstance(event.widget, (tk.Listbox, tk.Text)):
                return
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:
            pass

    def _section(self, title):
        card = tk.Frame(self.inner, bg=CARD_BG, highlightbackground=CARD_BORDER, highlightthickness=1)
        card.pack(fill="x", padx=4, pady=(0, 12))
        tk.Label(
            card, text=title, bg=CARD_BG, fg=ACCENT, font=(FONT_FAMILY, 11, "bold"), anchor="w",
        ).pack(fill="x", padx=18, pady=(12, 4))
        body = tk.Frame(card, bg=CARD_BG)
        body.pack(fill="x", padx=18, pady=(0, 12))
        return body

    def _row(self, parent, label, make_widget, label_width=12, ipady=4):
        row = tk.Frame(parent, bg=CARD_BG)
        row.pack(fill="x", pady=5)
        tk.Label(
            row, text=label, bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=label_width,
            anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        widget = make_widget(row)
        widget.pack(side="left", fill="x", expand=True, ipady=ipady)
        return row

    def _hint(self, parent, text, padx=0):
        lbl = tk.Label(
            parent, text=text, bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="w",
            justify="left", wraplength=680,
        )
        lbl.pack(fill="x", padx=(padx, 4), pady=(3, 2))
        return lbl

    def _entry(self, parent, var, width=30, show=None):
        return tk.Entry(
            parent, textvariable=var, width=width, show=show or "", bg=FIELD_BG, fg=FG,
            insertbackground=FG, relief="flat", highlightthickness=1, highlightbackground=CARD_BORDER,
            highlightcolor=ACCENT, font=(FONT_FAMILY, 10), bd=0, selectbackground=ACCENT_BTN,
            selectforeground="#FFFFFF",
        )

    def _spin(self, parent, var, lo, hi, step=1, width=8):
        return tk.Spinbox(
            parent, from_=lo, to=hi, increment=step, textvariable=var, width=width, justify="center",
            bg=FIELD_BG, fg=FG, buttonbackground=BG_BTN, insertbackground=FG, relief="flat",
            highlightthickness=1, highlightbackground=CARD_BORDER, highlightcolor=ACCENT,
            font=(FONT_FAMILY, 10), bd=0,
        )

    def _option_menu(self, parent, var, labels):
        om = tk.OptionMenu(parent, var, *labels)
        om.configure(
            bg=FIELD_BG, fg=FG, activebackground=BG_BTN, activeforeground=FG, relief="flat",
            highlightthickness=1, highlightbackground=CARD_BORDER, font=(FONT_FAMILY, 10),
            width=14, anchor="w", cursor="hand2", bd=0,
        )
        om["menu"].configure(
            bg=FIELD_BG, fg=FG, activebackground=ACCENT_BTN, activeforeground="#FFFFFF",
            font=(FONT_FAMILY, 10), bd=0, activeborderwidth=0,
        )
        return om

    def _check(self, parent, text, var):
        return tk.Checkbutton(
            parent, text=text, variable=var, bg=CARD_BG, fg=FG, selectcolor=FIELD_BG,
            activebackground=CARD_BG, activeforeground=FG, highlightthickness=0, bd=0,
            font=(FONT_FAMILY, 10), cursor="hand2", anchor="w",
        )

    def _button(self, parent, text, command, kind="normal"):
        if kind == "accent":
            bg, fg, hover = ACCENT_BTN, "#FFFFFF", ACCENT_BTN_HOVER
        elif kind == "danger":
            bg, fg, hover = "#3A2323", "#F9B3AE", "#4A2B2B"
        else:
            bg, fg, hover = BG_BTN, FG, BG_BTN_HOVER
        btn = tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg, activebackground=hover,
            activeforeground=fg, relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=(FONT_FAMILY, 10), padx=14, pady=6,
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    def _build_api_section(self):
        body = self._section("API 接口")
        self.var_api_key = tk.StringVar(value=self.cfg.get("api_key", ""))
        self.var_base_url = tk.StringVar(value=self.cfg.get("base_url", DEFAULT_CONFIG["base_url"]))
        self.var_model = tk.StringVar(value=self.cfg.get("model", DEFAULT_CONFIG["model"]))
        self.var_web_search = tk.BooleanVar(value=bool(self.cfg.get("web_search", True)))
        self.var_show_key = tk.BooleanVar(value=False)

        key_row = tk.Frame(body, bg=CARD_BG)
        key_row.pack(fill="x", pady=5)
        tk.Label(
            key_row, text="API Key", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self.entry_api_key = self._entry(key_row, self.var_api_key, show="*")
        self.entry_api_key.pack(side="left", fill="x", expand=True, ipady=4)
        tk.Checkbutton(
            key_row, text="显示", variable=self.var_show_key, command=self._toggle_key_show,
            bg=CARD_BG, fg=FG_DIM, selectcolor=FIELD_BG, activebackground=CARD_BG,
            activeforeground=FG, highlightthickness=0, bd=0, font=(FONT_FAMILY, 9), cursor="hand2",
        ).pack(side="left", padx=(8, 0))
        self.key_hint = self._hint(body, "")
        self._refresh_key_hint()

        self._row(body, "API 地址", lambda row: self._entry(row, self.var_base_url))
        model_row = tk.Frame(body, bg=CARD_BG)
        model_row.pack(fill="x", pady=5)
        tk.Label(
            model_row, text="视觉模型", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self._entry(model_row, self.var_model, width=22).pack(side="left", ipady=4)
        self._hint(body, "deepseek-flash 支持图片；deepseek-v4-pro 不支持图片输入，不要填它。")

        self._row(
            body, "联网搜索",
            lambda row: self._check(row, "允许在需要时联网搜索", self.var_web_search),
            ipady=0,
        )
        self._hint(body, "时效、地方政策、最新数据类题目模型可自行决定是否搜索；普通学科题通常不搜。")

        conn_row = tk.Frame(body, bg=CARD_BG)
        conn_row.pack(fill="x", pady=(6, 0))
        self.conn_btn = self._button(conn_row, "测试连接", self.test_connection)
        self.conn_btn.pack(side="left")
        self.conn_status = tk.Label(
            conn_row, text="未测试", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="w",
        )
        self.conn_status.pack(side="left", padx=(10, 0))

    def _build_trigger_section(self):
        body = self._section("触发与显示")
        self.var_hotkey = tk.StringVar(value=self.cfg.get("hotkey", DEFAULT_CONFIG["hotkey"]))
        self.var_monitor = tk.StringVar(value=MODE_TO_MONITOR.get(self.cfg.get("monitor"), "光标所在屏幕"))
        self.var_card_width = tk.StringVar(value=str(self.cfg.get("card_width", 820)))
        self.var_card_max_height = tk.StringVar(value=str(self.cfg.get("card_max_height", 0)))
        self.var_font_size = tk.StringVar(value=str(self.cfg.get("font_size", 11)))

        hk_row = tk.Frame(body, bg=CARD_BG)
        hk_row.pack(fill="x", pady=5)
        tk.Label(
            hk_row, text="全局热键", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self._entry(hk_row, self.var_hotkey, width=16).pack(side="left", ipady=4)
        self._button(hk_row, "录制", self.record_hotkey).pack(side="left", padx=(8, 0))
        self.test_btn = self._button(hk_row, "本地自检", self.toggle_local_test)
        self.test_btn.pack(side="left", padx=(8, 0))
        self._hint(body, "例：ctrl+alt+q / ctrl+shift+k / alt+f8（至少一个 ctrl/alt/shift/win 修饰键）。"
                        "也可以直接在上面的输入框里手动改。")

        self.activity_label = self._hint(body, "本次运行还未收到热键。自检期间按热键只检查截图，不保存图片、不上传。")
        self._row(body, "监控屏幕", lambda row: self._option_menu(row, self.var_monitor, MONITOR_LABELS), ipady=2)
        self._hint(body, "默认抓「光标所在屏幕」；有多个显示器时，想抓哪块就把鼠标移到哪块再按热键。")

        # ---- 自定义截屏选区 ----
        scope_default = (
            MODE_TO_CAPTURE_SCOPE["region"]
            if self.cfg.get("capture_mode") == "region"
            else MODE_TO_CAPTURE_SCOPE["monitor"]
        )
        self.var_capture_scope = tk.StringVar(value=scope_default)
        self._row(
            body, "截屏范围",
            lambda row: self._option_menu(row, self.var_capture_scope, CAPTURE_SCOPE_LABELS),
            ipady=2,
        )
        r_row = tk.Frame(body, bg=CARD_BG)
        r_row.pack(fill="x", pady=5)
        tk.Label(
            r_row, text="自定义选区", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self.region_label = tk.Label(
            r_row, text="", bg=CARD_BG, fg=FG, font=(FONT_FAMILY, 10), anchor="w",
        )
        self.region_label.pack(side="left", padx=(0, 12))
        self._button(r_row, "录制选区…", self.record_region).pack(side="left")
        self.clear_region_btn = self._button(r_row, "清除选区", self.clear_region)
        self.clear_region_btn.pack(side="left", padx=(8, 0))
        self._update_region_ui()
        self._hint(
            body,
            "整屏 = 按上方「监控屏幕」抓整屏；自定义选区 = 只识别你框出来的那一块，屏幕里有多道题或干扰文字时更好用。\n"
            "点「录制选区…」后屏幕会变暗：按住鼠标左键拖出题目所在的区域，松开即保存并生效；按 Esc 或点右键取消。\n"
            "框选时请让题目区域完整露出（别被设置窗口或其他窗口挡住）；选区保存在 config.json 里，重启后保留。",
        )

        w_row = tk.Frame(body, bg=CARD_BG)
        w_row.pack(fill="x", pady=5)
        tk.Label(
            w_row, text="卡片宽度", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self._spin(w_row, self.var_card_width, 400, 1600, 20).pack(side="left", ipady=3)
        tk.Label(w_row, text="px（400–1600，默认 820）", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 9)).pack(
            side="left", padx=(10, 0)
        )

        h_row = tk.Frame(body, bg=CARD_BG)
        h_row.pack(fill="x", pady=5)
        tk.Label(
            h_row, text="最大高度", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self._spin(h_row, self.var_card_max_height, 0, 2000, 50).pack(side="left", ipady=3)
        tk.Label(h_row, text="px（0 = 自动：屏幕高度的 62%；200–2000）", bg=CARD_BG, fg=FG_DIM,
                 font=(FONT_FAMILY, 9)).pack(side="left", padx=(10, 0))

        f_row = tk.Frame(body, bg=CARD_BG)
        f_row.pack(fill="x", pady=5)
        tk.Label(
            f_row, text="答案字号", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 10), width=12, anchor="w",
        ).pack(side="left", anchor="n", pady=5)
        self._spin(f_row, self.var_font_size, 8, 20, 1).pack(side="left", ipady=3)
        tk.Label(f_row, text="pt（8–20，默认 11）", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 9)).pack(
            side="left", padx=(10, 0)
        )
        self._hint(body, "「窗口大小」指的是屏幕顶部答案卡片/胶囊的尺寸：宽度、最大高度和字号。改完点「保存并应用」生效。")

    def _build_kb_section(self):
        body = self._section("本地知识库")
        self.var_kb_enabled = tk.BooleanVar(value=bool(self.cfg.get("kb_enabled", True)))
        self._row(
            body, "启用知识库",
            lambda row: self._check(row, "启用本地知识库", self.var_kb_enabled),
            ipady=0,
        )
        self._hint(body, "先用视觉接口读题，再在本地匹配。命中题库则直接显示答案，命中资料则将相关摘录随截图发给模型。")
        self.kb_status = tk.Label(
            body, text="", bg=CARD_BG, fg=FG_DIM, font=(FONT_FAMILY, 9), anchor="w", justify="left",
            wraplength=640,
        )
        self.kb_status.pack(fill="x", pady=(4, 4))

        list_wrap = tk.Frame(body, bg=CARD_BG)
        list_wrap.pack(fill="x", pady=(2, 6))
        self.kb_list = tk.Listbox(
            list_wrap, height=4, bg=FIELD_BG, fg=FG, selectbackground="#3D4A8A", selectforeground=FG,
            highlightthickness=1, highlightbackground=CARD_BORDER, bd=0, font=(FONT_FAMILY, 10),
            activestyle="none", exportselection=False,
        )
        self.kb_list.pack(fill="x", expand=True)
        kb_btns = tk.Frame(body, bg=CARD_BG)
        kb_btns.pack(fill="x", pady=(0, 4))
        self._button(kb_btns, "导入文件…", self.import_kb_files).pack(side="left")
        self._button(kb_btns, "删除选中", self.delete_kb_selected).pack(side="left", padx=(8, 0))
        self._button(kb_btns, "打开文件夹", self.open_kb_folder).pack(side="left", padx=(8, 0))
        self._button(kb_btns, "刷新", self.refresh_kb_clicked).pack(side="left", padx=(8, 0))
        self._hint(
            body,
            "题库：每行一题，`题目<TAB>答案`、`题目|答案`、`题目=>答案` 或 `题目 答案：xxx`，命中后直接返回\n"
            "资料：任意 .txt / .md 文件，自动切段检索，命中后作为参考交给模型作答\n"
            "文件保存在程序旁边的 data\\kb 文件夹里，会跟着 U 盘一起拷走；支持中文文件名",
        )

    def _build_startup_section(self):
        body = self._section("启动与后台")
        self.var_autostart = tk.BooleanVar(value=is_autostart_enabled())
        self._row(
            body, "开机自启动",
            lambda row: self._check(row, "登录后自动在后台启动", self.var_autostart),
            ipady=0,
        )
        self._hint(
            body,
            "· 关闭本窗口（×）只是隐藏到后台，热键继续有效；要完全退出请点下方「退出程序」。\n"
            "· 再次双击 ScreenQA.exe（或再次运行本程序）会重新打开这个设置窗口。\n"
            "· 整个文件夹（ScreenQA.exe + data\\）可以拷到 U 盘里随时使用；换电脑后需重填密钥和设置自启动。",
        )

    def _refresh_key_hint(self):
        if self.cfg.get("_config_error"):
            self.key_hint.configure(text="配置读取或迁移失败。截屏已停用，请保留原配置并检查格式、密钥和目录权限。", fg=DANGER)
        elif self.cfg.get("_credential_error"):
            self.key_hint.configure(text="密钥读取或迁移失败。原文件已保留，联网已停用。请检查账户、API 地址和文件，或重新输入密钥并保存。", fg=DANGER)
        elif _runtime_overrides().get("api_key"):
            self.key_hint.configure(text="环境变量中的密钥只在本次运行生效，不写入配置。", fg=FG_DIM)
        else:
            self.key_hint.configure(text="密钥由当前 Windows 账户加密保存。换电脑或账户后请重新输入。", fg=FG_DIM)

    def _toggle_key_show(self):
        if self.state == "busy" or self._picking:
            self.var_show_key.set(False)
        self.entry_api_key.configure(show="" if self.var_show_key.get() else "*")

    def _refresh_kb(self):
        self.kb = open_kb()
        info = kb_stats(self.kb)
        self._kb_files = info["files"]
        try:
            self.kb_list.delete(0, "end")
            for item in info["files"]:
                name = kb_file_name(item)
                if isinstance(item, dict) and item.get("size") is not None:
                    self.kb_list.insert("end", "%s   (%s B)" % (name, item.get("size")))
                else:
                    self.kb_list.insert("end", name)
        except Exception:
            log_exc("refresh kb list")
        if KnowledgeBase is None:
            text = "知识库模块 knowledge.py 缺失，知识库不可用。"
        elif not info["files"]:
            text = "知识库为空：点「导入文件…」，或把 .txt / .md 放到 data\\kb 文件夹（路径：%s）" % str(KB_DIR)
        else:
            text = "已加载 %d 个文件 · 题库 %d 条 · 资料 %d 段%s" % (
                len(info["files"]), info["qas"], info["chunks"],
                "" if self.cfg.get("kb_enabled", True) else "（当前未启用）",
            )
        try:
            self.kb_status.configure(text=text)
        except Exception:
            pass

    def refresh_kb_clicked(self):
        self.kb = open_kb()
        if self.kb is not None and hasattr(self.kb, "reload"):
            try:
                self.kb.reload()
            except Exception:
                log_exc("kb reload")
        self._refresh_kb()
        self._set_status("知识库已刷新", "ok")

    def import_kb_files(self):
        try:
            paths = filedialog.askopenfilenames(
                parent=self.root, title="选择知识库文件（.txt / .md）",
                filetypes=[("文本文件", "*.txt *.md *.text"), ("所有文件", "*.*")],
            )
        except Exception:
            paths = ()
        if not paths:
            return
        try:
            KB_DIR.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self._set_status("无法创建知识库目录：%s" % exc, "error")
            return
        added = 0
        for p in paths:
            try:
                src = Path(p)
                if (src.is_symlink() or not src.is_file() or src.suffix.lower() not in TEXT_EXTENSIONS
                        or src.stat().st_size > MAX_FILE_BYTES):
                    continue
                dest = KB_DIR / src.name
                idx = 2
                with src.open("rb") as source:
                    data = source.read(MAX_FILE_BYTES + 1)
                if len(data) > MAX_FILE_BYTES:
                    continue
                while True:
                    try:
                        output = dest.open("xb")
                        break
                    except FileExistsError:
                        dest = KB_DIR / ("%s (%d)%s" % (src.stem, idx, src.suffix))
                        idx += 1
                try:
                    with output:
                        output.write(data)
                except OSError:
                    dest.unlink(missing_ok=True)
                    raise
                added += 1
            except Exception:
                log_exc("import kb file")
        log("kb import: %d file(s)" % added)
        self._refresh_kb()
        skipped = len(paths) - added
        message = "已导入 %d 个文件到知识库" % added
        if skipped:
            message += "，跳过 %d 个。仅支持可读取且不超过 2 MB 的 txt、md、text 文件。" % skipped
        self._set_status(message, "ok" if added else "error")

    def delete_kb_selected(self):
        try:
            selection = list(self.kb_list.curselection())
        except Exception:
            selection = []
        if not selection:
            self._set_status("请先在列表里选中要删除的文件", "error")
            return
        if not messagebox.askyesno("删除知识库文件", "确定删除所选的 %d 个本地文件？无法撤销。" % len(selection),
                                   parent=self.root):
            return
        removed = 0
        for idx in sorted(selection, reverse=True):
            if 0 <= idx < len(self._kb_files):
                name = kb_file_name(self._kb_files[idx])
                if not name:
                    continue
                try:
                    target = KB_DIR / name
                    if (target.name == name and target.suffix.lower() in TEXT_EXTENSIONS
                            and not target.is_symlink() and target.is_file()
                            and target.resolve().parent == KB_DIR.resolve()):
                        target.unlink()
                        removed += 1
                    else:
                        log("refused invalid kb deletion")
                except Exception:
                    log_exc("delete kb file")
        log("kb delete: %d file(s)" % removed)
        self._refresh_kb()
        if removed:
            self._set_status("已删除 %d 个文件" % removed, "ok")
        else:
            self._set_status("没有删除任何文件", "error")

    def open_kb_folder(self):
        try:
            KB_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(KB_DIR))
        except Exception as exc:
            self._set_status("无法打开知识库文件夹：%s" % exc, "error")

    # ---- 热键录制 ----
    def record_hotkey(self):
        if self._recording is not None:
            try:
                self._recording.destroy()
            except Exception:
                pass
        dlg = tk.Toplevel(self.root)
        self._recording = dlg
        dlg.title("录制热键")
        dlg.configure(bg=BG)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        try:
            dlg.grab_set()
        except Exception:
            pass
        w, h = 460, 190
        try:
            self.root.update_idletasks()
            x = self.root.winfo_rootx() + max(20, (self.root.winfo_width() - w) // 2)
            y = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - h) // 2)
            dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
        except Exception:
            dlg.geometry("%dx%d" % (w, h))
        tk.Label(dlg, text="请按下新的热键组合", bg=BG, fg=FG, font=(FONT_FAMILY, 13, "bold")).pack(
            pady=(22, 6)
        )
        self._rec_label = tk.Label(dlg, text="等待按键…", bg=BG, fg=ACCENT, font=(FONT_FAMILY, 11))
        self._rec_label.pack(pady=(0, 4))
        tk.Label(
            dlg, text="至少包含一个 ctrl / alt / shift 修饰键；按 Esc 取消", bg=BG, fg=FG_DIM,
            font=(FONT_FAMILY, 9),
        ).pack(pady=(0, 8))

        def on_key(event):
            sym = event.keysym
            low = sym.lower()
            state = int(getattr(event, "state", 0))
            mods = []
            if state & 0x0004:
                mods.append("ctrl")
            if (state & 0x20000) or (state & 0x0008):
                mods.append("alt")
            if state & 0x0001:
                mods.append("shift")
            if state & 0x0040:
                mods.append("win")
            if low in ("control_l", "control_r", "alt_l", "alt_r", "shift_l", "shift_r",
                       "win_l", "win_r", "super_l", "super_r", "meta_l", "meta_r",
                       "caps_lock", "num_lock"):
                names = []
                if state & 0x0004:
                    names.append("Ctrl")
                if (state & 0x20000) or (state & 0x0008):
                    names.append("Alt")
                if state & 0x0001:
                    names.append("Shift")
                self._rec_label.configure(text="已按：" + ("+".join(names) if names else "修饰键") + " …")
                return
            if low in ("escape",):
                self._close_recording()
                return
            key = None
            if len(low) == 1 and low.isalnum():
                key = low
            elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low):
                key = low
            else:
                special = {
                    "space": "space", "tab": "tab", "return": "enter", "enter": "enter",
                    "backspace": "backspace", "delete": "delete", "insert": "insert",
                    "home": "home", "end": "end", "prior": "pageup", "next": "pagedown",
                    "left": "left", "up": "up", "right": "right", "down": "down",
                    "pause": "pause", "print": "printscreen", "printscreen": "printscreen",
                }
                key = special.get(low)
            if not key:
                self._rec_label.configure(text="不支持的键，请换字母 / 数字 / F 键")
                return
            spec = "+".join(mods + [key])
            try:
                parse_hotkey(spec)
            except ValueError as exc:
                self._rec_label.configure(text=str(exc))
                return
            self.var_hotkey.set(spec)
            self._close_recording()

        dlg.bind("<KeyPress>", on_key)
        dlg.protocol("WM_DELETE_WINDOW", self._close_recording)
        dlg.focus_force()
        try:
            dlg.after(100, dlg.focus_force)
        except Exception:
            pass

    def _close_recording(self):
        dlg = self._recording
        self._recording = None
        try:
            if dlg is not None:
                try:
                    dlg.grab_release()
                except Exception:
                    pass
                dlg.destroy()
        except Exception:
            pass

    # ---- 自定义截屏选区（录制） ----
    def _update_region_ui(self):
        try:
            reg = self._region
            if reg:
                self.region_label.configure(text="x=%d, y=%d，宽 %d × 高 %d" % tuple(reg), fg=FG)
            else:
                self.region_label.configure(text="未设置（点右侧录制）", fg=FG_DIM)
            self.clear_region_btn.configure(state="normal" if reg else "disabled")
        except Exception:
            pass

    def _restore_settings_window(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def record_region(self):
        """隐藏设置窗口并进入全屏框选模式：拖出题目区域，松开保存。"""
        if self._picking:
            return
        if self._paused or self.state == "busy":
            self._set_status("请先恢复识别或等待当前任务结束，再录制选区。", "info")
            return
        self.var_show_key.set(False)
        self._toggle_key_show()
        self._picking = True
        log("region pick started")
        try:
            self.hide_all()
            self.root.withdraw()
            self.root.update()
        except Exception:
            pass
        try:
            self.root.after(150, self._open_region_picker)
        except Exception:
            self._picking = False
            self._restore_settings_window()

    def _open_region_picker(self):
        if not self._picking:
            return
        try:
            vx1, vy1, vx2, vy2 = virtual_screen_rect()
            vw, vh = max(1, vx2 - vx1), max(1, vy2 - vy1)
            self._shot_img = None
            if ImageTk is None:
                raise CaptureError("无法显示选区预览，请检查 Pillow 的 Tk 支持。")
            from PIL import ImageEnhance
            with grab_checked((vx1, vy1, vx2, vy2)) as shot:
                self._shot_img = ImageTk.PhotoImage(ImageEnhance.Brightness(shot).enhance(0.42))
            picker = tk.Toplevel(self.root)
            self._picker = picker
            picker.overrideredirect(True)
            picker.configure(bg="#0B0B0F")
            picker.attributes("-topmost", True)
            # 覆盖整个虚拟桌面（多显示器时 left/top 可能为负；Tk 的 "+-1920+0" 写法可用）
            picker.geometry("%dx%d+%d+%d" % (vw, vh, vx1, vy1))
            canvas = tk.Canvas(picker, bg="#0B0B0F", highlightthickness=0, bd=0, cursor="crosshair")
            canvas.pack(fill="both", expand=True)
            self._picker_canvas = canvas
            self._pick_start = None
            self._pick_rect_id = None
            self._pick_label_id = None
            self._pick_hint_text_id = None
            if self._shot_img is not None:
                canvas.create_image(0, 0, anchor="nw", image=self._shot_img)
            # 顶部提示条
            hint = "拖动框选 · 松开完成 · Esc / 右键取消 · 60 秒后自动退出"
            try:
                f = tkfont.Font(family=FONT_FAMILY, size=12, weight="bold")
                tw = f.measure(hint)
            except Exception:
                tw = 460
            hx1 = max(12, (vw - tw) // 2 - 22)
            hx2 = min(vw - 12, hx1 + tw + 44)
            canvas.create_rectangle(hx1, 14, hx2, 58, fill="#141418", outline=ACCENT_BTN, width=1)
            self._pick_hint_text = hint
            self._pick_hint_text_id = canvas.create_text(
                (hx1 + hx2) // 2, 36, text=hint, fill=FG, font=(FONT_FAMILY, 12, "bold"),
            )
            # 已有选区：用虚线标出来，方便对照重画
            if self._region:
                ex, ey, ew, eh = self._region
                canvas.create_rectangle(
                    ex - vx1, ey - vy1, ex - vx1 + ew, ey - vy1 + eh,
                    outline=FG, width=2, dash=(6, 4),
                )
            canvas.create_rectangle(8, 8, vw - 8, vh - 8, outline="#3A3A45", width=1)

            def on_press(event):
                try:
                    self._pick_start = (
                        max(0, min(vw - 1, int(event.x))),
                        max(0, min(vh - 1, int(event.y))),
                    )
                    if self._pick_rect_id is not None:
                        canvas.delete(self._pick_rect_id)
                    if self._pick_label_id is not None:
                        canvas.delete(self._pick_label_id)
                    x, y = self._pick_start
                    self._pick_rect_id = canvas.create_rectangle(
                        x, y, x + 1, y + 1, outline="#FFFFFF", width=3,
                    )
                    self._pick_label_id = canvas.create_text(
                        x + 8, y + 8, anchor="nw", text="", fill="#FFFFFF",
                        font=(FONT_FAMILY, 10, "bold"),
                    )
                except Exception:
                    log_exc("region pick press")

            def on_motion(event):
                if self._pick_start is None:
                    return
                try:
                    x0, y0 = self._pick_start
                    x1 = max(0, min(vw, int(event.x)))
                    y1 = max(0, min(vh, int(event.y)))
                    left, top = min(x0, x1), min(y0, y1)
                    right, bottom = max(x0, x1), max(y0, y1)
                    canvas.coords(self._pick_rect_id, left, top, right, bottom)
                    w, h = right - left, bottom - top
                    lx = min(vw - 110, left + 8)
                    ly = top + 8 if top + 8 + 20 < vh else max(0, top - 24)
                    canvas.coords(self._pick_label_id, lx, ly)
                    canvas.itemconfigure(self._pick_label_id, text="%d × %d" % (w, h))
                except Exception:
                    log_exc("region pick motion")

            def on_release(event):
                if self._pick_start is None:
                    return
                try:
                    x0, y0 = self._pick_start
                    x1 = max(0, min(vw, int(event.x)))
                    y1 = max(0, min(vh, int(event.y)))
                    w, h = abs(x1 - x0), abs(y1 - y0)
                    if w < 24 or h < 24:
                        self._pick_start = None
                        try:
                            canvas.itemconfigure(
                                self._pick_hint_text_id, text="区域太小（至少 24×24），请重新拖动框选"
                            )
                        except Exception:
                            pass
                        try:
                            picker.after(1600, self._reset_pick_hint)
                        except Exception:
                            pass
                        return
                    rx = min(x0, x1)
                    ry = min(y0, y1)
                    region = [vx1 + rx, vy1 + ry, w, h]
                    self._close_picker()
                    self._on_region_picked(region)
                except Exception:
                    log_exc("region pick release")

            def cancel(_event=None):
                if not self._picking:
                    return "break"
                log("region pick cancelled")
                self._close_picker()
                self._picking = False
                self._restore_settings_window()
                try:
                    self._set_status("已取消框选（未改动现有选区）", "info")
                except Exception:
                    pass
                return "break"

            self._pick_cancel_fn = cancel
            canvas.bind("<ButtonPress-1>", on_press)
            canvas.bind("<B1-Motion>", on_motion)
            canvas.bind("<ButtonRelease-1>", on_release)
            canvas.bind("<ButtonPress-3>", cancel)
            picker.bind("<ButtonPress-3>", cancel)
            picker.bind("<Escape>", cancel)
            canvas.bind("<Escape>", cancel)
            picker.protocol("WM_DELETE_WINDOW", cancel)
            picker.after(60000, cancel)
            picker.focus_set()
        except Exception as exc:
            log("region picker failed: %s" % type(exc).__name__)
            self._close_picker()
            self._picking = False
            self._restore_settings_window()
            self._set_status(str(exc) if isinstance(exc, CaptureError) else "选区预览失败，请重试。", "error")

    def _reset_pick_hint(self):
        try:
            c = self._picker_canvas
            if c is not None and c.winfo_exists():
                c.itemconfigure(self._pick_hint_text_id, text=self._pick_hint_text or "")
        except Exception:
            pass

    def _close_picker(self):
        p = self._picker
        self._pick_cancel_fn = None
        self._picker = None
        self._picker_canvas = None
        self._pick_start = None
        self._pick_rect_id = None
        self._pick_label_id = None
        self._pick_hint_text_id = None
        try:
            if p is not None:
                p.destroy()
        except Exception:
            pass
        self._shot_img = None

    def _on_region_picked(self, region):
        self._picking = False
        reg = valid_screen_region(region)
        self._restore_settings_window()
        if reg is None:
            self._set_status("框选区域太小或无效，请重新录制", "error")
            return
        self._region = reg
        self.var_capture_scope.set(CAPTURE_SCOPE_LABELS[1])
        self._update_region_ui()
        self._apply_region_config("选区已保存并生效：x=%d, y=%d，宽 %d × 高 %d" % tuple(reg))

    def _persist(self, cfg, **options):
        revision = save_config(cfg, expected_revision=getattr(self.cfg, "revision", None), **options)
        return _LoadedConfig(cfg, revision)

    def _apply_saved_config(self, cfg):
        # A queued keypress must never run against a different capture scope
        # or endpoint. In-flight work also uses a snapshot of these settings.
        boundaries = ("capture_mode", "capture_region", "monitor", "api_key", "base_url",
                      "model", "kb_enabled", "web_search", "max_width")
        if any(self.cfg.get(name) != cfg.get(name) for name in boundaries):
            if self.state == "busy":
                self.hide_all()
            else:
                self._gen += 1
        self.cfg = cfg

    def _apply_region_config(self, status_text):
        try:
            mode = CAPTURE_SCOPE_TO_MODE.get(self.var_capture_scope.get(), "monitor")
            cfg = normalize_config(dict(self.cfg, capture_mode=mode, capture_region=self._region))
            cfg = self._persist(cfg)
            self._apply_saved_config(cfg)
            if cfg["capture_mode"] == "region":
                self._set_status(status_text + "（按热键只识别这块选区）", "ok")
            else:
                self._set_status(status_text, "ok")
            log("capture region saved: mode=%s region=%s" % (cfg["capture_mode"], cfg["capture_region"]))
        except Exception as exc:
            log_exc("save capture region")
            self._region = self.cfg["capture_region"]
            self.var_capture_scope.set(MODE_TO_CAPTURE_SCOPE[self.cfg["capture_mode"]])
            self._update_region_ui()
            self._set_status("保存选区失败：%s" % exc, "error")

    def clear_region(self):
        if self._picking or not self._region:
            return
        self._region = None
        self.var_capture_scope.set(CAPTURE_SCOPE_LABELS[0])
        self._update_region_ui()
        self._apply_region_config("已清除自定义选区：恢复按上方「监控屏幕」整屏识别")

    # ---- 表单 / 保存 / 测试 ----
    def _collect_form(self) -> dict:
        try:
            card_width = int(str(self.var_card_width.get()).strip())
            max_h = int(str(self.var_card_max_height.get()).strip() or "0")
            font_size = int(str(self.var_font_size.get()).strip())
        except ValueError:
            raise ValueError("卡片宽度 / 最大高度 / 字号请填写整数")
        if not (400 <= card_width <= 1600):
            raise ValueError("卡片宽度应在 400–1600 之间")
        if max_h != 0 and not (200 <= max_h <= 2000):
            raise ValueError("最大高度应为 0（自动）或 200–2000 之间")
        if not (8 <= font_size <= 20):
            raise ValueError("字号应在 8–20 之间")
        scope_mode = CAPTURE_SCOPE_TO_MODE.get(self.var_capture_scope.get(), "monitor")
        if scope_mode == "region" and not self._region:
            raise ValueError("还没有录制选区：请点「录制选区…」框选要识别的区域，或把截屏范围改回「整屏」")
        cfg = dict(self.cfg)
        cfg.update(
            {
                "api_key": self.var_api_key.get().strip(),
                "base_url": self.var_base_url.get().strip() or DEFAULT_CONFIG["base_url"],
                "model": self.var_model.get().strip() or DEFAULT_CONFIG["model"],
                "web_search": bool(self.var_web_search.get()),
                "hotkey": self.var_hotkey.get().strip().lower(),
                "monitor": MONITOR_TO_MODE.get(self.var_monitor.get(), "cursor"),
                "capture_mode": scope_mode,
                "capture_region": self._region,
                "card_width": card_width,
                "card_max_height": max_h,
                "font_size": font_size,
                "kb_enabled": bool(self.var_kb_enabled.get()),
                "autostart": bool(self.var_autostart.get()),
            }
        )
        try:
            completion_url(cfg["base_url"])
        except UserError as exc:
            raise ValueError(str(exc)) from None
        return normalize_config(cfg)

    def save_settings(self):
        if self._hotkey_pending:
            self._set_status("正在更新热键，请稍后再保存。", "info")
            return
        try:
            cfg = self._collect_form()
        except ValueError as exc:
            self._set_status("保存失败：%s" % exc, "error")
            return
        try:
            parse_hotkey(cfg["hotkey"])
        except ValueError as exc:
            self._set_status("热键不合法：%s（例：ctrl+alt+q）" % exc, "error")
            return
        # 开机自启动
        want = bool(cfg["autostart"])
        actual = is_autostart_enabled()
        if want != actual:
            ok, msg = set_autostart(want)
            if not ok:
                self.var_autostart.set(actual)
                self._set_status(msg, "error")
                return
            log("autostart=%s" % want)
        cfg["autostart"] = want
        requested = cfg["hotkey"]
        switch = not self._paused and requested != self._active_hotkey
        if switch:
            # 只有在收到注册成功的回执后才持久化新热键。
            cfg["hotkey"] = self.cfg["hotkey"]
        try:
            cfg = self._persist(cfg, replace_unreadable=bool(self.cfg.get("_credential_error")))
        except Exception as exc:
            message = "保存配置失败：%s" % exc
            if want != actual:
                restored, _ = set_autostart(actual)
                self.var_autostart.set(actual if restored else is_autostart_enabled())
                if not restored:
                    message += "。启动项未能恢复，请核对当前开机自启动状态。"
            self._set_status(message, "error")
            return
        cfg.pop("_credential_error", None)
        cfg.pop("_config_error", None)
        self._apply_saved_config(cfg)
        self._refresh_key_hint()
        self.var_show_key.set(False)
        self._toggle_key_show()
        self._apply_overlay_style()
        self._refresh_kb()
        self._set_status("已保存并应用 ✓", "ok")
        log(
            "settings saved: hotkey=%s monitor=%s web_search=%s card_width=%s "
            "card_max_height=%s font_size=%s capture_mode=%s capture_region=%s "
            "kb_enabled=%s autostart=%s api_key=%s"
            % (
                cfg["hotkey"], cfg["monitor"], cfg["web_search"],
                cfg["card_width"], cfg["card_max_height"], cfg["font_size"],
                cfg["capture_mode"], cfg["capture_region"],
                cfg["kb_enabled"], cfg["autostart"], "set" if cfg["api_key"] else "missing",
            )
        )
        if switch:
            self._switch_hotkey(requested)
        elif self._paused:
            self._set_status("已保存。当前仍暂停，恢复识别时将注册热键。", "info")
        elif not cfg["api_key"]:
            self._set_status("已保存。尚未填写 API Key，可使用本地自检。", "info")

    def test_connection(self):
        try:
            cfg = self._collect_form()
        except ValueError as exc:
            self._set_status("无法测试：%s" % exc, "error")
            return
        try:
            parse_hotkey(cfg["hotkey"])
        except ValueError as exc:
            self._set_status("热键不合法：%s" % exc, "error")
            return
        if not cfg["api_key"]:
            self._set_status("请先填写 API Key", "error")
            return
        self.conn_btn.configure(state="disabled")
        self.conn_status.configure(text="正在测试…", fg=FG_DIM)
        self._set_status("正在测试 API 连接…", "info")

        def worker():
            try:
                t0 = time.time()
                messages = [{"role": "user", "content": "请只回答：OK"}]
                content, finish, usage = call_chat(
                    cfg, messages, tools=None, max_tokens=64, timeout=30.0,
                    thinking={"type": "disabled"},
                )
                ms = (time.time() - t0) * 1000
                self.queue.put(("conn_ok", ms, (content or "").strip()[:20]))
            except Exception as exc:
                log("connection failed: %s" % type(exc).__name__)
                self.queue.put(("conn_err", friendly_error(exc)))

        threading.Thread(target=worker, name="screenqa-conn-test", daemon=True).start()

    # ---- 状态栏 ----
    def _set_status(self, text: str, kind: str = "info"):
        color = {"ok": OK, "error": DANGER, "info": FG_DIM}.get(kind, FG_DIM)
        try:
            self.status_label.configure(text=text, fg=color)
        except Exception:
            pass
        try:
            self.conn_status  # noqa: B018 - 确保已构建
        except Exception:
            pass

    def _set_hotkey_status(self, text: str, kind: str = "info"):
        color = {"ok": OK, "error": DANGER, "info": FG_DIM}.get(kind, FG_DIM)
        try:
            self.hotkey_status.configure(text=text, fg=color)
        except Exception:
            pass

    def _switch_hotkey(self, spec):
        self._hotkey_pending = True
        self.pause_btn.configure(state="disabled")
        self._set_status("正在注册热键…" if spec else "正在释放热键…")
        self._listener.reload(spec)

    def _refresh_hotkey_status(self):
        self.pause_btn.configure(text="恢复识别" if self._paused else "暂停识别", state="normal")
        self.test_btn.configure(text="结束自检" if self._local_test else "本地自检",
                                state="disabled" if self._paused else "normal")
        if self._paused:
            self._set_hotkey_status("已暂停 · 热键已释放")
        elif not self._active_hotkey:
            self._set_hotkey_status("热键未生效", "error")
        else:
            mode = "本地自检" if self._local_test else "热键已注册"
            self._set_hotkey_status("%s · %s" % (mode, hotkey_label(self._active_hotkey)), "ok")

    def toggle_pause(self):
        if self._hotkey_pending:
            return
        if not self._paused:
            self.hide_all()
        self._switch_hotkey(self.cfg["hotkey"] if self._paused else "")

    def toggle_local_test(self):
        if self._paused or self._hotkey_pending or not self._active_hotkey:
            self._set_status("请先恢复识别并确认热键已注册。", "error")
            return
        if self.state == "busy":
            self._set_status("请等待本次操作完成，再切换自检模式。")
            return
        self.hide_all()
        self._local_test = not self._local_test
        self._refresh_hotkey_status()
        if self._local_test:
            self._activity("自检中，请按 %s。只检查已保存的截屏范围，不上传。"
                           % hotkey_label(self._active_hotkey))
        else:
            self._activity("自检已结束。按热键将恢复正常识别并发送截图。")

    def _activity(self, text, kind="info"):
        message = "%s  %s" % (time.strftime("%H:%M:%S"), text)
        self.activity_label.configure(text=message, fg={"ok": OK, "error": DANGER}.get(kind, FG_DIM))
        self._set_status(message, kind)

    # ---- 线程 → 主线程消息 ----
    def _enqueue_hotkey(self):
        # Called from the Win32 thread. Only inspect flags, never touch Tk here.
        if getattr(self, "_recording", None) is not None or self._picking:
            return
        # 记录按键时的模式，避免自检期间入队的按键在退出自检后发起请求。
        self.queue.put(("hotkey", self._local_test, self._gen))

    def _poll_queue(self):
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "hotkey":
                    if len(item) < 3 or item[2] == self._gen:
                        self.trigger(item[1])
                elif kind == "hotkey_ready":
                    spec = self._active_hotkey = item[1]
                    self._hotkey_pending = False
                    self._paused = not spec
                    self._refresh_hotkey_status()
                    if not spec:
                        log("hotkey released")
                        self._set_status("本次运行已暂停。已发出的请求无法撤回，后续结果不会弹出。")
                        continue
                    log("hotkey registered: %s" % hotkey_label(spec))
                    self._set_status("热键已注册：%s" % hotkey_label(spec), "ok")
                    if spec != self.cfg["hotkey"]:
                        self.cfg["hotkey"] = spec
                        try:
                            self.cfg = self._persist(self.cfg)
                        except (OSError, UserError):
                            self._set_status("热键已生效，但写入配置失败。请检查目录写入权限。", "error")
                elif kind == "hotkey_error":
                    msg = item[1] if len(item) > 1 else "热键不可用"
                    log("hotkey registration failed")
                    self._hotkey_pending = False
                    self._refresh_hotkey_status()
                    if not self.root.winfo_viewable():
                        self.show_settings()
                    if self._active_hotkey:
                        msg += " 当前仍为 %s。" % hotkey_label(self._active_hotkey)
                    self._set_status(msg, "error")
                elif kind == "show_settings":
                    self.show_settings()
                elif kind == "thinking":
                    gen = item[1]
                    if gen == self._gen and self.state == "busy":
                        self._overlay_rect = item[2]
                        if self.card_visible:
                            self.full_text = item[3]
                            self._fill_card()
                        else:
                            self._show_pill(item[3])
                elif kind == "capture_status":
                    _, gen, message, level = item
                    if gen == self._gen:
                        self.state = "idle"
                        self._activity(message, level)
                elif kind == "answer":
                    gen, answer = item[1], item[2]
                    if gen != self._gen:
                        continue
                    self.state = "shown"
                    self.full_text = (answer or "").strip()
                    self._render_result()
                    self._activity("识别完成，已更新答案窗口。", "ok")
                    log("answer shown")
                elif kind == "error":
                    gen, message = item[1], item[2]
                    if gen != self._gen:
                        continue
                    self._activity("已收到热键，识别失败。请查看错误提示。", "error")
                    self._show_error(message)
                elif kind == "conn_ok":
                    ms, reply = item[1], item[2]
                    self.conn_btn.configure(state="normal")
                    self.conn_status.configure(text="连接正常（%.0f ms）" % ms, fg=OK)
                    self._set_status("API 连接正常 ✓ 返回：%s" % (reply or "OK"), "ok")
                    log("connection ok %.0fms" % ms)
                elif kind == "conn_err":
                    self.conn_btn.configure(state="normal")
                    self.conn_status.configure(text="连接失败", fg=DANGER)
                    self._set_status("连接失败：%s" % item[1], "error")
        except queue.Empty:
            pass
        except Exception:
            log_exc("poll_queue")
        if self._alive:
            self.root.after(40, self._poll_queue)

    # ---- 热键触发 ----
    def trigger(self, local_test=False):
        if self._paused or self._hotkey_pending or not self._active_hotkey:
            return
        if self._picking or getattr(self, "_recording", None) is not None:
            log("hotkey ignored: recording settings")
            return
        if getattr(self, "var_show_key", None) is not None and self.var_show_key.get():
            self.var_show_key.set(False)
            self._toggle_key_show()
            self._activity("已隐藏 API Key 并跳过本次截屏。请确认页面内容后重试。", "info")
            return
        if self.state == "busy":
            log("hotkey ignored: busy")
            return
        local_test = local_test or self._local_test
        log("hotkey received: %s" % ("local test" if local_test else "recognition"))
        if not local_test and self.cfg.get("_credential_error"):
            self._activity("密钥不可用，已跳过截屏。", "error")
            self._show_error("密钥读取或迁移失败，请打开设置重新输入密钥，或使用本地自检。")
            return
        if not local_test and not self.cfg["api_key"]:
            self._activity("已收到热键，未配置 API Key。可先使用本地自检。", "error")
            self._show_error("请先打开设置填写 API Key，或开启「本地自检」。")
            return
        self._activity("已收到热键，正在检查截图…" if local_test else "已收到热键，正在截图…")
        self._gen += 1
        gen = self._gen
        self._overlay_rect = None
        self.state = "busy"
        self.full_text = ""
        self.pill.withdraw()
        self.card.withdraw()
        self.card_visible = False
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        t = threading.Thread(target=self._worker, args=(gen, dict(self.cfg), local_test),
                             name="screenqa-request", daemon=True)
        t.start()

    def _worker(self, gen: int, cfg: dict, local_test: bool):
        def cancelled():
            return gen != self._gen

        try:
            time.sleep(0.16)
            if cancelled():
                return
            t0 = time.time()
            if local_test:
                rect, _ = capture_target_rect(cfg)
                with grab_checked(rect) as img:
                    msg = "自检收到热键，截到 %d × %d 像素，未上传。" % img.size
                self.queue.put(("capture_status", gen, msg, "ok"))
                log("local test: capture ok")
                return
            b64, size, nbytes, rect = capture_screen(cfg)
            if cancelled():
                return
            is_region = str(cfg.get("capture_mode") or "monitor") == "region"
            # 选区模式下，胶囊/卡片显示在选区所在显示器的顶部（不遮住选区本身）
            overlay_rect = monitor_for_rect(rect) if is_region else rect
            log("captured %dx%d jpeg=%d bytes rect=%s mode=%s display_rect=%s (%.0fms)" % (
                size[0], size[1], nbytes, rect, "region" if is_region else "monitor",
                overlay_rect, (time.time() - t0) * 1000))
            self.queue.put(("thinking", gen, overlay_rect, "识别中…"))
            kb = None
            if cfg.get("kb_enabled", True):
                kb = open_kb()
            t1 = time.time()
            answer, meta = answer_for_capture(
                cfg, b64, size, kb, cancelled=cancelled,
                on_stage=lambda text: self.queue.put(("thinking", gen, overlay_rect, text)),
            )
            if cancelled():
                return
            log("answer chars=%d in %.0fms source=%s" % (len(answer), (time.time() - t1) * 1000, meta.get("source")))
            self.queue.put(("answer", gen, answer))
        except Exception as exc:
            if cancelled():
                return
            if local_test or isinstance(exc, CaptureError):
                reason = str(exc) if isinstance(exc, CaptureError) else "本地截屏失败，请检查显示设置。"
                log("capture stopped: %s" % reason)
                self.queue.put(("capture_status", gen, "已收到热键，未上传。" + reason, "error"))
            else:
                log("recognition failed: %s" % type(exc).__name__)
                self.queue.put(("error", gen, friendly_error(exc)))

    # ---- 渲染 ----
    def _render_result(self):
        compact = compact_text(self.full_text)
        if self.card_visible:
            self._fill_card()
            self._place_card()
        else:
            self._show_pill(compact)

    def _show_error(self, message: str):
        self.state = "shown"
        self.full_text = "⚠ " + (message or "识别失败")
        if self.card_visible:
            self._fill_card()
            self._place_card()
        else:
            self._show_pill("识别失败 · 点开")
        log("error shown")

    def _overlay_bounds(self):
        rect = self._overlay_rect
        if rect and len(rect) == 4:
            left, top, right, bottom = rect
            if right - left > 100 and bottom - top > 100:
                return left, top, right - left, bottom - top
        return 0, 0, user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)

    def _show_pill(self, text: str):
        self.pill_label.configure(text=text)
        self.pill.update_idletasks()
        left, top, width, _height = self._overlay_bounds()
        w = self.pill.winfo_reqwidth()
        self.pill.geometry("+%d+%d" % (left + max(0, (width - w) // 2), top + 28))
        # 同一轮识别只显示一次，后续进度与结果仅更新文字和位置。
        if self.pill.state() == "withdrawn":
            self.pill.attributes("-topmost", True)
            self.pill.deiconify()

    def _fill_card(self):
        self.card_text.configure(state="normal")
        self.card_text.delete("1.0", "end")
        self.card_text.insert("1.0", self.full_text)
        self.card_text.configure(state="disabled")

    def _place_card(self):
        left, top, sw, sh = self._overlay_bounds()
        width = min(int(self.cfg.get("card_width") or 820), sw - 80)
        width = max(320, width)
        font = tkfont.Font(family=FONT_FAMILY, size=int(self.cfg.get("font_size") or 11))
        inner = max(200, width - 64)
        lines = 0
        # Only estimate the visible portion. Per-character Tcl calls can freeze
        # the UI on long output. The text widget still receives the full answer.
        for paragraph in (self.full_text or "")[:8192].splitlines():
            if lines >= 26:
                break
            total = font.measure(paragraph)
            lines += max(1, (total + inner - 1) // inner)
        line_h = font.metrics("linespace") + 6
        text_h = max(2, min(26, lines)) * line_h + 12
        cap_h = int(self.cfg.get("card_max_height") or 0)
        if cap_h > 0:
            max_height = min(cap_h, max(160, sh - 60))
        else:
            max_height = int(sh * 0.62)
        height = max(120, min(max_height, 58 + text_h + 34))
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
        elif self.state == "busy":
            self._show_pill(self.full_text)

    def hide_all(self):
        if self.state == "busy":
            self._gen += 1
            self._activity("本次识别已停止。已发出的请求无法撤回。")
        self.pill.withdraw()
        self.card.withdraw()
        self.card_visible = False
        self.state = "idle"
        self.full_text = ""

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

    # ---- 窗口显示/隐藏/退出 ----
    def show_settings(self):
        if self._picking:
            if self._pick_cancel_fn:
                self._pick_cancel_fn()
            return
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.update_idletasks()
            self.root.after(300, self._drop_topmost)
            self.root.focus_force()
            self._refresh_kb()
            if self._paused:
                self._set_status("本次运行已暂停，热键已释放。")
            elif self._local_test:
                self._set_status("自检中，热键截图不上传。请在「触发与显示」查看结果或结束自检。")
            elif self._active_hotkey:
                self._set_status("已就绪：按 %s 截图识题" % hotkey_label(self._active_hotkey))
        except Exception:
            log_exc("show_settings")

    def _drop_topmost(self):
        try:
            self.root.attributes("-topmost", False)
        except Exception:
            pass

    def on_close(self):
        """点 × 只隐藏到后台，热键继续有效。"""
        if self._picking:
            try:
                self._pick_cancel_fn()
            except Exception:
                pass
            return
        try:
            self.var_show_key.set(False)
            self._toggle_key_show()
            # 关闭设置只隐藏界面，不能打断刚刚触发的自检或识别。
            if self.state != "busy":
                self.hide_all()
            self.root.withdraw()
        except Exception:
            pass
        log("settings hidden (still running in background)")

    # ---- 生命周期 ----
    def quit(self):
        self._gen += 1
        if self._picking:
            try:
                self._close_picker()
            except Exception:
                pass
            self._picking = False
        self._alive = False
        self._stop_event.set()
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        log("quit")

    def run(self):
        self._alive = True
        self._listener.start()
        threading.Thread(
            target=_show_event_loop,
            args=(self._stop_event, lambda: self.queue.put(("show_settings",))),
            name="screenqa-show-event",
            daemon=True,
        ).start()
        log(
            "started: version=%s monitor=%s capture_mode=%s "
            "capture_region=%s web_search=%s kb_enabled=%s"
            % (
                APP_VERSION,
                self.cfg.get("monitor"), self.cfg.get("capture_mode"), self.cfg.get("capture_region"),
                self.cfg.get("web_search"), self.cfg.get("kb_enabled"),
            )
        )
        if self._show_on_start:
            self.root.after(60, self.show_settings)
        else:
            self._set_status("已在后台启动：按 %s 截图识题；再次打开程序可显示设置" % hotkey_label(self.cfg["hotkey"]), "info")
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
    handle = kernel32.CreateMutexW(None, False, "Local\\ScreenQA-Windows-SingleInstance")
    err = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(err)
    if err == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _mutex_handle = handle
    return True


def run_test_image(cfg: dict, path: str) -> int:
    try:
        with Image.open(path) as img:
            b64, size, nbytes = encode_image_for_api(img, int(cfg.get("max_width") or 1600))
            print("image: %dx%d -> %dx%d jpeg=%d bytes" % (img.width, img.height, size[0], size[1], nbytes))
    except Exception as exc:
        print("无法读取或编码图片 %s：%s" % (path, exc))
        return 2
    kb = open_kb() if cfg.get("kb_enabled", True) else None
    t = time.time()
    try:
        answer, meta = answer_for_capture(
            cfg, b64, size, kb, on_stage=lambda s: print("stage:", s, flush=True)
        )
    except Exception as exc:
        print("ERROR:", friendly_error(exc))
        return 1
    print("=== answer (%.0f ms) ===" % ((time.time() - t) * 1000))
    print(answer)
    print("=== meta ===")
    print(json.dumps({k: v for k, v in meta.items() if k != "usage"}, ensure_ascii=False))
    if meta.get("usage"):
        print("=== usage ===")
        print(json.dumps(meta["usage"], ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    global _command_hotkey
    enable_dpi_awareness()
    parser = argparse.ArgumentParser(
        description="ScreenQA for Windows — 便携桌面版快捷识题助手（v%s）" % APP_VERSION
    )
    parser.add_argument("--test-image", help="对指定图片跑一次识别（含知识库流程）并打印结果，不启动界面/热键")
    parser.add_argument("--hotkey", help='临时覆盖配置里的热键，例如 "ctrl+alt+q"')
    parser.add_argument("--data-dir", help="便携数据目录（默认：程序旁的 data 目录）")
    parser.add_argument("--config", help="旧参数：指定 config.json 路径（等价于把 --data-dir 设为它所在目录）")
    parser.add_argument("--minimized", action="store_true", help="后台启动（不弹出设置窗口，用于开机自启）")
    parser.add_argument("--version", action="version", version="ScreenQA Windows %s" % APP_VERSION)
    args = parser.parse_args(argv)

    data_dir = args.data_dir
    if args.config and not data_dir:
        data_dir = str(Path(args.config).expanduser().resolve().parent)
    init_paths(data_dir)
    _command_hotkey = args.hotkey or ""
    if args.test_image:
        return run_test_image(load_config(), args.test_image)

    # Check the owner before opening or migrating its data directory.
    try:
        first = acquire_single_instance()
    except OSError:
        log_exc("single instance")
        return 1
    if not first:
        return 0 if signal_show() else 1
    cfg = load_config()

    try:
        parse_hotkey(cfg["hotkey"])
    except ValueError:
        # The listener will report the invalid setting. Never register an
        # unexpected capture shortcut or put the untrusted value into logs.
        args.minimized = False
        log("invalid hotkey, showing settings")

    # 开机自启状态以实际快捷方式为准
    cfg["autostart"] = is_autostart_enabled()
    log("config loaded: api_key=%s" % ("set" if cfg["api_key"] else "missing"))
    try:
        needs_attention = bool(cfg.get("_credential_error") or cfg.get("_config_error"))
        app = ScreenQAApp(cfg, show_window=not args.minimized or needs_attention)
    except Exception as exc:
        log_exc("startup")
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "ScreenQA", "启动失败：%s\n\n详情见日志：%s" % (exc, LOG_PATH)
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
