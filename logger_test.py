import argparse
import re
import subprocess
import sys
import time

SSID_RE = re.compile(r"^\s*SSID:\s*(.*)$")
SIGNAL_RE = re.compile(r"signal:\s*(-?\d+(?:\.\d+)?)\s*dBm")
FREQ_RE = re.compile(r"freq:\s*(\d+)")


def run_scan(iface: str, timeout: int = 25) -> tuple[int, str, str]:
    cmd = ["sudo", "-n", "iw", "dev", iface, "scan"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def parse_matches(output: str, target_ssid: str) -> list[dict]:
    matches = []
    current = None

    for line in output.splitlines():
        if line.startswith("BSS "):
            if current and current.get("ssid") == target_ssid:
                matches.append(current)
            bssid = line.split()[1].split("(")[0]
            current = {"bssid": bssid, "ssid": None, "freq": None, "signal": None}
            continue

        if current is None:
            continue

        m_freq = FREQ_RE.search(line)
        if m_freq:
            current["freq"] = int(m_freq.group(1))

        m_sig = SIGNAL_RE.search(line)
        if m_sig:
            current["signal"] = float(m_sig.group(1))

        m_ssid = SSID_RE.match(line)
        if m_ssid:
            current["ssid"] = m_ssid.group(1).strip()

    if current and current.get("ssid") == target_ssid:
        matches.append(current)

    return matches


def main() -> int:
    parser = argparse.ArgumentParser(description="Quick RSSI receiver check for ESP32-C3 beacon")
    parser.add_argument("--iface", default="wlan1")
    parser.add_argument("--ssid", default="RF_TEST_C3")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()

    print(f"Testing receive on iface={args.iface} target_ssid={args.ssid} attempts={args.attempts}")

    seen = 0
    for i in range(1, args.attempts + 1):
        t0 = time.monotonic()
        try:
            rc, out, err = run_scan(args.iface)
        except subprocess.TimeoutExpired:
            print(f"[{i}/{args.attempts}] TIMEOUT running iw scan")
            continue

        elapsed = time.monotonic() - t0
        if rc != 0:
            msg = err.strip() or out.strip() or f"exit code {rc}"
            print(f"[{i}/{args.attempts}] SCAN FAILED ({elapsed:.2f}s): {msg}")
            if "password" in msg.lower() or "sudo" in msg.lower():
                print("Hint: sudo -n needs NOPASSWD for iw, or run once with interactive sudo.")
            continue

        hits = parse_matches(out, args.ssid)
        if not hits:
            print(f"[{i}/{args.attempts}] NO MATCH ({elapsed:.2f}s) — {args.ssid} not in scan dump")
        else:
            for h in hits:
                seen += 1
                print(
                    f"[{i}/{args.attempts}] HIT ({elapsed:.2f}s) "
                    f"bssid={h['bssid']} freq={h['freq']} MHz signal={h['signal']} dBm"
                )

        if i < args.attempts:
            time.sleep(args.interval)

    print(f"Summary: {seen} beacon sighting(s) across {args.attempts} attempt(s).")
    return 0 if seen > 0 else 1


if __name__ == "__main__":
    sys.exit(main())