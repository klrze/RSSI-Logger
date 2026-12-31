#!/usr/bin/env python3
"""AC600 RF RSSI logger for Raspberry Pi 4 (GREEN scans and logs directly)."""

from __future__ import annotations

import argparse
import csv
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

try:
    from gpiozero import Button, LED
except ImportError:
    Button = None  
    LED = None  

try:
    from PIL import Image, ImageDraw, ImageFont  
except ImportError:
    Image = ImageDraw = ImageFont = None  

try:
    import st7789  
except ImportError:
    st7789 = None  


PIN_BTN_RED = 27     
PIN_BTN_GREEN = 22   

PIN_LED_RED = 18     
PIN_LED_GREEN = 17   
IPS_PINS = {
    "scl": 11,
    "sda": 10,
    "res": 25,
    "dc": 24,
    "cs": 8,
    "blk": 9,
}

CSV_FIELDS = [
    "id",
    "burst_id",
    "freq_mhz",
    "ant_id",
    "reflector_cfg",
    "angle_deg",
    "has_foil",
    "rssi_dbm",
    "notes",
]

REFLECTOR_CHOICES = ("none", "flat_15x15", "corner_15x15")
REFLECTOR_SIZE_CM = "15x15"
ANT_ID_AC600 = "ac600_pi4"

FREQ_RE = re.compile(r"\bfreq:\s*(\d+)")
SIGNAL_RE = re.compile(r"\bsignal:\s*(-?\d+(?:\.\d+)?)\s*dBm")
SSID_RE = re.compile(r"^\s*SSID:\s*(.*)$")


class LastAction(str, Enum):
    NONE = "NONE"
    GREEN = "GREEN"


@dataclass
class Sample:
    burst_id: str
    freq_mhz: str
    ant_id: str
    reflector_cfg: str
    angle_deg: float
    has_foil: bool
    rssi_dbm: float | None
    notes: str
    timestamp_utc: str
    status: str


def infer_has_foil(reflector_cfg: str, override: str) -> bool:
    if override == "true":
        return True
    if override == "false":
        return False
    return reflector_cfg.strip().lower() in ("flat_15x15", "corner_15x15")


