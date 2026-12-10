"""Lightweight tkinter dialogs for the Laptop Remote Windows tray application."""

from __future__ import annotations

import json
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

import qrcode
from PIL import ImageTk


class MainThreadUIDispatcher:
    """Runs a single hidden Tk root on the main thread and dispatches UI calls safely."""

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[Callable[..., Any], tuple[Any, ...], dict[str, Any], threading.Event | None, dict[str, Any] | None]] = queue.Queue()
        self._stop_requested = threading.Event()
        self._started = threading.Event()
        self._root: tk.Tk | None = None
        self._thread_id: int | None = None

    def run_mainloop(self) -> None:
        """Start the hidden Tk root and process queued UI tasks on the main thread."""
        self._thread_id = threading.get_ident()
        root = tk.Tk()
        root.withdraw()
        self._root = root
        self._started.set()

        def _poll() -> None:
            if self._stop_requested.is_set():
                root.quit()
                return
            while True:
                try:
                    fn, args, kwargs, done_ev, result_box = self._queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    val = fn(*args, master=root, **kwargs)
                    if result_box is not None:
                        result_box["value"] = val
                except Exception as exc:
                    if result_box is not None:
                        result_box["error"] = exc
                finally:
                    if done_ev is not None:
                        done_ev.set()
            root.after(50, _poll)

        root.after(50, _poll)
        try:
            root.mainloop()
        finally:
            self._started.clear()
            try:
                root.destroy()
            except tk.TclError:
                pass
            self._root = None

    def dispatch_async(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Queue a non-blocking UI dialog call to run on the main thread."""
        if self._root is not None and threading.get_ident() == self._thread_id:
            fn(*args, master=self._root, **kwargs)
            return
        self._queue.put((fn, args, kwargs, None, None))

    def dispatch_sync(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Queue a UI dialog call on the main thread and wait for its return value."""
        if self._root is not None and threading.get_ident() == self._thread_id:
            return fn(*args, master=self._root, **kwargs)
        if self._root is None:
            return fn(*args, **kwargs)

        done = threading.Event()
        result_box: dict[str, Any] = {}
        self._queue.put((fn, args, kwargs, done, result_box))
        done.wait()
        if "error" in result_box:
            raise result_box["error"]
        return result_box.get("value")

    def stop(self) -> None:
        self._stop_requested.set()


def _create_window(title: str, master: tk.Misc | None = None) -> tuple[tk.Misc, bool]:
    """Create a Toplevel when a Tk master exists, or a standalone Tk root otherwise."""
    if master is not None:
        win = tk.Toplevel(master)
        owns_root = False
    else:
        win = tk.Tk()
        owns_root = True
    win.title(title)
    return win, owns_root


def _select_all(event: tk.Event) -> str:
    widget = event.widget
    if isinstance(widget, (tk.Entry, ttk.Entry)):
        widget.select_range(0, tk.END)
        widget.icursor(tk.END)
    return "break"


def prompt_signaling_url(current_url: str = "", master: tk.Misc | None = None) -> str | None:
    """Prompt the user for the Render WSS signaling URL using a custom focused dialog."""
    win, owns_root = _create_window("Laptop Remote — Signaling URL", master=master)
    win.resizable(False, False)

    result: dict[str, str | None] = {"url": None}
    closed = False

    def _close() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        if owns_root:
            win.quit()
        win.destroy()

    def _submit(_event: Any = None) -> None:
        entered = url_var.get().strip()
        result["url"] = entered if entered else None
        _close()

    def _cancel(_event: Any = None) -> None:
        result["url"] = None
        _close()

    frame = ttk.Frame(win, padding=16)
    frame.pack(fill="both", expand=True)

    ttk.Label(
        frame,
        text="Enter your WebSocket signaling URL (e.g. wss://your-app.onrender.com):",
        font=("Segoe UI", 9),
    ).pack(anchor="w", pady=(0, 8))

    url_var = tk.StringVar(value=current_url or "")
    entry = ttk.Entry(frame, textvariable=url_var, width=48)
    entry.pack(fill="x", pady=(0, 12))
    entry.bind("<Control-a>", _select_all)
    entry.bind("<Control-A>", _select_all)
    entry.bind("<Return>", _submit)
    entry.bind("<KP_Enter>", _submit)

    btn_row = ttk.Frame(frame)
    btn_row.pack(fill="x")
    ttk.Button(btn_row, text="Cancel", command=_cancel).pack(side="right")
    ttk.Button(btn_row, text="OK", command=_submit).pack(side="right", padx=(0, 8))

    win.bind("<Escape>", _cancel)
    win.protocol("WM_DELETE_WINDOW", _cancel)

    win.update_idletasks()
    win.deiconify()
    win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    entry.focus_set()
    win.after(150, lambda: win.winfo_exists() and win.attributes("-topmost", False))
    if current_url:
        entry.select_range(0, tk.END)

    if owns_root:
        win.mainloop()
    else:
        win.grab_set()
        win.wait_window()

    return result["url"]


def show_status_dialog(
    status: str,
    detail: str,
    room_id: str,
    signaling_url: str,
    device_count: int,
    master: tk.Misc | None = None,
) -> None:
    """Display current connection status and host room information."""
    win, owns_root = _create_window("Laptop Remote — Status", master=master)
    win.resizable(False, False)

    frame = ttk.Frame(win, padding=16)
    frame.pack(fill="both", expand=True)

    rows = [
        ("Status:", f"{status.upper()} ({detail})"),
        ("Host Room ID:", room_id),
        ("Signaling URL:", signaling_url or "Not configured"),
        ("Paired Devices:", str(device_count)),
    ]
    for idx, (label, val) in enumerate(rows):
        ttk.Label(frame, text=label, font=("Segoe UI", 9, "bold")).grid(row=idx, column=0, sticky="w", pady=4, padx=(0, 10))
        ttk.Label(frame, text=val, font=("Segoe UI", 9)).grid(row=idx, column=1, sticky="w", pady=4)

    ttk.Button(frame, text="Close", command=win.destroy).grid(row=len(rows), column=0, columnspan=2, pady=(12, 0))
    win.lift()
    win.focus_force()
    if owns_root:
        win.mainloop()


def show_pairing_dialog(
    qr_payload: dict[str, Any],
    pin: str,
    expires_at: float,
    master: tk.Misc | None = None,
) -> None:
    """Display the temporary pairing QR code and one-time PIN."""
    win, owns_root = _create_window("Laptop Remote — Pair New Device", master=master)
    win.resizable(False, False)

    frame = ttk.Frame(win, padding=16)
    frame.pack(fill="both", expand=True)

    qr_json = json.dumps(qr_payload, separators=(",", ":"))
    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=6, border=2)
    qr.add_data(qr_json)
    qr.make(fit=True)
    pil_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    tk_img = ImageTk.PhotoImage(pil_img, master=win)

    img_label = ttk.Label(frame, image=tk_img)
    img_label.image = tk_img
    img_label.pack(pady=(0, 10))

    ttk.Label(frame, text="One-Time PIN:", font=("Segoe UI", 10)).pack()
    ttk.Label(frame, text=pin, font=("Consolas", 22, "bold")).pack(pady=(2, 8))

    remaining = max(0, int(expires_at - time.time()))
    expiry_label = ttk.Label(frame, text=f"Expires in {remaining}s. Do not share this PIN.", font=("Segoe UI", 9))
    expiry_label.pack(pady=(0, 10))

    def _tick() -> None:
        if not win.winfo_exists():
            return
        left = max(0, int(expires_at - time.time()))
        if left <= 0:
            expiry_label.config(text="Pairing session expired.")
            return
        expiry_label.config(text=f"Expires in {left}s. Do not share this PIN.")
        win.after(1000, _tick)

    win.after(1000, _tick)
    ttk.Button(frame, text="Close", command=win.destroy).pack()
    win.lift()
    win.focus_force()
    if owns_root:
        win.mainloop()


