# Troubleshooting

Use the commands below to diagnose network discovery, printing, scanning, or SNMP issues.

---

## 1. Printer Not Detected in CUPS

Check which printers CUPS currently knows about:

```bash
lpstat -a
lpstat -v
```

Make sure the CUPS and Avahi (mDNS) services are running:

```bash
systemctl status cups avahi-daemon
```

If your Brother network printer is not listed yet, add it via **GNOME Settings → Printers → Add Printer** (driverless IPP Everywhere works out of the box on modern Brother models) or open `http://localhost:631/admin`.

---

## 2. Live Supply Levels Not Updating (IPP Direct)

Brother Center queries `ipp://<PRINTER_IP>/ipp/print` directly using `ipptool` to get real-time toner levels. Test connectivity manually (replace `192.0.2.46` with your printer's IP):

```bash
ipptool -tv ipp://192.0.2.46/ipp/print get-printer-attributes.test | grep -E "marker-|printer-state"
```

* If your printer's IP is not detected automatically, enter it manually in **Settings → Fixed IP address**.
* If direct IPP is blocked or the printer is connected via USB only, Brother Center falls back gracefully to the **CUPS cache**.

---

## 3. Scanner Not Found

### Option A: Driverless AirScan / eSCL (recommended)
Since **v1.4.0**, Brother Center automatically builds **direct TCP eSCL URIs** (`airscan:escl:<Name>:http://<PRINTER_IP>:80/eSCL/`) using `airscan-discover` and direct `/eSCL/ScannerCapabilities` probing. This avoids ephemeral `airscan:e0:` / `airscan:w1:` index mismatches (`open of device airscan:w1:... failed: Invalid argument`) that commonly occur when mDNS times out or when a firewall (`ufw` / `firewalld`) blocks WS-Discovery UDP port `3702` replies.

Verify that `sane-airscan` detects your scanner or responds directly on TCP:

```bash
airscan-discover
scanimage -L
curl -s http://192.0.2.46:80/eSCL/ScannerCapabilities | head -n 15
```

* Make sure **AirPrint / eSCL** is enabled in your printer's Web Interface (`http://<PRINTER_IP>`).
* If mDNS is blocked on your network, enter your printer's IP in **Settings → Fixed IP address** — Brother Center will still discover the eSCL scanner over direct TCP.
* On **Fedora**, check that your firewall zone allows mDNS (`5353/udp`) if you rely on zero-config discovery:
  ```bash
  sudo firewall-cmd --list-services
  sudo firewall-cmd --add-service=mdns --permanent && sudo firewall-cmd --reload
  ```

### Option B: Official Brother `brscan5` / `brscan4` Driver
If you use Brother's proprietary scanner driver over the network, verify registration:

```bash
brsaneconfig5 -q
```

To register your printer's IP with `brscan5` (replace model and IP):

```bash
sudo brsaneconfig5 -a name=Brother model=DCP-L3560CDW ip=192.0.2.46
```

---

## 4. Counters & Maintenance (SNMP) Section Not Displayed

The **Counters & Maintenance** section only appears when the printer responds to standard **RFC 3805 (Printer-MIB)** SNMPv2c queries on **UDP port 161** (community `public`).

* USB-only printers do not expose SNMP over IP, so the section stays hidden automatically.
* On some routers/printers, SNMP may be disabled in the printer's network settings (`http://<PRINTER_IP>` → Network → Protocol → SNMP).

You can quickly test whether your printer answers SNMP from Python:

```bash
python3 -c "from brother_center.snmp_client import query_snmp_maintenance; print(query_snmp_maintenance('192.0.2.46'))"
```

---

## 5. Missing App Icon in Dock / Launcher

After updating the package, refresh the desktop and icon caches if GNOME still shows an old cached icon:

```bash
sudo gtk-update-icon-cache -f -t /usr/share/icons/hicolor
sudo update-desktop-database /usr/share/applications
```

Then close and reopen **Brother Center**.
