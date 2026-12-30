"""Visual controls for the VINS Audio desktop window."""

import tkinter as tk
from tkinter import ttk
from tkinter.font import Font

import numpy as np

PAPER = "#ffffff"
INK = "#182a3b"
MUTED = "#506578"
GREEN = "#007963"
AMBER = "#b44b08"
EDGE = "#c9d5de"
LIGHT = "#edf7f4"
WARM = "#fff3e6"
BODY = ("Segoe UI", 10)
BOLD = ("Segoe UI", 10, "bold")


def theme(win):
    win.configure(bg=PAPER)
    style = ttk.Style(win)
    style.theme_use("clam")
    style.configure(".", background=PAPER, foreground=INK, font=BODY)
    style.configure(
        "TCombobox",
        padding=(9, 6),
        arrowsize=14,
        arrowcolor=MUTED,
        fieldbackground=PAPER,
        bordercolor=EDGE,
        lightcolor=PAPER,
        darkcolor=PAPER,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("disabled", "#f4f7f9"), ("readonly", PAPER)],
        foreground=[("disabled", MUTED)],
        arrowcolor=[("disabled", "#92a0ad")],
        bordercolor=[("focus", GREEN), ("active", GREEN)],
        selectbackground=[("focus", "#ccebe2"), ("!focus", PAPER)],
        selectforeground=[("!disabled", INK)],
    )
    win.option_add("*TCombobox*Listbox.font", BODY)
    win.option_add("*TCombobox*Listbox.selectBackground", GREEN)
    style.configure(
        "TButton",
        font=BODY,
        padding=(5, 3),
        anchor="center",
        relief="flat",
        background=PAPER,
        foreground=GREEN,
        borderwidth=0,
        focuscolor=GREEN,
    )
    style.map(
        "TButton",
        background=[("disabled", PAPER), ("active", LIGHT)],
        foreground=[("disabled", "#8795a1"), ("active", GREEN)],
    )
    for name, normal, hot in [
        ("Go", GREEN, "#00634f"),
        ("Raw", AMBER, "#913b05"),
        ("Stop", "#284158", "#192f43"),
    ]:
        style.configure(
            name + ".TButton",
            background=normal,
            foreground=PAPER,
            font=BOLD,
            padding=(10, 10),
            focuscolor=PAPER,
        )
        style.map(
            name + ".TButton",
            background=[("disabled", "#738597"), ("active", hot)],
            foreground=[("disabled", PAPER), ("active", PAPER)],
        )


def header(box):
    bar = ttk.Frame(box)
    bar.pack(fill="x", pady=(0, 14))
    mark = tk.Canvas(bar, width=36, height=36, background=PAPER, highlightthickness=0)
    mark.pack(side="left")
    for i, size in enumerate((5, 13, 9, 15, 6)):
        x = i * 7 + 4
        mark.create_line(x, 18 - size, x, 18 + size, width=4, fill=GREEN, capstyle="round")
    ttk.Label(bar, text="VINS", font=("Segoe UI", 18, "bold")).pack(side="left", padx=9)
    ttk.Label(bar, text="Audio", font=("Segoe UI", 13), foreground=MUTED).pack(side="left")
    badge = tk.Label(bar, font=("Segoe UI", 9, "bold"), padx=10, pady=4)
    badge.pack(side="right")
    return badge


def show_state(badge, state):
    title, ink, bg = {
        "idle": ("Остановлено", MUTED, "#eff3f6"),
        "starting": ("Подготовка", "#245f9d", "#eaf3ff"),
        "active": ("Фильтр работает", GREEN, LIGHT),
        "direct": ("Без фильтра", AMBER, WARM),
        "error": ("Ошибка", "#ac273b", "#fcecef"),
        "record": ("Запись образца", "#ac273b", "#fcecef"),
        "stopping": ("Остановка", MUTED, "#eff3f6"),
    }[state]
    badge.configure(text="●  " + title, fg=ink, bg=bg)


