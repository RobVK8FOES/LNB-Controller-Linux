# Linux DVB-S2 LNB Controller

A lightweight, standalone Python GUI for manually controlling the voltage (13V/18V) and 22 kHz tone of a Universal LNB using a Linux DVB-S/S2 tuner.

Designed with a compact vertical layout so it can sit neatly alongside SDR software, spectrum analyzers, or dish-alignment tools. It communicates directly with `/dev/dvb/adapter*/frontend*` via the native Linux DVB Frontend API (`ioctl`) with no external CLI dependencies.

## Features

- **Automatic Adapter Discovery:** Scans `/dev/dvb` and filters for DVB-S and DVB-S2 frontends.
- **Four Universal LNB Quadrants:**
  - **Low-side horizontal:** 18V, 22 kHz OFF (9750 MHz LO)
  - **Low-side vertical:** 13V, 22 kHz OFF (9750 MHz LO)
  - **High-side horizontal:** 18V, 22 kHz ON (10600 MHz LO)
  - **High-side vertical:** 13V, 22 kHz ON (10600 MHz LO)
- **Clean Power-Down:** Safely disables the 22 kHz tone, turns off LNB voltage, and releases the tuner when stopped or closed.
- **Zero Pip Dependencies:** Uses only the Python 3 standard library (`tkinter`, `ctypes`, `fcntl`).
- **Live Status Log:** Displays detected adapters, active LNB state, and clear error hints for busy or permission-restricted devices.

## Requirements

- Linux with a supported DVB-S/S2 tuner driver exposing `/dev/dvb/adapter*/frontend*`
- Python 3
- Tkinter (often packaged separately on Linux):
  - **Debian / Ubuntu:** `sudo apt install python3-tk`
  - **Fedora:** `sudo dnf install python3-tkinter`
  - **Arch Linux:** `sudo pacman -S tk`

## Permissions

Your user account needs read/write access to `/dev/dvb` devices (typically granted via the `video` group):

```bash
sudo usermod -aG video $USER
```

Log out and back in for the group change to take effect.

## Usage

Run the script directly with Python 3:

```bash
python3 lnb_controller_linux.py
```

Or make it executable:

```bash
chmod +x lnb_controller_linux.py
./lnb_controller_linux.py
```

1. Select your tuner from the **DVB-S2 Adapter** dropdown (or click **Scan Adapters** if you plugged in a USB tuner after launch).
2. Click one of the four quadrant buttons to power the LNB and lock it into that band/polarization.
3. Click **Stop / Release Tuner** (or close the window) to turn off LNB power and free the device for other applications.

## Notes

- Because the app holds the frontend open in read-write mode to keep the LNB powered, other DVB applications cannot use the same tuner until you click **Stop / Release Tuner**.
- Supports standard 13V/18V and 22 kHz switching only (no DiSEqC commands).
