# -*- coding: utf-8 -*-
"""Claude 用量系統匣監控工具

讀取本機 Claude Code 的 OAuth token，定時查詢官方用量端點，
在系統匣顯示 5 小時 session 與每週額度的使用率，
並提供一個永遠置頂的懸浮小窗直接顯示數字。

完全唯讀：只讀 ~/.claude/.credentials.json、只發 GET 請求。
"""

import ctypes
import json
import os
import sys
import threading
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont
import pystray

CRED_PATH = Path.home() / ".claude" / ".credentials.json"
CONFIG_PATH = Path(os.environ.get("APPDATA", str(Path.home()))) / "ClaudeUsage" / "config.json"
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
POLL_SECONDS = 180            # 查太頻繁會被端點限流（429）
RATE_LIMIT_WAIT = 300         # 被限流時至少退避這麼多秒
STALE_AFTER_MIN = 30          # 超過這麼多分鐘沒成功更新才顯示「?」
NOTIFY_THRESHOLDS = (85, 95)  # 用量 % 達到時跳 toast 通知（每個重置週期各一次）

COLOR_OK = "#2e9e44"
COLOR_WARN = "#e0a000"
COLOR_DANGER = "#d22f2f"
COLOR_STALE = "#7a7a7a"

state_lock = threading.Lock()
state = {
    "ok": False,
    "session": None,        # 5 小時 session 使用率 %
    "session_reset": None,  # datetime（本地時區）
    "weekly": None,
    "weekly_reset": None,
    "error": "尚未更新",
    "last_success": None,   # 最後一次成功更新的時間
}
# 已通知的門檻，key 為 (metric, resets_at_iso)，value 為 set of thresholds
notified = {}

config = {"overlay": True, "x": None, "y": None}

stop_event = threading.Event()
refresh_event = threading.Event()


class RateLimited(Exception):
    def __init__(self, retry_after):
        super().__init__(f"查詢過於頻繁，{retry_after} 秒後重試")
        self.retry_after = retry_after


def ensure_single_instance():
    ctypes.windll.kernel32.CreateMutexW(None, False, "ClaudeUsageTrayMutex")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        sys.exit(0)


def load_config():
    try:
        config.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass


def save_config():
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(config), encoding="utf-8")
    except OSError:
        pass


def fetch_usage():
    """回傳 (session%, session_reset, weekly%, weekly_reset)，失敗丟例外。"""
    cred = json.loads(CRED_PATH.read_text(encoding="utf-8"))["claudeAiOauth"]
    expires = datetime.fromtimestamp(cred["expiresAt"] / 1000, tz=timezone.utc)
    if expires < datetime.now(tz=timezone.utc):
        # token 過期時不主動 refresh（那是 Claude Code 的工作），等它下次啟動刷新
        raise RuntimeError("token 已過期，開一次 Claude Code 即可刷新")

    resp = requests.get(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {cred['accessToken']}",
            "anthropic-beta": "oauth-2025-04-20",
        },
        timeout=10,
    )
    if resp.status_code == 429:
        raise RateLimited(int(resp.headers.get("retry-after", RATE_LIMIT_WAIT)))
    resp.raise_for_status()
    data = resp.json()

    def parse(block):
        if not block:
            return None, None
        reset = None
        if block.get("resets_at"):
            reset = datetime.fromisoformat(block["resets_at"]).astimezone()
        return block.get("utilization"), reset

    s_pct, s_reset = parse(data.get("five_hour"))
    w_pct, w_reset = parse(data.get("seven_day"))
    return s_pct, s_reset, w_pct, w_reset


def pick_color(session, weekly):
    worst = max(x for x in (session, weekly, 0) if x is not None)
    if worst >= 85:
        return COLOR_DANGER
    if worst >= 60:
        return COLOR_WARN
    return COLOR_OK


def load_font(size):
    for name in ("arialbd.ttf", "arial.ttf", "msyhbd.ttc", "msyh.ttc"):
        try:
            return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_icon(text, color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, 63, 63], radius=14, fill=color)
    font = load_font(40 if len(text) <= 2 else 30)
    left, top, right, bottom = d.textbbox((0, 0), text, font=font)
    d.text(
        ((64 - (right - left)) / 2 - left, (64 - (bottom - top)) / 2 - top),
        text, font=font, fill="white",
    )
    return img


def fmt_pct(v):
    return "?" if v is None else f"{v:.0f}%"


def fmt_reset(dt, with_date=False):
    if dt is None:
        return "?"
    return dt.strftime("%m/%d %H:%M") if with_date else dt.strftime("%H:%M")


def maybe_notify(icon):
    """超過門檻時通知，每個 (指標, 重置週期) 只通知一次。"""
    with state_lock:
        items = [
            ("Session（5 小時）", state["session"], state["session_reset"]),
            ("每週額度", state["weekly"], state["weekly_reset"]),
        ]
    for name, pct, reset in items:
        if pct is None:
            continue
        # 取整到分鐘：API 回傳的重置時間帶微秒且每次查詢可能略有不同，
        # 直接拿原值當 key 會把同一個週期誤判成新週期而重複通知
        key = (name, reset.strftime("%Y-%m-%d %H:%M") if reset else "")
        done = notified.setdefault(key, set())
        for th in NOTIFY_THRESHOLDS:
            if pct >= th and th not in done:
                done.add(th)
                try:
                    icon.notify(
                        f"{name}已用 {pct:.0f}%（{fmt_reset(reset, True)} 重置）",
                        "Claude 用量提醒",
                    )
                except Exception:
                    pass


