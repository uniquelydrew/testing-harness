"""Optional Tk selector; callers fall back to terminal interaction on failure."""

from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import messagebox

from .config import CAPABILITY_DEPENDENCIES, PROFILES, load, write
from .engine import render_plan


def select() -> Path | None:
    root = tk.Tk()
    root.title("Automation Harness Setup")
    state_root = Path.home() / ".local" / "share" / "automation-harness"
    profile = tk.StringVar(value="core")
    target = tk.StringVar(value=str(Path.home() / ".config" / "automation-harness" / "setup.toml"))
    venv = tk.StringVar(value=str(state_root / "venv"))
    choices = {name: tk.BooleanVar() for name in CAPABILITY_DEPENDENCIES}
    tk.Label(root, text="Installation profile").pack(padx=16, pady=(16, 0))
    tk.OptionMenu(root, profile, *PROFILES).pack(padx=16)
    tk.Label(root, text="Additional capabilities").pack(padx=16, pady=(12, 0))
    frame = tk.Frame(root)
    frame.pack(padx=16)
    for index, (name, value) in enumerate(choices.items()):
        tk.Checkbutton(frame, text=name, variable=value).grid(row=index // 3, column=index % 3, sticky="w")
    tk.Label(root, text="Virtual environment path").pack(padx=16, pady=(12, 0))
    tk.Entry(root, textvariable=venv, width=48).pack(padx=16)
    tk.Label(root, text="Configuration export path").pack(padx=16, pady=(12, 0))
    tk.Entry(root, textvariable=target, width=48).pack(padx=16)
    chosen: list[Path | None] = [None]
    def confirm() -> None:
        path = Path(target.get() or "automation-harness.toml")
        write(
            path,
            profile=profile.get(),
            include=tuple(name for name, value in choices.items() if value.get()),
            venv=venv.get() or str(state_root / "venv"),
            manifest=str(state_root / "manifest.json"),
        )
        state = load(path)
        if not messagebox.askyesno("Resolved setup plan", render_plan(state), parent=root):
            return
        chosen[0] = path
        root.destroy()
    tk.Button(root, text="Review and continue", command=confirm).pack(pady=16)
    root.mainloop()
    return chosen[0]