class ModeSwitch(tk.Frame):
    """Select a mode by label, click, drag, Space or arrow keys."""

    def __init__(self, parent, variable, command, *, compact=False):
        super().__init__(parent, bd=0)
        self.compact = compact
        self.value = variable
        self.command = command
        self.enabled = True
        self.press = None
        self.job = None
        self.position = float(variable.get())
        self.font = Font(self, family="Segoe UI", size=11, weight="bold")
        size = self.font.metrics("linespace")
        self.radius = max(10, round(size * 0.53)) if compact else max(14, round(size * 0.78))
        self.distance = self.radius * 2
        self.width = self.radius * 4
        self.columnconfigure((0, 2), weight=1, uniform="mode")
        self.left = tk.Label(self, text="VINS Engine", font=self.font, anchor="e", padx=14)
        self.right = tk.Label(self, text="Без фильтра", font=self.font, anchor="w", padx=14)
        self.left.grid(row=0, column=0, sticky="ew", pady=(12, 4))
        self.right.grid(row=0, column=2, sticky="ew", pady=(12, 4))
        self.track = tk.Canvas(
            self,
            width=self.width + 6,
            height=self.radius * 2 + 6,
            takefocus=1,
            highlightthickness=1,
            highlightcolor="#2167ad",
            bd=0,
        )
        self.track.grid(row=0, column=1, pady=(12, 4))
        self.hint = tk.Label(self, font=BODY)
        self.hint.grid(row=1, column=0, columnspan=3, pady=(0, 11))
        if compact:
            self.left.configure(text="Выкл.", font=BODY, padx=8)
            self.right.configure(text="Вкл.", font=BODY, padx=8)
            for widget in (self.left, self.right, self.track):
                widget.grid_configure(pady=0)
            self.hint.grid_remove()
        self.left.bind("<Button-1>", lambda e: self.choose(False))
        self.right.bind("<Button-1>", lambda e: self.choose(True))
        self.track.bind("<Button-1>", self.begin)
        self.track.bind("<B1-Motion>", self.drag)
        self.track.bind("<ButtonRelease-1>", self.release)
        self.track.bind("<space>", lambda e: self.choose(not self.value.get()))
        self.track.bind("<Left>", lambda e: self.choose(False))
        self.track.bind("<Right>", lambda e: self.choose(True))
        self.sync()

    def set_enabled(self, enabled):
        if enabled != self.enabled:
            self.enabled = enabled
            self.track.configure(takefocus=bool(enabled))
            self.sync()

    def choose(self, direct):
        if self.enabled:
            self.track.focus_set()
            if direct != self.value.get():
                self.value.set(direct)
                self.command()
            else:
                self.sync(animate=True)
        return "break"

    def begin(self, e):
        if self.enabled:
            self.track.focus_set()
            self.cancel_animation()
            self.press = e.x, self.position

    def drag(self, e):
        if self.press is not None:
            start, pos = self.press
            self.draw(min(1.0, max(0.0, pos + (e.x - start) / self.distance)))

    def release(self, e):
        if self.press is None:
            return
        start, _ = self.press
        self.drag(e)
        self.press = None
        self.choose(not self.value.get() if abs(e.x - start) < 4 else self.position >= 0.5)

    def sync(self, animate=False):
        self.press = None
        direct = self.value.get()
        bg = WARM if direct else LIGHT
        self.ink = (AMBER if direct else GREEN) if self.enabled else "#8395a3"
        if self.compact:
            bg = PAPER
            self.ink = (GREEN if direct else MUTED) if self.enabled else "#a7b5be"
        self.configure(bg=bg)
        for widget in (self.left, self.right, self.track):
            widget.configure(bg=bg, cursor="hand2" if self.enabled else "")
        self.track.configure(
            highlightbackground=bg, highlightcolor="#2167ad" if self.enabled else bg
        )
        self.left.configure(fg=MUTED if direct else self.ink)
        self.right.configure(fg=self.ink if direct else MUTED)
        self.hint.configure(
            bg=bg,
            fg=AMBER if direct else MUTED,
            text="Собеседники услышат все звуки и чужие голоса."
            if direct
            else "Фильтр выделяет твой голос и приглушает чужую речь.",
        )
        self.cancel_animation()
        if animate:
            self.animate()
        else:
            self.draw(float(direct))

    def cancel_animation(self):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None

    def animate(self):
        self.job = None
        target = float(self.value.get())
        delta = target - self.position
        if abs(delta) < 0.04:
            self.draw(target)
        else:
            self.draw(self.position + delta * 0.42)
            self.job = self.after(16, self.animate)

    def draw(self, position):
        # Blend edges at pixel resolution so the small thumb stays round at any DPI.
        self.position = position
        r = self.radius
        y, x = np.ogrid[: 2 * r, : self.width]
        x, y = x + 0.5, y + 0.5 - r
        track = np.hypot(x - np.clip(x, r, self.width - r), y)
        thumb = np.hypot(x - (r + self.distance * position), y)

        def rgb(color):
            return np.array(tuple(bytes.fromhex(color[1:])))

        base = rgb(self.cget("bg"))
        pixels = base + (rgb(self.ink) - base) * np.clip(r + 0.5 - track, 0, 1)[..., None]
        pixels += (255 - pixels) * np.clip(r - 3.5 - thumb, 0, 1)[..., None]
        data = f"P6\n{self.width} {2 * r}\n255\n".encode() + pixels.astype("uint8").tobytes()
        self.image = tk.PhotoImage(master=self, data=data, format="PPM")
        self.track.delete("all")
        self.track.create_image(4, 4, anchor="nw", image=self.image)
