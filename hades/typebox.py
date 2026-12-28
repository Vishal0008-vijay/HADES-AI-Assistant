"""Small always-on-top windows for typing a command or answering yes/no, used from the tray
and the type hotkey, so HADES still works when the microphone doesn't (or the room is noisy).

Each call builds and destroys its own Tk root, so it can run on any thread, one at a time."""
from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)
_lock = threading.Lock()  # Tk dislikes two roots at once

BG, FG, ACCENT, MUTED = "#141418", "#f0f0f0", "#dc2828", "#9a9aa2"


def _window(title: str):
    import tkinter as tk

    root = tk.Tk()
    root.title(title)
    root.configure(bg=BG, padx=16, pady=14)
    root.attributes("-topmost", True)
    root.resizable(False, False)
    return root


def _show(root) -> None:
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    x = (root.winfo_screenwidth() - w) // 2
    y = int(root.winfo_screenheight() * 0.28)
    root.geometry(f"+{x}+{y}")
    root.lift()
    root.after(60, root.focus_force)


def ask_text(title: str = "HADES", prompt: str = "What should I do?", history: list[str] | None = None) -> str | None:
    """Ask for a line of text. Enter submits, Esc cancels, Up/Down walk through earlier commands."""
    import tkinter as tk

    with _lock:
        root = _window(title)
        result: list[str | None] = [None]
        past = list(history or [])
        pos = [len(past)]

        tk.Label(root, text=prompt, bg=BG, fg=FG, font=("Segoe UI", 11)).pack(anchor="w")
        entry = tk.Entry(root, width=52, font=("Segoe UI", 12), bg="#202028", fg=FG, insertbackground=FG,
                         relief="flat", highlightthickness=2, highlightcolor=ACCENT, highlightbackground="#33333d")
        entry.pack(fill="x", pady=(8, 6), ipady=6)
        tk.Label(root, text="Enter to run  ·  Esc to cancel  ·  ↑ earlier commands", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w")

        def submit(_e=None):
            result[0] = entry.get().strip() or None
            root.destroy()

        def walk(step: int):
            if not past:
                return
            pos[0] = max(0, min(len(past), pos[0] + step))
            entry.delete(0, "end")
            entry.insert(0, past[pos[0]] if pos[0] < len(past) else "")

        entry.bind("<Return>", submit)
        entry.bind("<Up>", lambda e: walk(-1))
        entry.bind("<Down>", lambda e: walk(1))
        root.bind("<Escape>", lambda e: root.destroy())
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        _show(root)
        entry.focus_set()
        root.mainloop()
        return result[0]


def ask_yes_no(question: str, title: str = "HADES") -> bool:
    """Yes/No buttons. Y/Enter = yes, N/Esc = no. The default is No, so a stray Enter can't approve."""
    import tkinter as tk

    with _lock:
        root = _window(title)
        answer = [False]
        tk.Label(root, text=question, bg=BG, fg=FG, font=("Segoe UI", 11), wraplength=420,
                 justify="left").pack(anchor="w", pady=(0, 12))
        row = tk.Frame(root, bg=BG)
        row.pack(anchor="e")

        def choose(value: bool):
            answer[0] = value
            root.destroy()

        no = tk.Button(row, text="No", width=9, command=lambda: choose(False), relief="flat",
                       bg="#2a2a33", fg=FG, activebackground="#3a3a45", activeforeground=FG)
        yes = tk.Button(row, text="Yes", width=9, command=lambda: choose(True), relief="flat",
                        bg=ACCENT, fg="white", activebackground="#b81f1f", activeforeground="white")
        no.pack(side="right")
        yes.pack(side="right", padx=(0, 8))
        root.bind("<KeyPress-y>", lambda e: choose(True))
        root.bind("<KeyPress-n>", lambda e: choose(False))
        root.bind("<Escape>", lambda e: choose(False))
        root.bind("<Return>", lambda e: choose(False))
        root.protocol("WM_DELETE_WINDOW", lambda: choose(False))
        _show(root)
        no.focus_set()
        root.mainloop()
        return answer[0]
