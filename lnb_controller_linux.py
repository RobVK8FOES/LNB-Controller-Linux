#!/usr/bin/env python3
import os
import re
import sys
import glob
import time
import errno
import fcntl
import ctypes
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext


# --- Linux DVB Frontend API (uapi/linux/dvb/frontend.h) ---

_IOC_NRBITS = 8
_IOC_TYPEBITS = 8
_IOC_SIZEBITS = 14
_IOC_DIRBITS = 2

_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + _IOC_NRBITS
_IOC_SIZESHIFT = _IOC_TYPESHIFT + _IOC_TYPEBITS
_IOC_DIRSHIFT = _IOC_SIZESHIFT + _IOC_SIZEBITS

_IOC_NONE = 0
_IOC_WRITE = 1
_IOC_READ = 2


def _IOC(direction, ioc_type, nr, size):
    return (
        (direction << _IOC_DIRSHIFT)
        | (ord(ioc_type) << _IOC_TYPESHIFT)
        | (nr << _IOC_NRSHIFT)
        | (size << _IOC_SIZESHIFT)
    )


def _IO(ioc_type, nr):
    return _IOC(_IOC_NONE, ioc_type, nr, 0)


def _IOR(ioc_type, nr, size):
    return _IOC(_IOC_READ, ioc_type, nr, size)


# Legacy frontend type (fallback if DTV_ENUM_DELSYS is unsupported)
FE_QPSK = 0

# Voltage & 22 kHz tone enums
SEC_VOLTAGE_13 = 0
SEC_VOLTAGE_18 = 1
SEC_VOLTAGE_OFF = 2

SEC_TONE_ON = 0
SEC_TONE_OFF = 1

# Delivery systems (enum fe_delivery_system)
DTV_ENUM_DELSYS = 44
SYS_DVBS = 5
SYS_DVBS2 = 6
DELSYS_NAMES = {
    1: "DVB-C/A",
    2: "DVB-C/B",
    3: "DVB-T",
    4: "DSS",
    5: "DVB-S",
    6: "DVB-S2",
    8: "ISDB-T",
    9: "ISDB-S",
    11: "ATSC",
    16: "DVB-T2",
    17: "TURBO",
    18: "DVB-C/C",
}


class DvbFrontendInfo(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char * 128),
        ("type", ctypes.c_int32),
        ("frequency_min", ctypes.c_uint32),
        ("frequency_max", ctypes.c_uint32),
        ("frequency_stepsize", ctypes.c_uint32),
        ("frequency_tolerance", ctypes.c_uint32),
        ("symbol_rate_min", ctypes.c_uint32),
        ("symbol_rate_max", ctypes.c_uint32),
        ("symbol_rate_tolerance", ctypes.c_uint32),
        ("notifier_delay", ctypes.c_uint32),
        ("caps", ctypes.c_uint32),
    ]


class DtvPropertyBuffer(ctypes.Structure):
    _fields_ = [
        ("data", ctypes.c_uint8 * 32),
        ("len", ctypes.c_uint32),
        ("reserved1", ctypes.c_uint32 * 3),
        ("reserved2", ctypes.c_void_p),
    ]


class DtvPropertyUnion(ctypes.Union):
    _fields_ = [
        ("data", ctypes.c_uint32),
        ("buffer", DtvPropertyBuffer),
    ]


class DtvProperty(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("cmd", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32 * 3),
        ("u", DtvPropertyUnion),
        ("result", ctypes.c_int32),
    ]


class DtvProperties(ctypes.Structure):
    _fields_ = [
        ("num", ctypes.c_uint32),
        ("props", ctypes.POINTER(DtvProperty)),
    ]


FE_GET_INFO = _IOR("o", 61, ctypes.sizeof(DvbFrontendInfo))
FE_SET_TONE = _IO("o", 66)
FE_SET_VOLTAGE = _IO("o", 67)
FE_GET_PROPERTY = _IOR("o", 83, ctypes.sizeof(DtvProperties))