def show_manage_devices_dialog(
    list_devices_fn: Callable[[], list[dict[str, Any]]],
    revoke_fn: Callable[[str], bool],
    remove_all_fn: Callable[[], int],
    master: tk.Misc | None = None,
) -> None:
    """Display paired devices and allow revoking or removing all devices."""
    win, owns_root = _create_window("Laptop Remote — Manage Paired Devices", master=master)
    win.geometry("620x340")

    frame = ttk.Frame(win, padding=12)
    frame.pack(fill="both", expand=True)

    columns = ("device_id", "device_name", "paired_at", "status")
    tree = ttk.Treeview(frame, columns=columns, show="headings", height=10)
    tree.heading("device_id", text="Device ID")
    tree.heading("device_name", text="Name")
    tree.heading("paired_at", text="Paired Date")
    tree.heading("status", text="Status")
    tree.column("device_id", width=150)
    tree.column("device_name", width=140)
    tree.column("paired_at", width=210)
    tree.column("status", width=80)
    tree.pack(fill="both", expand=True)

    def _refresh() -> None:
        for item in tree.get_children():
            tree.delete(item)
        for dev in list_devices_fn():
            status = "REVOKED" if dev.get("revoked") else "ACTIVE"
            tree.insert("", "end", values=(dev["device_id"], dev["device_name"], dev["paired_at"], status))

    def _revoke_selected() -> None:
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Laptop Remote", "Select a device to revoke.", parent=win)
            return
        device_id = str(tree.item(sel[0], "values")[0])
        if messagebox.askyesno("Confirm Revoke", f"Revoke access for {device_id}?", parent=win):
            revoke_fn(device_id)
            _refresh()

    def _remove_all() -> None:
        if messagebox.askyesno("Confirm Remove All", "Remove ALL paired devices? This cannot be undone.", parent=win):
            remove_all_fn()
            _refresh()

    btn_row = ttk.Frame(frame)
    btn_row.pack(fill="x", pady=(10, 0))
    ttk.Button(btn_row, text="Revoke Selected", command=_revoke_selected).pack(side="left", padx=(0, 8))
    ttk.Button(btn_row, text="Remove All Devices", command=_remove_all).pack(side="left", padx=(0, 8))
    ttk.Button(btn_row, text="Refresh", command=_refresh).pack(side="left")
    ttk.Button(btn_row, text="Close", command=win.destroy).pack(side="right")

    _refresh()
    win.lift()
    win.focus_force()
    if owns_root:
        win.mainloop()


def show_error_dialog(title: str, message: str, master: tk.Misc | None = None) -> None:
    """Display an error message dialog safely on the main thread."""
    if master is not None:
        messagebox.showerror(title, message, parent=master)
        return
    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showerror(title, message, parent=root)
    finally:
        root.destroy()
