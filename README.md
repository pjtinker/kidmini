# KidPrint 🦖🖨️

KidPrint is a kid-proof print launcher for an **Original Prusa MINI/MINI+**. An Android tablet shows big picture buttons. A small server (a Raspberry Pi is ideal) talks to the printer through PrusaLink and uses a camera to make sure the plate is empty before anything starts.

```
 Android tablet  ──Wi-Fi──►  KidPrint server (Pi)  ──Ethernet cable──►  Prusa MINI
 (kiosk browser)             │  library/ (pre-sliced)   (PrusaLink API)
                             └─ camera ◄── USB webcam / Pi cam pointed at the bed
```

**Kid flow:** *Who's printing?* → pick a picture → **Print it!** → the picture "prints" from the bottom up while the real one does → 🎉 *Dino is ready! Go get it!* → kid takes it off → camera sees an empty plate → ready for the next one.

The tablet reads every screen out loud, so a 5-year-old who can't read can still use it. Hold the 🖨️ logo for 3 seconds to get to the grown-up page.

## Safety model

KidPrint only starts a print if all of these are true:

1. You put the file in `library/` yourself. Kids can only pick from what's there, and per-kid shelves are supported.
2. The printer reports idle.
3. The camera has seen an empty bed for several frames in a row, with no motion (hands) in view.
4. A fresh re-check passes at the moment the button is pressed.
5. The kid hasn't used up their daily allowance.

Anything unexpected sends the tablet to an *Ask a grown-up* screen. That includes printer errors or pauses, a missing calibration, a dark or unavailable camera, and an unreachable printer. If something fails, the result is "can't print", never "print anyway".

Even so, the MINI is open-frame with a hot nozzle. Put it somewhere small hands can't reach while it's running, and make the "wait for the grown-up" rule real.

## Hardware

| Part | Notes |
|---|---|
| Raspberry Pi 4/5 (or any always-on Linux box) | Runs the server. |
| Camera | A Pi Camera Module 3 (wide) or any UVC USB webcam. An `http` snapshot camera such as an ESP32-CAM also works. |
| Fixed camera mount | Mount it in front of and above the printer so it looks down at the whole print sheet. It must **not** move with the bed. A printable stand for the Pi 5, Camera Module 3 and an LED strip is in `hardware/` (see below). |
| Light | A small LED strip or desk lamp aimed at the bed, **always on**. Steady lighting is the single biggest factor in detection reliability. |
| MINI network | A short Ethernet patch cable from the MINI straight to the Pi (see setup step 1). The Pi joins your home Wi-Fi. Firmware **5.1+** is needed for the v1 API. |

### Printable stand
![KidPrint stand](docs/stand.png)

`hardware/kidprint_stand.scad` is a freestanding case and camera stand for the **right-hand side** of the MINI: Pi 5 in the upright, Camera Module 3 (standard lens, 200 mm ribbon) and a 10 mm LED strip in the tilting head, cables and ballast in the base. The six parts in `hardware/stl/` are already oriented for printing, need no supports and fit the MINI. You need 14 M3x10 screws, 2 M3x12 screws and 6 M3 nuts. Put 1 kg or so of ballast in the base.

Stand it about 50 mm to the right of the print sheet, centred on the **parked** bed, and check by hand that the printer's arm and the bed clear it over their full travel.

## Setup

### 1. Connect the printer to the Pi
Only the Pi talks to the MINI, so the printer doesn't need to be on your home network. Run a short Ethernet cable from the MINI straight to the Pi, and put the Pi on your home Wi-Fi. The tablet reaches the Pi over Wi-Fi, and no cable needs to run to your router. (If the MINI and Pi are both already on your home network, that works too. Skip to the last step below and use the IP address shown on the printer.)

1. Install **Raspberry Pi OS (64-bit)** and connect the Pi to your Wi-Fi. Raspberry Pi Imager can set this up. Then turn off Wi-Fi power saving so the tablet stays responsive:
   ```bash
   nmcli con show                     # find the Wi-Fi connection name (Imager calls it "preconfigured")
   sudo nmcli con modify preconfigured 802-11-wireless.powersave 2
   ```
2. Make the Pi's Ethernet port hand out an address to the printer. The Pi takes `10.42.0.1` on that cable and shares its internet connection with the printer:
   ```bash
   sudo nmcli con add type ethernet ifname eth0 con-name printer-link \
     ipv4.method shared connection.autoconnect-priority 100
   sudo nmcli con up printer-link
   ```
   If this complains about `dnsmasq`, run `sudo apt install dnsmasq-base` and try again.
