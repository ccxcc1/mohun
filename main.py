import base64
import io
import json
import os
import threading
import tkinter as tk

import keyboard
import mss
import pystray
from PIL import Image, ImageDraw
from openai import OpenAI

APP_DIR = os.path.join(os.path.expanduser("~"), ".answer_assistant")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

DEFAULT_CONFIG = {
    "api_key": "",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4o-mini",
    "hotkey": "f8",
    "max_width": 1600,
    "monitor": 1,
}

PROMPT = """你是一个答题助手。请仔细识别图片中的题目并给出答案。
要求：
1. 先用一句话概括你识别到的题目（不超过30字）
2. 给出最终答案（选择题给选项字母+内容）
3. 必要时用1-3句话说明关键理由
用中文回答，总字数控制在200字以内。"""


def load_config():
    os.makedirs(APP_DIR, exist_ok=True)
    if not os.path.exists(CONFIG_PATH):
        save_config(DEFAULT_CONFIG.copy())
        return DEFAULT_CONFIG.copy()
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    cfg = DEFAULT_CONFIG.copy()
    cfg.update(data)
    return cfg


def save_config(cfg):
    os.makedirs(APP_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def grab_screen(cfg):
    with mss.mss() as sct:
        idx = min(cfg.get("monitor", 1), len(sct.monitors) - 1)
        monitor = sct.monitors[idx]
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.rgb)

    max_width = cfg.get("max_width", 1600)
    if img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, int(img.height * ratio)))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def ask(img_b64, cfg):
    if not cfg.get("api_key"):
        raise RuntimeError("请先在托盘菜单的“设置”里填写 API Key")

    client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"])
    resp = client.chat.completions.create(
        model=cfg["model"],
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{img_b64}"},
                },
            ],
        }],
        max_tokens=800,
        temperature=0.2,
    )
    return resp.choices[0].message.content


class App:
    def __init__(self):
        self.cfg = load_config()
        self.hotkey_handle = None
        self.settings_win = None

        self.root = tk.Tk()
        self.root.withdraw()

        self.win = tk.Toplevel(self.root)
        self.win.title("答题助手")
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.93)
        self.win.geometry("460x340+60+60")
        self.win.configure(bg="#1e1e1e")
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        self.win.bind("<Escape>", lambda e: self.hide())

        self.text = tk.Text(
            self.win,
            bg="#1e1e1e",
            fg="#e6e6e6",
            font=("Microsoft YaHei", 10),
            wrap="word",
            relief="flat",
            padx=10,
            pady=10,
        )
        self.text.pack(fill="both", expand=True)
        self.set_text(
            f"按 {self.cfg['hotkey'].upper()} 截图并答题\\n"
            f"按 Esc 隐藏窗口\\n"
            f"右键托盘图标可设置/退出"
        )

        self.register_hotkey()
        self.tray = self.create_tray()
        threading.Thread(target=self.tray.run, daemon=True).start()

    def set_text(self, s):
        self.text.delete("1.0", "end")
        self.text.insert("end", s)

    def show(self):
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)

    def hide(self):
        self.win.withdraw()

    def toggle(self):
        if self.win.state() == "withdrawn":
            self.show()
        else:
            self.hide()

    def trigger(self):
        self.show()
        self.set_text("正在截图识别...")
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            img_b64 = grab_screen(self.cfg)
            ans = ask(img_b64, self.cfg)
            self.root.after(0, lambda: self.set_text(ans))
        except Exception as e:
            self.root.after(0, lambda: self.set_text(f"出错：{e}"))

    def register_hotkey(self):
        try:
            if self.hotkey_handle:
                keyboard.remove_hotkey(self.hotkey_handle)
            self.hotkey_handle = keyboard.add_hotkey(
                self.cfg["hotkey"],
                lambda: self.root.after(0, self.trigger),
            )
        except Exception as e:
            print("热键注册失败：", e)

    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return

        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title("设置")
        win.geometry("440x280")
        win.attributes("-topmost", True)

        fields = [
            ("API Key", "api_key", True),
            ("Base URL", "base_url", False),
            ("模型", "model", False),
            ("热键", "hotkey", False),
        ]

        vars_map = {}
        for i, (label, key, secret) in enumerate(fields):
            tk.Label(win, text=label).grid(row=i, column=0, padx=8, pady=7, sticky="e")
            var = tk.StringVar(value=self.cfg.get(key, ""))
            vars_map[key] = var
            tk.Entry(
                win,
                textvariable=var,
                show="*" if secret else "",
                width=34,
            ).grid(row=i, column=1, padx=8, pady=7, sticky="we")

        win.columnconfigure(1, weight=1)

        def save():
            for k, v in vars_map.items():
                self.cfg[k] = v.get().strip()
            save_config(self.cfg)
            self.register_hotkey()
            self.set_text(f"设置已保存。按 {self.cfg['hotkey'].upper()} 开始答题")
            win.destroy()

        tk.Button(win, text="保存", command=save).grid(
            row=len(fields), column=1, sticky="e", padx=8, pady=12
        )
        win.protocol("WM_DELETE_WINDOW", win.destroy)

    def create_tray(self):
        img = Image.new("RGB", (64, 64), (30, 30, 30))
        d = ImageDraw.Draw(img)
        d.text((22, 16), "A", fill=(255, 255, 255))

        menu = pystray.Menu(
            pystray.MenuItem("显示/隐藏", lambda icon, item: self.root.after(0, self.toggle)),
            pystray.MenuItem("设置", lambda icon, item: self.root.after(0, self.open_settings)),
            pystray.MenuItem("退出", lambda icon, item: self.quit(icon)),
        )
        return pystray.Icon("answer_assistant", img, "答题助手", menu)

    def quit(self, icon):
        icon.stop()
        self.root.after(0, self.root.destroy)

    def run(self):
        self.show()
        self.root.mainloop()


if __name__ == "__main__":
    App().run()