def _sort_key_dvb_path(path):
    m = re.search(r"adapter(\d+)/frontend(\d+)$", path)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return (9999, 9999)


def probe_frontend(path):
    """Query a /dev/dvb/adapterX/frontendY node read-only via Linux DVB ioctls."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        info = DvbFrontendInfo()
        fcntl.ioctl(fd, FE_GET_INFO, info)
        name = info.name.decode("utf-8", errors="replace").strip() or "Unknown Frontend"

        delsys_list = []
        try:
            prop = DtvProperty()
            prop.cmd = DTV_ENUM_DELSYS
            props = DtvProperties(num=1, props=ctypes.pointer(prop))
            fcntl.ioctl(fd, FE_GET_PROPERTY, props)
            count = min(prop.u.buffer.len, 32)
            delsys_list = [prop.u.buffer.data[i] for i in range(count)]
        except OSError:
            pass

        if delsys_list:
            is_dvbs = any(ds in (SYS_DVBS, SYS_DVBS2) for ds in delsys_list)
            sys_labels = [DELSYS_NAMES.get(ds, f"SYS_{ds}") for ds in delsys_list]
        else:
            is_dvbs = info.type == FE_QPSK
            sys_labels = ["DVB-S"] if is_dvbs else [f"TYPE_{info.type}"]

        return {
            "path": path,
            "name": name,
            "is_dvbs": is_dvbs,
            "systems": ", ".join(sys_labels),
        }
    finally:
        os.close(fd)


def scan_linux_dvbs_adapters():
    """Scan /dev/dvb/adapter*/frontend* and return DVB-S/S2 adapters plus any errors."""
    paths = sorted(glob.glob("/dev/dvb/adapter*/frontend*"), key=_sort_key_dvb_path)
    adapters = []
    errors = []

    for path in paths:
        try:
            dev = probe_frontend(path)
            if dev["is_dvbs"]:
                m = re.search(r"adapter(\d+)/frontend(\d+)$", path)
                short_id = f"adapter{m.group(1)}/fe{m.group(2)}" if m else os.path.basename(path)
                dev["display"] = f"{short_id}: {dev['name']}"
                adapters.append(dev)
        except PermissionError:
            errors.append(f"{path}: Permission denied (add user to 'video' group)")
        except OSError as e:
            errors.append(f"{path}: {e.strerror or e}")

    return adapters, errors


class LinuxLNBController:
    def __init__(self, root):
        self.root = root
        self.root.title("LNB Controller")
        self.root.geometry("270x600")
        self.root.minsize(230, 480)

        self.fe_lock = threading.Lock()
        self.fe_fd = None
        self.fe_path = None
        self.op_id = 0
        self.adapter_map = {}  # display string -> device dict

        # --- Adapter selection & control buttons (vertical sidebar layout) ---
        config_frame = tk.Frame(root, padx=10)
        config_frame.pack(fill=tk.X, pady=(8, 4))

        header_row = tk.Frame(config_frame)
        header_row.pack(fill=tk.X)

        tk.Label(
            header_row,
            text="DVB-S2 Adapter:",
            font=("DejaVu Sans", 9, "bold"),
        ).pack(side=tk.LEFT)

        self.adapter_count_var = tk.StringVar(value="")
        tk.Label(
            header_row,
            textvariable=self.adapter_count_var,
            fg="#555555",
            font=("DejaVu Sans", 8),
        ).pack(side=tk.RIGHT)

        self.device_var = tk.StringVar(value="")
        self.device_combo = ttk.Combobox(
            config_frame,
            textvariable=self.device_var,
            state="readonly",
        )
        self.device_combo.pack(fill=tk.X, pady=(3, 6))

        self.scan_btn = tk.Button(
            config_frame,
            text="Scan Adapters",
            font=("DejaVu Sans", 9),
            command=self.scan_adapters,
            bg="#d6eaf8",
            fg="#000000",
            activebackground="#aed6f1",
        )
        self.scan_btn.pack(fill=tk.X, pady=(0, 4))

        self.stop_btn = tk.Button(
            config_frame,
            text="Stop / Release Tuner",
            font=("DejaVu Sans", 9, "bold"),
            command=self.release_tuner,
            bg="#f5b7b1",
            fg="#000000",
            activebackground="#f1948a",
        )
        self.stop_btn.pack(fill=tk.X)

        ttk.Separator(root, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=10, pady=6)

        # --- Stacked 4-button LNB quadrant controls ---
        btn_frame = tk.Frame(root, padx=10)
        btn_frame.pack(fill=tk.X)

        buttons = [
            (
                "Low-side horizontal",
                SEC_VOLTAGE_18,
                SEC_TONE_OFF,
                "18V, 22 kHz OFF (9750 LO)",
            ),
            (
                "Low-side vertical",
                SEC_VOLTAGE_13,
                SEC_TONE_OFF,
                "13V, 22 kHz OFF (9750 LO)",
            ),
            (
                "High-side horizontal",
                SEC_VOLTAGE_18,
                SEC_TONE_ON,
                "18V, 22 kHz ON (10600 LO)",
            ),
            (
                "High-side vertical",
                SEC_VOLTAGE_13,
                SEC_TONE_ON,
                "13V, 22 kHz ON (10600 LO)",
            ),
        ]

        self.default_btn_bg = root.cget("bg")
        self.btn_widgets = []
        for idx, (label, voltage, tone, desc) in enumerate(buttons):
            btn = tk.Button(
                btn_frame,
                text=label,
                font=("DejaVu Sans", 10, "bold"),
                height=2,
                command=lambda i=idx, l=label, v=voltage, t=tone, d=desc: self.set_lnb(
                    i, l, v, t, d
                ),
            )
            btn.pack(fill=tk.X, pady=3)
            self.btn_widgets.append(btn)

        # --- Status & log output ---
        self.status_var = tk.StringVar(value="Ready (Native Linux DVB API)")
        self.status_label = tk.Label(
            root,
            textvariable=self.status_var,
            anchor="w",
            justify=tk.LEFT,
            wraplength=245,
            padx=10,
            font=("DejaVu Sans", 8, "italic"),
        )
        self.status_label.pack(fill=tk.X, pady=(6, 2))
        self.status_label.bind(
            "<Configure>",
            lambda e: self.status_label.config(wraplength=max(120, e.width - 20)),
        )

        self.log_box = scrolledtext.ScrolledText(
            root,
            height=10,
            wrap=tk.WORD,
            bg="#1e1e1e",
            fg="#d4d4d4",
            font=("DejaVu Sans Mono", 8),
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 10))

        self.log("Linux DVB-S2 LNB Controller ready.")
        if sys.platform != "linux":
            self.log(f"WARNING: Running on '{sys.platform}'; Linux /dev/dvb is required.")

        self.scan_adapters(initial=True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def log(self, message):
        self.log_box.insert(tk.END, message + "\n")
        self.log_box.see(tk.END)

    def highlight_active_button(self, active_idx=None):
        for idx, btn in enumerate(self.btn_widgets):
            if active_idx is not None and idx == active_idx:
                btn.configure(bg="#abebc6", fg="#000000", activebackground="#82e0aa")
            else:
                btn.configure(bg=self.default_btn_bg, fg="#000000", activebackground=self.default_btn_bg)

    def scan_adapters(self, initial=False):
        if not initial:
            self.log("\n>>> Scanning /dev/dvb for DVB-S2 adapters...")

        adapters, errors = scan_linux_dvbs_adapters()
        self.adapter_map = {dev["display"]: dev for dev in adapters}
        display_names = [dev["display"] for dev in adapters]

        self.log(f"Found {len(adapters)} DVB-S/S2 adapter(s):")
        for dev in adapters:
            self.log(f"  {dev['display']} [{dev['systems']}]")

        for err in errors:
            self.log(f"  WARN: {err}")

        current = self.device_var.get()
        self.device_combo["values"] = display_names
        self.adapter_count_var.set(f"{len(display_names)} found")

        if display_names:
            if current not in display_names:
                self.device_var.set(display_names[0])
        else:
            self.device_var.set("")

    def _close_fd_locked(self):
        """Power down LNB cleanly and close the open frontend fd (caller holds self.fe_lock)."""
        if self.fe_fd is not None:
            fd = self.fe_fd
            path = self.fe_path
            self.fe_fd = None
            self.fe_path = None
            try:
                fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_OFF)
            except OSError:
                pass
            try:
                fcntl.ioctl(fd, FE_SET_VOLTAGE, SEC_VOLTAGE_OFF)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
            return path
        return None

    def release_tuner(self):
        with self.fe_lock:
            self.op_id += 1
            closed_path = self._close_fd_locked()

        self.highlight_active_button(None)
        if closed_path:
            self.log(f">>> LNB OFF & released {closed_path}")
            self.status_var.set("Stopped (LNB OFF, tuner released)")
        else:
            self.status_var.set("Stopped (No active tuner)")

    def set_lnb(self, btn_idx, label, voltage, tone, desc):
        selected = self.device_var.get()
        dev = self.adapter_map.get(selected)
        if not dev:
            self.log("ERROR: No DVB-S2 adapter selected.")
            self.status_var.set("Error: No adapter selected")
            return

        target_path = dev["path"]
        with self.fe_lock:
            self.op_id += 1
            my_op_id = self.op_id

        self.status_var.set(f"Switching {dev['display']}...")
        threading.Thread(
            target=self._switch_worker,
            args=(my_op_id, btn_idx, dev, target_path, label, voltage, tone, desc),
            daemon=True,
        ).start()

    def _switch_worker(self, my_op_id, btn_idx, dev, target_path, label, voltage, tone, desc):
        try:
            with self.fe_lock:
                if my_op_id != self.op_id:
                    return

                # If switching adapters, release the previous one first
                if self.fe_fd is not None and self.fe_path != target_path:
                    self._close_fd_locked()

                # Open frontend RW if not already held open
                if self.fe_fd is None:
                    self.fe_fd = os.open(target_path, os.O_RDWR | os.O_NONBLOCK)
                    self.fe_path = target_path

                # Apply voltage first, pause briefly for LNB regulator settle, then set 22 kHz tone
                fcntl.ioctl(self.fe_fd, FE_SET_VOLTAGE, voltage)
                time.sleep(0.02)
                fcntl.ioctl(self.fe_fd, FE_SET_TONE, tone)

            self.root.after(0, self._on_switch_ok, my_op_id, btn_idx, dev, label, desc)
        except OSError as e:
            with self.fe_lock:
                if my_op_id == self.op_id:
                    self._close_fd_locked()
            self.root.after(0, self._on_switch_err, my_op_id, dev, e)

    def _on_switch_ok(self, my_op_id, btn_idx, dev, label, desc):
        if my_op_id != self.op_id:
            return
        self.highlight_active_button(btn_idx)
        self.status_var.set(f"{label}\n{desc}\n{dev['display']}")
        self.log(f"\n=== {label} ===")
        self.log(f"Device: {dev['path']}")
        self.log(f"State:  {desc}")

    def _on_switch_err(self, my_op_id, dev, err):
        if my_op_id != self.op_id:
            return
        self.highlight_active_button(None)

        if err.errno == errno.EBUSY:
            msg = f"{dev['path']} is busy (in use by another app)."
        elif err.errno == errno.EACCES:
            msg = f"Permission denied on {dev['path']}. Run: sudo usermod -aG video $USER"
        else:
            msg = f"Failed on {dev['path']}: {err}"

        self.status_var.set(f"Error: {err.strerror or err}")
        self.log(f"ERROR: {msg}")

    def on_close(self):
        self.release_tuner()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = LinuxLNBController(root)
    root.mainloop()