3. Connect the MINI's Ethernet port to the Pi with an ordinary patch cable, then restart the printer. Under **Settings → Network**, the printer should show a `10.42.0.x` address.
4. Pin the printer to a fixed address so `config.yaml` never needs changing. The lease file shows the printer's MAC address next to its IP:
   ```bash
   cat /var/lib/NetworkManager/dnsmasq-eth0.leases
   echo "dhcp-host=<MINI MAC>,10.42.0.50" | sudo tee /etc/NetworkManager/dnsmasq-shared.d/kidprint-printer.conf
   sudo nmcli con down printer-link && sudo nmcli con up printer-link
   ```
   Restart the printer again. It should now show `10.42.0.50`.
5. On the printer, open **Settings → Network → PrusaLink** and note the **password**. The username is always `maker`. Check from the Pi that it answers:
   ```bash
   curl --digest -u maker:<password> http://10.42.0.50/api/v1/status
   ```
   This should return JSON with the printer state. If you get a 401 error, the password is wrong.

Because the printer is only reachable through the Pi, add files by copying them into the Pi's `library/` folder, not by uploading from PrusaSlicer.

### 2. Make the bed always end in the same place
The MINI is a bed-slinger: the bed moves front to back. To compare camera frames with a reference, the bed has to be **in the same spot every time the camera checks it**. KidPrint guarantees this two ways:

- **Every kid print ends with the same park move.** In PrusaSlicer, make a copy of your MINI printer profile called "MINI – KidPrint". Append this to **Printer Settings → Custom G-code → End G-code**:
  ```gcode
  ; KidPrint park (keep identical to tools/park.gcode)
  G90
  G1 Z{max(max_layer_z + 10, 150)} F720
  G1 X178 Y178 F4200
  ```
- **`tools/park.gcode`** homes the printer and then makes the same move. KidPrint runs it when the bed position is unknown: after a reboot, after a stopped print, or when a kid taps *"I took it off!"* but the camera still sees something (the bed may have slid while the plate was pulled off).

Pick the park position to suit your camera. Moving the head to one side (X178) and up (Z150) keeps it out of the view of the plate. Whatever you choose, keep the profile and `park.gcode` identical.

### 3. Build the library
Slice models with the KidPrint profile and **export the files straight into `library/`**. KidPrint reads the thumbnail and estimated time from the sliced file. Binary `.bgcode` and plain `.gcode` both work, and the QOI thumbnails the MINI profile uses are converted automatically. If a card shows 🧩 instead of a picture, add `300x300/PNG` under **Printer Settings → General → G-code thumbnails**.

To set a friendlier title or restrict who sees an item, add a sidecar file with the same name:
```yaml
# library/rocket.yaml
title: Big Rocket
kids: [big]        # only on this kid's shelf (default: all)
order: 1           # sort first
hidden: false
```
Then tap **Rescan library** on the grown-up page.

Good picks for kids are short prints (under 45 minutes) that are PLA, single-piece and need no supports: fidget toys, name tags, cookie cutters, print-in-place animals. Cards show 🐇 quick / 🐢 a while / 🐌 long based on the estimate.

### 4. Install and run the server
```bash
git clone <this> kidprint && cd kidprint
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml    # edit printer host/password, kids, PIN
KIDPRINT_CONFIG=config.yaml uvicorn kidprint.app:app --host 0.0.0.0 --port 8000
```
In `config.yaml`, set `printer.host: http://10.42.0.50`.

To run it at boot, install `tools/kidprint.service`. It assumes a user named `pi`, so this command swaps in your own username and home folder:
```bash
sed -e "s/^User=pi/User=$USER/" -e "s#/home/pi#$HOME#g" tools/kidprint.service \
  | sudo tee /etc/systemd/system/kidprint.service
sudo systemctl daemon-reload && sudo systemctl enable --now kidprint
```

For a Pi ribbon camera such as the **Camera Module 3**, set `camera.kind: rpicam`. KidPrint runs `rpicam-vid` (part of Raspberry Pi OS, including Lite) in the background and uses its newest frame. Only one program can use the camera at a time, so stop KidPrint before testing with `rpicam-still`. Keep `--mode 2304:1296` in `camera.rpicam_args`: without it the Camera Module 3 crops a 1280x720 picture to the middle two thirds of its view. Also fix the focus there (for example `--autofocus-mode manual --lens-position 4.3`), because autofocus hunting can look like change on the bed. For a USB webcam, use `camera.kind: opencv`. Any MJPEG or snapshot server works with `camera.kind: http`.

### 5. Calibrate the camera
Open `http://<pi>:8000/parent` and enter the PIN, then:
1. **Park bed**: the printer homes and parks.
2. **Set bed area**: tap the 4 corners of the print sheet on the camera image, then **Save**. Leave out anything that moves, such as the head and cables.
3. With the plate **empty and seated**, tap **Calibrate empty bed**. This takes 7 frames and learns both the empty plate and its normal noise, such as the sparkle of a textured PEI sheet.