def run_iw_scan(iface: str, timeout_s: float = 15.0) -> tuple[int, str, str]:
    cmd = ["sudo", "-n", "iw", "dev", iface, "scan"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
    return proc.returncode, proc.stdout, proc.stderr


def parse_iw_matches(
    output: str,
    target_ssid: str,
    target_bssid: str | None = None,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    bssid_filter = target_bssid.lower() if target_bssid else None

    def flush(entry: dict[str, Any] | None) -> None:
        if not entry:
            return
        if target_ssid and entry.get("ssid") != target_ssid:
            return
        if bssid_filter and (entry.get("bssid") or "").lower() != bssid_filter:
            return
        matches.append(entry)

    for line in output.splitlines():
        if line.startswith("BSS "):
            flush(current)
            bssid = line.split()[1].split("(")[0]
            current = {"bssid": bssid, "ssid": None, "freq": None, "signal": None}
            continue
        if current is None:
            continue
        if m := FREQ_RE.search(line):
            current["freq"] = int(m.group(1))
        if m := SIGNAL_RE.search(line):
            current["signal"] = float(m.group(1))
        if m := SSID_RE.search(line):
            current["ssid"] = m.group(1).strip()

    flush(current)
    return matches


class IPSDisplay:
    """Thread-safe 240x320 ST7789 IPS telemetry renderer with console fallback."""

    def __init__(
        self,
        enabled: bool = True,
        width: int = 240,
        height: int = 320,
        rotation: int = 0,
        spi_speed_hz: int = 40_000_000,
    ) -> None:
        self.width = width
        self.height = height
        self.rotation = rotation
        self._font = ImageFont.load_default() if ImageFont is not None else None
        self._lock = threading.Lock()
        self._disp: Any = None
        self._blk_led: Any = None
        self.enabled = enabled and (Image is not None) and (st7789 is not None)

        if self.enabled:
            self._init_driver(spi_speed_hz)

    def _init_driver(self, spi_speed_hz: int) -> None:
        if LED is not None:
            try:
                self._blk_led = LED(IPS_PINS["blk"], active_high=True)
                self._blk_led.on()
            except Exception:
                self._blk_led = None

        try:
            self._disp = st7789.ST7789(
                port=0,
                cs=0,
                dc=IPS_PINS["dc"],
                rst=IPS_PINS["res"],
                backlight=IPS_PINS["blk"],
                width=self.width,
                height=self.height,
                rotation=self.rotation,
                spi_speed_hz=spi_speed_hz,
            )
        except TypeError:
            self._disp = st7789.ST7789(
                port=0,
                cs=0,
                dc=IPS_PINS["dc"],
                rst=IPS_PINS["res"],
                width=self.width,
                height=self.height,
                rotation=self.rotation,
                spi_speed_hz=spi_speed_hz,
            )
        except Exception as exc:
            print(f"[IPS-ERR] ST7789 init failed, using console fallback: {exc}")
            self._disp = None
            self.enabled = False
            return

        if hasattr(self._disp, "begin"):
            try:
                self._disp.begin()
            except Exception as exc:
                print(f"[IPS-ERR] ST7789 begin() warning: {exc}")

        if hasattr(self._disp, "set_backlight"):
            try:
                self._disp.set_backlight(1)
            except Exception:
                pass

    def render(
        self,
        last_action: LastAction,
        state_label: str,
        sample: Sample | None,
        status_msg: str,
        saved_count: int,
    ) -> None:
        lines = [
            f"LAST: {last_action.value} | STATE: {state_label}",
            f"SAVED: {saved_count}",
        ]
        if sample is not None:
            rssi_txt = f"{sample.rssi_dbm:.1f} dBm" if sample.rssi_dbm is not None else "N/A"
            lines.extend(
                [
                    f"RSSI: {rssi_txt}  FREQ: {sample.freq_mhz}",
                    f"ANT: {sample.ant_id}  ANG: {sample.angle_deg}",
                    f"CFG: {sample.reflector_cfg}  FOIL: {int(sample.has_foil)}",
                    f"BURST: {sample.burst_id}",
                ]
            )
        else:
            lines.append("RSSI: --.- dBm (press GREEN)")
        lines.append(f"MSG: {status_msg}")

        if not self.enabled or self._disp is None:
            print("[IPS] " + " | ".join(lines))
            return

        img = Image.new("RGB", (self.width, self.height), (12, 16, 24))
        draw = ImageDraw.Draw(img)
        y = 14
        for idx, line in enumerate(lines):
            color = (90, 240, 130) if idx == 0 else (235, 240, 245)
            draw.text((10, y), line[:38], fill=color, font=self._font)
            y += 32

        with self._lock:
            try:
                self._disp.display(img)
            except Exception as exc:
                print(f"[IPS-ERR] display() failed: {exc}")
        print("[IPS-BUF] " + " | ".join(lines))

    def close(self) -> None:
        with self._lock:
            if self._disp is not None and hasattr(self._disp, "set_backlight"):
                try:
                    self._disp.set_backlight(0)
                except Exception:
                    pass
            if self._blk_led is not None:
                try:
                    self._blk_led.off()
                    self._blk_led.close()
                except Exception:
                    pass


class CSVStore:
    def __init__(self, path: Path) -> None:
        self.path = path.expanduser()
        self._next_id = self._load_next_id()

    def ensure_initialized(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            with self.path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
                writer.writeheader()

    def _load_next_id(self) -> int:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 1
        max_id = 0
        with self.path.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    val = int(row.get("id", 0))
                    if val > max_id:
                        max_id = val
                except (ValueError, TypeError):
                    continue
        return max_id + 1

    def append_sample(self, sample: Sample) -> int:
        self.ensure_initialized()
        row_id = self._next_id
        with self.path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            writer.writerow(
                {
                    "id": row_id,
                    "burst_id": sample.burst_id,
                    "freq_mhz": sample.freq_mhz,
                    "ant_id": sample.ant_id,
                    "reflector_cfg": sample.reflector_cfg,
                    "angle_deg": sample.angle_deg,
                    "has_foil": int(sample.has_foil),
                    "rssi_dbm": "" if sample.rssi_dbm is None else sample.rssi_dbm,
                    "notes": sample.notes,
                }
            )
        self._next_id += 1
        return row_id


class RFLoggerController:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.lock = threading.Lock()
        self.stop_event = threading.Event()

        self.last_action = LastAction.NONE
        self.saved_count = 0

        self.has_foil = infer_has_foil(args.reflector, args.has_foil)
        self.store = CSVStore(Path(args.out))
        if not args.defer_csv:
            self.store.ensure_initialized()

        self.display = IPSDisplay(
            enabled=not args.no_display,
            width=240,
            height=320,
            rotation=args.rotation,
        )

        self.led_green = LED(PIN_LED_GREEN, active_high=True) if LED else None
        self.btn_green = (
            Button(PIN_BTN_GREEN, pull_up=True, bounce_time=0.08) if Button else None
        )

        if self.btn_green:
            self.btn_green.when_pressed = self.capture_and_log

        if self.led_green:
            self.led_green.off()

        self.display.render(
            last_action=self.last_action,
            state_label="WAIT_GREEN",
            sample=None,
            status_msg="Ready: press GREEN to log",
            saved_count=self.saved_count,
        )

    def _acquire_ac600(self) -> tuple[float | None, str, str]:
        if self.args.dry_run:
            return -52.5, str(self.args.freq_mhz), "dry_run_ac600"
        try:
            rc, out, err = run_iw_scan(self.args.iface, timeout_s=self.args.timeout)
        except subprocess.TimeoutExpired:
            return None, str(self.args.freq_mhz), "iw_timeout"
        if rc != 0:
            msg = (err.strip() or out.strip() or f"rc={rc}")[:80]
            return None, str(self.args.freq_mhz), f"iw_fail:{msg}"
        hits = parse_iw_matches(out, self.args.ssid, self.args.bssid)
        if not hits:
            return None, str(self.args.freq_mhz), "iw_no_match"
        best = max(
            hits,
            key=lambda h: h["signal"] if h["signal"] is not None else -999.0,
        )
        freq = str(best["freq"] or self.args.freq_mhz)
        note = f"bssid={best['bssid']} ssid={best['ssid']}"
        return best["signal"], freq, note

    def capture_and_log(self) -> None:
        """GREEN button: scan AC600 RSSI and immediately append to CSV."""
        with self.lock:
            self.last_action = LastAction.GREEN
            if self.led_green:
                self.led_green.on()

            rssi, freq, diag = self._acquire_ac600()
            refl_tag = (
                f"refl_size={REFLECTOR_SIZE_CM}cm"
                if self.args.reflector != "none"
                else "refl_size=none"
            )
            combined_notes = " | ".join(p for p in [self.args.notes, refl_tag, diag] if p)
            sample = Sample(
                burst_id=self.args.burst_id,
                freq_mhz=freq,
                ant_id=ANT_ID_AC600,
                reflector_cfg=self.args.reflector,
                angle_deg=self.args.angle,
                has_foil=self.has_foil,
                rssi_dbm=rssi,
                notes=combined_notes,
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                status="LOGGED" if rssi is not None else "ERR",
            )

            if rssi is None and not self.args.log_errors:
                self.display.render(
                    last_action=self.last_action,
                    state_label="READ_ERR",
                    sample=sample,
                    status_msg=f"SKIPPED ({diag})",
                    saved_count=self.saved_count,
                )
                return

            row_id = self.store.append_sample(sample)
            self.saved_count += 1
            self.display.render(
                last_action=self.last_action,
                state_label="LOGGED",
                sample=sample,
                status_msg=f"LOGGED id={row_id} -> {self.args.out}",
                saved_count=self.saved_count,
            )

    def close(self) -> None:
        if self.led_green:
            self.led_green.off()
            self.led_green.close()
        if self.btn_green:
            self.btn_green.close()
        self.display.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="AC600 RF RSSI logger (GREEN=scan & log)")
    p.add_argument("--iface", default="wlan1", help="AC600 Linux Wi-Fi interface")
    p.add_argument("--ssid", default="", help="Optional target SSID filter for AC600")
    p.add_argument("--bssid", default=None, help="Optional target BSSID filter for AC600")
    p.add_argument("--freq-mhz", type=int, default=2437, help="Fallback 2.4 GHz frequency")
    p.add_argument("--angle", type=float, required=True, help="Station orientation in degrees")
    p.add_argument(
        "--reflector",
        choices=REFLECTOR_CHOICES,
        default="none",
        help="2.4 GHz reflector setup: none, flat_15x15, or corner_15x15",
    )
    p.add_argument(
        "--has-foil",
        choices=["auto", "true", "false"],
        default="auto",
        help="Override foil flag (default: infer from --reflector)",
    )
    p.add_argument(
        "--burst-id",
        default=datetime.now(timezone.utc).strftime("burst_%Y%m%d_%H%M%S"),
        help="Burst identifier for CSV rows",
    )
    p.add_argument("--out", default="rssi_samples.csv", help="Output CSV path")
    p.add_argument("--notes", default="", help="Free-text notes appended to rows")
    p.add_argument("--timeout", type=float, default=10.0, help="Scan timeout (s)")
    p.add_argument("--rotation", type=int, default=0, help="IPS rotation (0, 90, 180, 270)")
    p.add_argument(
        "--defer-csv",
        action="store_true",
        help="Only create output CSV on first logged sample",
    )
    p.add_argument(
        "--log-errors",
        action="store_true",
        help="Append rows even when scan returns no RSSI",
    )
    p.add_argument("--no-display", action="store_true", help="Disable PIL SPI render hook")
    p.add_argument("--dry-run", action="store_true", help="Simulate RSSI reads for bench tests")
    return p


def main() -> int:
    args = build_parser().parse_args()
    controller = RFLoggerController(args)

    def handle_signal(_signum: int, _frame: Any) -> None:
        controller.stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    print(
        f"logger.py running | out={args.out} angle={args.angle} "
        f"reflector={args.reflector} burst={args.burst_id}"
    )
    try:
        while not controller.stop_event.wait(0.25):
            pass
    finally:
        controller.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())