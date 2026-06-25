"""Tkinter checkout prompt — a kiosk-friendly alternative to terminal input.

Decouples the checkout step from a controlling TTY: useful when running the
kiosk as a systemd service or on a touchscreen, where there is no terminal for
``input()`` to read from.

The single entry point :func:`ask_email_prefix` shows a modal window, validates
the prefix live, and returns ``(full_email, prefix)`` or ``None`` if cancelled.

Tkinter ships with CPython's stdlib, but on Raspberry Pi OS Lite you may need:
    sudo apt-get install -y python3-tk
and a running X / Wayland session (or DISPLAY exported over SSH).
"""

from __future__ import annotations

import logging
from typing import Optional, Tuple

import config
from validators import PrefixError, normalize_email_prefix

logger = logging.getLogger("kiosk.gui")


def ask_email_prefix(item_name: str, barcode: str) -> Optional[Tuple[str, str]]:
    """Show a modal dialog asking for the student's email prefix.

    Returns ``(full_email, prefix)`` on confirm, or ``None`` if the student
    cancelled or closed the window. Falls back to ``None`` (so the caller can
    degrade gracefully) if Tkinter cannot initialise a display.
    """
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception as exc:  # ImportError, or no display available.
        logger.warning("Tkinter unavailable (%s); GUI prompt cannot run.", exc)
        return None

    result: dict[str, Optional[Tuple[str, str]]] = {"value": None}

    root = tk.Tk()
    root.title(config.KIOSK_DISPLAY_NAME)
    root.attributes("-topmost", True)
    root.resizable(False, False)

    frame = ttk.Frame(root, padding=24)
    frame.grid(sticky="nsew")

    ttk.Label(frame, text="Item checkout", font=("TkDefaultFont", 16, "bold")).grid(
        row=0, column=0, columnspan=2, sticky="w"
    )
    ttk.Label(frame, text=f"{item_name}   [{barcode}]").grid(
        row=1, column=0, columnspan=2, sticky="w", pady=(2, 16)
    )
    ttk.Label(frame, text="Your email:").grid(row=2, column=0, sticky="w")

    entry = ttk.Entry(frame, width=22)
    entry.grid(row=2, column=1, sticky="w")
    entry.focus_set()
    ttk.Label(frame, text=config.EMAIL_DOMAIN).grid(row=2, column=2, sticky="w")

    error_var = tk.StringVar()
    error_label = ttk.Label(frame, textvariable=error_var, foreground="#b00020")
    error_label.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def confirm(_event: "object" = None) -> None:
        try:
            result["value"] = normalize_email_prefix(entry.get())
        except PrefixError as exc:
            error_var.set(str(exc))
            return
        root.destroy()

    def cancel(_event: "object" = None) -> None:
        result["value"] = None
        root.destroy()

    btns = ttk.Frame(frame)
    btns.grid(row=4, column=0, columnspan=3, sticky="e", pady=(18, 0))
    ttk.Button(btns, text="Cancel", command=cancel).grid(row=0, column=0, padx=(0, 8))
    ttk.Button(btns, text="Check out", command=confirm).grid(row=0, column=1)

    root.bind("<Return>", confirm)
    root.bind("<Escape>", cancel)
    root.protocol("WM_DELETE_WINDOW", cancel)

    # Center on screen.
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    x = (root.winfo_screenwidth() - w) // 2
    y = (root.winfo_screenheight() - h) // 3
    root.geometry(f"+{x}+{y}")

    root.mainloop()
    return result["value"]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(ask_email_prefix("Arduino Uno R3 (demo)", "0001"))