Test it: put a small print on the bed and watch the status change to *object on the bed*, with a red circle on the camera view. If there are false alarms, raise `bed.min_blob_area_frac` or `diff_threshold`. If it misses small parts, lower them. Recalibrate if you move the camera or change the light.

### 6. Set up the tablet
- In Chrome, open `http://<pi>:8000`, then **⋮ → Add to Home screen**. It opens fullscreen like an app.
- To lock it down, use **Fully Kiosk Browser**, which has kiosk mode, keeps the screen on and can start on boot. Alternatively, use Android's built-in **App pinning** (Settings → Security → App pinning).
- Tap the 🔊 button once after loading. Android only allows speech after the first tap.

## How the bed check works

`kidprint/bedcheck.py`, mode `diff` (the default; runs locally, free and fast):

1. Align the live frame to the empty-bed reference with phase correlation. This absorbs small camera wobble or park error.
2. Match brightness inside the bed area, then compare colours in LAB space. This way, a lamp turning on doesn't look like an object.
3. Use a per-pixel threshold of `max(diff_threshold, noise_k × learned noise)`, which ignores PEI texture shimmer.
4. Apply morphological clean-up, then treat any blob bigger than `min_blob_area_frac` of the bed as "not clear".
5. Track frame-to-frame motion separately, so a hand reaching in never counts as "clear".

Modes `llm` and `both` also send the reference and live images to a Claude vision model. Set `ANTHROPIC_API_KEY` and run `pip install anthropic` to use them. In `both` mode, both checks must say "clear". The model is only called when the local check already says clear, so it costs a fraction of a cent per print. This is useful if your lighting is hard to control or if you print clear or bed-coloured filament, which pixel diffs find hard to see.

**Detecting a fallen-off part during a print (optional):** set `monitor.obico_ml_url` to a self-hosted [Obico](https://github.com/TheSpaghettiDetective/obico-server) `ml_api` container. KidPrint sends it a frame every 20 seconds and pauses the print after several "failure" frames in a row. You get a notification, and the tablet shows *Ask a grown-up*. This part is experimental, so check the endpoint against the Obico version you deploy.

**Phone notifications:** set `ntfy_topic` to a long random string and subscribe to that topic in the ntfy app. You'll be notified when a print starts, when it finishes, and when the printer needs a grown-up.

## Try it without the printer

```bash
pip install -r requirements.txt
python tools/make_dev_assets.py                          # fake camera frames + sample library
python -m kidprint.mockprinter --port 8099 --speed 40 &  # fake PrusaLink, prints take ~15 s
KIDPRINT_CONFIG=config.dev.yaml uvicorn kidprint.app:app --port 8000
```
Open `http://localhost:8000/parent` with PIN `1234`. Tap the 4 bed corners, save, and calibrate. Then use `http://localhost:8000`. To simulate the bed, copy a frame over the "live" one:
```bash
cp dev/camera/object.png dev/camera/current.png   # a dino is on the bed
cp dev/camera/empty.png  dev/camera/current.png   # kid took it off
```
Run the tests with `pytest tests`. They cover the library parsing, the bed detector on several scenes and a full print cycle against the mock printer.

## Known gaps and ideas

- **Not yet run against a real MINI.** The API calls follow Prusa's PrusaLink OpenAPI spec and community clients, and the mock printer implements the same subset. Expect a little tuning on real hardware.
- **Starting a print while the printer shows a menu** returns 409 on some firmware versions. KidPrint maps that to *"Ask a grown-up to press the knob"*. If your MINI refuses to start while it's showing "Print finished", that's the reason.
- **Filament** isn't checked, so the print comes out in whatever colour is loaded. A "current colour" setting on the grown-up page that filters the shelf would be a nice addition.
- **Next ideas:** a "make your own name tag" mode (OpenSCAD and the PrusaSlicer CLI on the Pi), photos of finished prints for a kid's gallery, a timelapse at the end of each print, and parent approval from the phone through ntfy actions.

## Layout
```
kidprint/
  app.py          FastAPI routes (kid + parent API, static UI)
  controller.py   state machine + background loop
  prusalink.py    PrusaLink v1 client (digest auth)
  bedcheck.py     empty-bed detector (+ optional vision-model check)
  camera.py       rpicam / opencv / http / folder cameras
  library.py      library scan, bgcode/gcode thumbnail + time parsing, QOI decoding
  monitor.py      optional Obico failure detection
  mockprinter.py  fake PrusaLink for development
web/              tablet UI (index.html, app.js, style.css) + parent.html
tools/            park.gcode, make_dev_assets.py, kidprint.service
hardware/         printable Pi + camera stand (OpenSCAD source and STLs)
tests/
```