def is_fresh():
    """最後一次成功更新是否還夠新（呼叫端需持有 state_lock）。"""
    return (state["last_success"] is not None and
            (datetime.now() - state["last_success"]).total_seconds() < STALE_AFTER_MIN * 60)


def update_once(icon):
    """更新一次，回傳下次輪詢前要等的秒數。"""
    wait = POLL_SECONDS
    try:
        s_pct, s_reset, w_pct, w_reset = fetch_usage()
        with state_lock:
            state.update(ok=True, error=None, session=s_pct,
                         session_reset=s_reset, weekly=w_pct, weekly_reset=w_reset,
                         last_success=datetime.now())
    except RateLimited as e:
        wait = max(e.retry_after, RATE_LIMIT_WAIT)
        with state_lock:
            state.update(ok=False, error=str(e))
    except Exception as e:
        with state_lock:
            state.update(ok=False, error=str(e)[:80])

    with state_lock:
        if state["ok"] or is_fresh():
            # 暫時抓不到新資料時沿用最後一次成功的數字，避免一直閃問號
            icon.icon = render_icon(
                f"{state['session']:.0f}" if state["session"] is not None else "?",
                pick_color(state["session"], state["weekly"]),
            )
            icon.title = (
                f"Claude 用量  S {fmt_pct(state['session'])}"
                f" ({fmt_reset(state['session_reset'])})"
                f" | W {fmt_pct(state['weekly'])}"
                f" ({fmt_reset(state['weekly_reset'], True)})"
                + ("" if state["ok"] else "（暫停更新）")
            )
        else:
            icon.icon = render_icon("?", COLOR_STALE)
            icon.title = f"Claude 用量：{state['error']}"
    icon.update_menu()

    if state["ok"]:
        maybe_notify(icon)
    return wait


def poll_loop(icon):
    while not stop_event.is_set():
        wait = update_once(icon)
        refresh_event.wait(wait)
        refresh_event.clear()


def menu_session(_item):
    with state_lock:
        return f"Session：{fmt_pct(state['session'])}（{fmt_reset(state['session_reset'])} 重置）"


def menu_weekly(_item):
    with state_lock:
        return f"每週：{fmt_pct(state['weekly'])}（{fmt_reset(state['weekly_reset'], True)} 重置）"


def on_refresh(icon, _item):
    refresh_event.set()


def on_toggle_overlay(_icon, _item):
    config["overlay"] = not config["overlay"]
    save_config()


def on_quit(icon, _item):
    stop_event.set()
    refresh_event.set()
    icon.stop()


# ---------- 懸浮顯示窗（tkinter，跑在主執行緒） ----------

class Overlay:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)        # 無邊框、不出現在工作列
        self.root.attributes("-topmost", True)  # 永遠置頂
        self.root.attributes("-alpha", 0.88)
        self.label = tk.Label(
            self.root, text="Claude …", fg="white", bg=COLOR_STALE,
            font=("Segoe UI", 11, "bold"), padx=10, pady=4,
        )
        self.label.pack()
        self._drag = None
        self.label.bind("<ButtonPress-1>", self._drag_start)
        self.label.bind("<B1-Motion>", self._drag_move)
        self.label.bind("<ButtonRelease-1>", self._drag_end)
        self.label.bind("<Button-3>", self._hide)  # 右鍵：隱藏（可從系統匣選單再開）

        self.root.update_idletasks()
        if config["x"] is not None and config["y"] is not None:
            self.root.geometry(f"+{config['x']}+{config['y']}")
        else:
            # 預設貼在右下角、工作列上方
            x = self.root.winfo_screenwidth() - self.root.winfo_width() - 16
            y = self.root.winfo_screenheight() - self.root.winfo_height() - 56
            self.root.geometry(f"+{x}+{y}")
        self._tick()

    def _drag_start(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _drag_move(self, e):
        if self._drag:
            self.root.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _drag_end(self, _e):
        self._drag = None
        config["x"], config["y"] = self.root.winfo_x(), self.root.winfo_y()
        save_config()

    def _hide(self, _e):
        config["overlay"] = False
        save_config()

    def _tick(self):
        if stop_event.is_set():
            save_config()
            self.root.destroy()
            return
        with state_lock:
            if state["ok"] or is_fresh():
                text = f"S {fmt_pct(state['session'])}   W {fmt_pct(state['weekly'])}"
                if not state["ok"]:
                    text += " *"  # 星號＝顯示的是最後一次成功的數字
                color = pick_color(state["session"], state["weekly"])
            else:
                text = "Claude ?"
                color = COLOR_STALE
        self.label.config(text=text, bg=color)
        if config["overlay"]:
            self.root.deiconify()
        else:
            self.root.withdraw()
        self.root.after(500, self._tick)

    def run(self):
        self.root.mainloop()


def main():
    ensure_single_instance()
    load_config()
    icon = pystray.Icon(
        "ClaudeUsage",
        icon=render_icon("…", COLOR_STALE),
        title="Claude 用量：載入中",
        menu=pystray.Menu(
            pystray.MenuItem(menu_session, None, enabled=False),
            pystray.MenuItem(menu_weekly, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("懸浮顯示", on_toggle_overlay,
                             checked=lambda _i: config["overlay"]),
            pystray.MenuItem("立即更新", on_refresh),
            pystray.MenuItem("結束", on_quit),
        ),
    )
    threading.Thread(target=poll_loop, args=(icon,), daemon=True).start()
    icon.run_detached()  # 系統匣跑在獨立執行緒，主執行緒留給 tkinter
    Overlay().run()


if __name__ == "__main__":
    main()
