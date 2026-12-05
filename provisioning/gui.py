"""Optional Tk presentation for the shared provisioning engine.

The UI owns only selection and presentation. Configuration validation,
mutation, qualification, and rollback remain in the shared engine.
"""

from __future__ import annotations

from pathlib import Path
from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import messagebox

from .config import CAPABILITY_DEPENDENCIES, DesiredState, Environment, PROFILES, load, resolve_capabilities, write
from .engine import execute, render_plan


def interactive_paths() -> tuple[Path, Path, Path]:
    """Keep interactive state out of an arbitrary source checkout."""
    state_root = Path.home() / ".local" / "share" / "automation-harness"
    return (Path.home() / ".config" / "automation-harness" / "setup.toml",
            state_root / "venv", state_root / "manifest.json")


def run(*, source_root: Path) -> int:
    """Present selection, review, progress, cancellation and final feedback."""
    root = tk.Tk()
    root.title("Automation Harness Setup")
    config_default, venv_default, manifest_default = interactive_paths()
    profile = tk.StringVar(value="core")
    target = tk.StringVar(value=str(config_default))
    venv = tk.StringVar(value=str(venv_default))
    resolved = tk.StringVar()
    choices = {name: tk.BooleanVar() for name in CAPABILITY_DEPENDENCIES}

    tk.Label(root, text="Installation profile").pack(padx=16, pady=(16, 0))
    tk.OptionMenu(root, profile, *PROFILES).pack(padx=16)
    tk.Label(root, text="Additional capabilities").pack(padx=16, pady=(12, 0))
    frame = tk.Frame(root)
    frame.pack(padx=16)
    for index, (name, value) in enumerate(choices.items()):
        tk.Checkbutton(frame, text=name, variable=value).grid(row=index // 3, column=index % 3, sticky="w")
    tk.Label(root, textvariable=resolved, justify="left", wraplength=430).pack(padx=16, pady=(8, 0))
    tk.Label(root, text="Virtual environment path").pack(padx=16, pady=(12, 0))
    tk.Entry(root, textvariable=venv, width=52).pack(padx=16)
    tk.Label(root, text="Configuration export path").pack(padx=16, pady=(12, 0))
    tk.Entry(root, textvariable=target, width=52).pack(padx=16)
    controls = tk.Frame(root)
    controls.pack(pady=16)
    exit_code = [0]

    def selected_state() -> DesiredState:
        return DesiredState(
            source=Path(target.get() or config_default), profile=profile.get(),
            include=tuple(name for name, value in choices.items() if value.get()), exclude=(),
            environment=Environment(Path("/usr/bin/python3.12"), Path(venv.get() or venv_default),
                                    manifest_default, False),
        )

    def update_resolution(*_: object) -> None:
        try:
            resolved.set("Resolved capabilities: " + ", ".join(resolve_capabilities(selected_state())))
        except Exception as exc:
            resolved.set(f"Selection error: {exc}")

    profile.trace_add("write", update_resolution)
    for choice in choices.values():
        choice.trace_add("write", update_resolution)
    update_resolution()

    def begin() -> None:
        path = Path(target.get() or config_default)
        try:
            write_selection(path)
            state = load(path)
        except Exception as exc:
            messagebox.showerror("Invalid setup configuration", str(exc), parent=root)
            return
        if not messagebox.askyesno("Resolved setup plan", render_plan(state), parent=root):
            return
        for child in controls.winfo_children():
            child.destroy()
        for child in frame.winfo_children():
            child.configure(state="disabled")
        log = tk.Text(root, height=10, width=64, state="disabled")
        log.pack(padx=16, pady=(0, 8))
        cancellation = threading.Event()
        events: Queue[tuple[str, str]] = Queue()

        def append(message: str) -> None:
            log.configure(state="normal")
            log.insert("end", message + "\n")
            log.see("end")
            log.configure(state="disabled")

        def worker() -> None:
            try:
                execute(state, root=source_root,
                        progress=lambda message: events.put(("progress", message)),
                        cancelled=cancellation.is_set)
            except BaseException as exc:
                events.put(("error", str(exc)))
            else:
                events.put(("done", str(path)))

        def cancel() -> None:
            cancellation.set()
            cancel_button.configure(state="disabled")
            append("Cancellation requested; current command will finish before rollback.")

        cancel_button = tk.Button(controls, text="Cancel", command=cancel)
        cancel_button.pack()

        def poll() -> None:
            try:
                while True:
                    kind, message = events.get_nowait()
                    if kind == "progress":
                        append(message)
                    elif kind == "done":
                        append("Setup completed successfully.")
                        messagebox.showinfo("Setup complete", f"Configuration saved to {message}", parent=root)
                        root.destroy()
                        return
                    else:
                        exit_code[0] = 2
                        append(f"Setup did not complete: {message}")
                        messagebox.showerror("Setup did not complete", message, parent=root)
                        cancel_button.configure(text="Close", state="normal", command=root.destroy)
                        return
            except Empty:
                pass
            root.after(100, poll)

        threading.Thread(target=worker, name="automation-harness-setup", daemon=True).start()
        root.after(100, poll)

    def write_selection(path: Path) -> None:
        write(path, profile=profile.get(),
              include=tuple(name for name, value in choices.items() if value.get()),
              venv=venv.get() or str(venv_default), manifest=str(manifest_default))

    def export_selection() -> None:
        path = Path(target.get() or config_default)
        try:
            write_selection(path)
            state = load(path)
        except Exception as exc:
            messagebox.showerror("Invalid setup configuration", str(exc), parent=root)
            return
        messagebox.showinfo("Configuration exported",
                            f"Saved {path}\n\n{render_plan(state)}", parent=root)

    tk.Button(controls, text="Review and install", command=begin).pack(side="left", padx=4)
    tk.Button(controls, text="Export TOML", command=export_selection).pack(side="left", padx=4)
    tk.Button(controls, text="Cancel", command=root.destroy).pack(side="left", padx=4)
    root.mainloop()
    return exit_code[0]
