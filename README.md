# Vantage Core

> **New: crowd-navigation spatial audio HUD for the Gemini 335L** (`spatial_hud/`). It is silent by
> default and uses 3D audio plus motors to say where a collision risk is. It never plays more than 2 sounds
> at once. It includes a simulator with 18 test scenarios, a video/audio demo and a benchmark against
> narration and beeps. See [`spatial_hud/README.md`](spatial_hud/README.md).
> Try it: `python -m spatial_hud --simulate`.


`vantage_core.py` is the real-time loop for the Vantage assistive wearable. It runs on a
Raspberry Pi Compute Module 5 (Waveshare carrier) with:

| Part | Interface |
|---|---|
| Raspberry Pi AI Camera (Sony IMX500) | CSI port **CAM0** |
| Benewake TFmini Plus LiDAR | UART, `/dev/serial0`, 115200 baud |
| Shokz bone-conduction headset | Bluetooth (A2DP via PipeWire) |

## What it does

```
 IMX500 (on-sensor MobileNet-SSD) ─┐
                                   ├─► tracker ─► fusion ─► announcer ─► espeak-ng ─► PipeWire ─► Shokz (BT)
 TFmini Plus (bg thread, 100 Hz) ──┘                │
                                                     └─► preview window / browser stream / terminal dashboard
```

1. **Camera:** the IMX500 runs the detector on the sensor itself, so the CPU only reads
   the results (boxes, labels, scores). Detections go through a small IoU tracker. An
   object has to show up in at least 2 frames before the system trusts it, which keeps the
   speech from flickering.
2. **LiDAR:** a background thread reads the 9-byte frames (`0x59 0x59 …`) and checks
   each checksum. If the stream gets out of step it finds the next frame header. It drops
   readings with a weak signal (strength < 100) or a saturated one (65535), then applies a
   median filter. It also estimates closing speed and **time-to-contact**. If the UART
   goes silent, it scans the other serial ports and reconnects.
3. **Fusion:** the TFmini beam (3.6°) is projected into the camera image. This corrects
   for parallax if you set the LiDAR's mounting offset. The detected box that covers the
   beam is the object the distance belongs to.
4. **Speech** (priority queue, cached TTS):
   * **< 50 cm:** a two-tone beep, then **"Person too close, 40 centimeters"**. It
     interrupts anything else that is playing, repeats every 2.5 s while the object stays
     that close, and repeats right away if the object changes.
   * **< 100 cm, or approaching fast:** "Chair ahead, 80 centimeters, approaching fast".
   * Something close that wasn't recognized: "Obstacle too close, 35 centimeters".
   * The LiDAR can't measure (closer than about 10 cm, or a black or glass surface), but
     a box fills the frame: "Person very close".
   * `--describe` mode: "Chair on your left", "Person ahead", …
   * Press `s` to have the whole scene read out.
   * Messages are dropped once they are out of date. Hysteresis stops alerts flapping at
     the thresholds.
5. **Preview** (so you can check what it's doing):
   * Each object gets a colored box with its label and confidence. The target object
     turns red and shows its distance.
   * The LiDAR aim point is drawn as a crosshair.
   * A distance bar on the right edge marks the 50 cm and 100 cm thresholds.
   * A flashing red banner reads `!! PERSON TOO CLOSE, 40 CENTIMETERS (TTC 0.6s)`.
   * The bottom line shows exactly what was just spoken.

   The same picture is available in a browser through `--stream-port`. The terminal
   dashboard shows FPS, LiDAR distance, strength, temperature and speed, the objects
   list, the audio sink and recent events.

## 1. One-time setup on the CM5

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y imx500-all python3-picamera2 python3-opencv python3-serial python3-numpy \
                    espeak-ng pulseaudio-utils bluez
sudo reboot
```

`imx500-all` installs the IMX500 firmware and the models in `/usr/share/imx500-models/`.
Check the camera with:

```bash
rpicam-hello -t 0s --post-process-file /usr/share/rpi-camera-assets/imx500_mobilenet_ssd.json --viewfinder-width 1920 --viewfinder-height 1080 --framerate 30
```

### UART for the TFmini Plus

Wiring: TFmini **TX → GPIO15 (RXD)**, TFmini **RX → GPIO14 (TXD)**, 5 V, and GND.

```bash
sudo raspi-config   # Interface Options → Serial Port → login shell: NO, hardware: YES
echo "dtparam=uart0=on" | sudo tee -a /boot/firmware/config.txt
sudo usermod -aG dialout $USER
sudo reboot
ls -l /dev/serial0    # on Pi 5 / CM5 this should point at ttyAMA0
```

On Pi 5 and CM5 boards, `serial0` can point to the debug UART (`ttyAMA10`) instead. If
nothing arrives on the configured port, the script tries `/dev/ttyAMA0`, `ttyAMA10`,
`ttyS0` and `ttyUSB0` automatically. You can also set the port yourself with
`--serial /dev/ttyAMA0`.

### Bluetooth: pair the Shokz once

Put the headset in pairing mode, then run:

```bash
bluetoothctl
  power on
  scan on            # wait for "Shokz ..." and note its MAC
  pair XX:XX:XX:XX:XX:XX
  trust XX:XX:XX:XX:XX:XX
  connect XX:XX:XX:XX:XX:XX
  quit
pactl list short sinks                 # should list a bluez_output.XX_XX_... sink
espeak-ng "Vantage audio test"         # should come out of the headset
```

The script checks the audio sink every 5 seconds. If the headset is connected but isn't
the default output, the script switches audio to it. Pass `--bt-mac XX:XX:...` and it
will also reconnect the headset when the connection drops.

> **Don't run it with `sudo`.** Bluetooth audio runs in your user's PipeWire session.
> Root can't reach it, and you'll get silence.

## Hardware check (run this first)

```bash
python3 vantage_check.py            # system, camera, LiDAR, Bluetooth audio
python3 vantage_check.py --ai       # also test the camera's object detector (~1 min first time)
python3 vantage_check.py --only lidar --live   # live distance readout, Ctrl+C to stop
```

Each part gets PASS / WARN / FAIL with the most likely fix. The camera test saves
`check_camera.jpg`, so you can see what the camera sees. It works over SSH; no desktop
is needed.

## 2. Run it

```bash
cd ~/Vantage-Training

# Test the whole pipeline without any hardware (works on a laptop too)
python3 vantage_core.py --simulate

# Real hardware, preview window on the desktop / HDMI
python3 vantage_core.py --bt-mac XX:XX:XX:XX:XX:XX

# Headless (SSH): watch the annotated preview from your phone or laptop browser
python3 vantage_core.py --headless --stream-port 8080
#   then open http://<pi-ip>:8080/

# Camera only, fake LiDAR (useful while wiring)
python3 vantage_core.py --simulate-lidar
```

Preview window keys: **q**/ESC quit · **m** mute · **s** speak the scene · **d** toggle
track IDs. Press **Ctrl+C** in the terminal to stop. The script stops speech, closes the
camera, closes the serial port and restores the terminal before it exits.

### Useful options

| Option | Default | Meaning |
|---|---|---|
| `--critical CM` | 50 | "too close" distance |
| `--warning CM` | 100 | "ahead" distance |
| `--threshold P` | 0.55 | detection confidence threshold |
| `--repeat S` | 2.5 | seconds between repeated critical alerts |
| `--describe` | off | also announce new objects and their direction |
| `--lidar-offset-x/-y CM` | 0 | where the LiDAR sits relative to the lens (right/down positive) |
| `--lidar-rate HZ` | – | program the TFmini output rate, e.g. `100` |
| `--rotate-180` | off | camera mounted upside down |
| `--voice / --rate / --volume` | en-us/175/160 | espeak-ng voice settings |
| `--audio-backend` | auto | `paplay`, `pw-play`, `aplay`, `pygame`, or `espeak` |
| `--model PATH` | SSD MobileNetV2 FPN-Lite | any IMX500 object detection `.rpk` |
| `--labels FILE` | COCO-80 | label file for a custom-trained network |
| `--no-audio`, `--headless`, `--no-dashboard`, `--duration S` | | |

`python3 vantage_core.py --help` lists everything. Logs go to `vantage.log`, and every
spoken message is logged as `SAY[...]`.

### Calibrating the LiDAR aim point

Stand about 1.5 m from a wall with a person or chair in front of it. Watch where the
crosshair sits on the preview, compared with where the TFmini actually points. You can
find that spot by moving a hand into the beam until the distance changes. Then set
`--lidar-offset-x` / `--lidar-offset-y` to the physical offset between the TFmini and the
camera lens, in cm.

## 3. Start automatically on boot (optional)

```bash
mkdir -p ~/.config/systemd/user
cp vantage.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now vantage.service
sudo loginctl enable-linger $USER          # start at boot without logging in
journalctl --user -u vantage -f            # follow output
```

This is a *user* service, so it can reach the PipeWire session and the Bluetooth
headset.

## 4. Text reader (`vantage_reader.py`)

Point the camera at text (a book page, a medicine box, a sign, a screen) and the reader
speaks it on the Shokz. It's a separate program from the obstacle detector, so the two
never talk over each other. Only one program can use the camera at a time, so stop
`vantage_core.py` before you start the reader.

### Install (once)

```bash
sudo apt install -y tesseract-ocr tesseract-ocr-eng espeak-ng
```

Keep `vantage_reader.py` and `vantage_core.py` in the same folder. The reader reuses
the Bluetooth and preview helpers from the core.

### Run

```bash
python3 vantage_reader.py                  # automatic: hold text steady and it reads it
python3 vantage_reader.py --manual         # reads only when you press SPACE
python3 vantage_reader.py --headless --stream-port 8080   # over SSH: watch at http://<pi-ip>:8080
python3 vantage_reader.py --self-test      # check recognition quality on this Pi
```

**Keys** work in the preview window, or in the terminal when there's no window:

| Key | Action |
|---|---|
| SPACE / Enter / left click | read now |
| r | repeat |
| p | pause / resume |
| x | stop |
| n / b | next / previous sentence |
| + / - | faster / slower |
| a | auto on/off |
| m | mute |
| q | quit |

### Zoom with a USB mouse

Plug any USB mouse into the CM5. No setup is needed, and it works even when the preview
window isn't the active window.

| Mouse | Action |
|---|---|
| Scroll up / down | Zoom in / out (1× to 3×). The new level is spoken when you stop, e.g. "Zoom 2 times". |
| Left click | Read now |
| Right click | Stop reading, or repeat when nothing is playing |
| Middle click | Back to 1× |

Keyboard equivalents: `i` / `o` zoom, `0` resets.

The zoom crops into the camera's full 12 MP sensor, so up to **2×** you get real extra
detail, not just bigger pixels. The zoom label in the preview is green while it's
lossless and turns orange above 2×. The reader also tells you when to zoom:
- "Text looks small: scroll up to zoom in" appears on screen, and is spoken if a read
  fails because the letters are too small.
- "Text goes past the edge, scroll down to zoom out" is spoken before reading, and words
  cut off by the frame edge are left out rather than read half.

If the mouse isn't found, add yourself to the `input` group:
`sudo usermod -aG input $USER`, then log out and back in. With `--mouse-grab`, the mouse
only controls the reader and doesn't also move the desktop pointer.

The full-sensor mode runs at about 10 fps, which is plenty for reading. `--fast-sensor`
gives 30 fps, but zoom then only enlarges pixels.

### Focus: the AI Camera has no autofocus

If text is blurry while things farther away look sharp, the lens is focused too far away
for reading. The lens has a manual focus ring; the camera came with a small tool for
turning it.

1. Run the reader with the preview open.
2. Hold a page about 30 cm from the camera.
3. Turn the ring slowly until the text looks crisp and the **sharp** meter is green.

Obstacle detection still works fine with the lens set this close. If you ever need sharp
text and sharp distance at the same time, add a Raspberry Pi Camera Module 3 (autofocus)
on the second camera port for reading.

### How it works

1. In auto mode it waits until it sees text and the camera has been still for 0.7 s.
   It then plays a short "click" and captures 5 frames, keeping the sharpest one.
2. It crops to the text area and removes noise in low light. It evens out the lighting,
   so shadows and uneven light disappear, and corrects for white text on a dark sign.
3. It resizes the text so letters are about 30 px tall, the size Tesseract reads best,
   and straightens tilted text. Upside-down or sideways text is turned the right way up
   automatically.
4. It tries page, block and sign layouts and keeps whichever gives the most confident
   result.
5. It drops low-confidence words and junk lines, so texture like bricks or fabric isn't
   read out as nonsense. If the overall confidence is borderline, it starts with "Not
   sure, but it says…".
6. It reads sentence by sentence, so it starts talking quickly and you can skip, go back
   or pause. Lines it has already read aren't repeated. When you move along a page, only
   the new lines are read.
7. If it can't read something, it tells you why. For example: too dark, glare, blurry,
   text too small, or too close (with `--lidar`).

The preview shows:
- the detected text lines, with live **sharp / light / steady** meters;
- after reading, each recognised word boxed and colour-coded by confidence (green means
  sure);
- on the right, the full text with the sentence being spoken highlighted.

### Getting the best results

* Hold text **25–40 cm** from the camera, as flat and straight as you can. The AI
  Camera has no autofocus, so very close text is blurry. Watch the "sharp" meter.
* Good, even light helps more than anything else. Avoid shiny glare on glossy packaging.
* For small print (medicine leaflets), use the full sensor resolution:
  `--size 4056x3040`. It's slower but sees finer detail.
* Other languages: `sudo apt install tesseract-ocr-spa`, then run with
  `--lang eng+spa --voice es`.
* Higher accuracy, but about 2× slower: download Tesseract's "best" model:
  ```bash
  mkdir -p ~/tessdata_best && cd ~/tessdata_best
  wget https://github.com/tesseract-ocr/tessdata_best/raw/main/eng.traineddata
  cp /usr/share/tesseract-ocr/5/tessdata/osd.traineddata .
  python3 ~/Vantage-Training/vantage_reader.py --tessdata ~/tessdata_best
  ```

### When something doesn't read right

Run with `--save-debug debug/`. Every capture then saves the camera frame, the cleaned-up
image Tesseract saw, an annotated result and a text file with each word's confidence.
You can also test any photo directly:

```bash
python3 vantage_reader.py --image photo.jpg --save-debug debug/ --speak
```

## 5. Proximity haptics (`vantage_proximity.py`)

The closer something is to the VL53L3CX time-of-flight sensor, the harder the
vibration motor buzzes. Past `--far` (1200 mm) the motor is off. Between `--far` and
`--near`, it pulses faster and stronger as things get closer, like a parking sensor.
Inside `--near` (150 mm) it buzzes continuously at full strength. If the sensor stops
sending data, the motor stops.

Wiring:

| Part | Pin | Nano header |
|---|---|---|
| ToF VIN/VCC | 3.3 V | pin 1 |
| ToF GND | GND | pin 9 |
| ToF SDA | SDA | pin 3 |
| ToF SCL | SCL | pin 5 |
| Motor VCC | 5 V | pin 4 |
| Motor GND | GND | pin 14 |
| Motor IN | GPIO17 | pin 11 |

Setup (once): turn on I2C, then build the sensor driver.

```bash
sudo raspi-config nonint do_i2c 0
sudo apt install -y build-essential git i2c-tools python3-gpiozero python3-lgpio
git clone https://github.com/ned14/VL53L3CX_rasppi.git ~/VL53L3CX_rasppi
cd ~/VL53L3CX_rasppi
git apply ~/Vantage-Training/tools/vl53l3cx_rasppi_fixes.patch   # CM5 fixes, see below
make clean && make && make example
i2cdetect -y 1        # the sensor shows up as 29
~/VL53L3CX_rasppi/bin/main   # prints D= ...mm lines; Ctrl+C to stop
```

`tools/vl53l3cx_rasppi_fixes.patch` makes three changes to the driver:
- **7-bit I2C addressing.** The original turned on 10-bit addressing, which the CM5's I2C
  hardware actually applies, so every transfer failed.
- **Retries.** Each transfer is retried up to 5 times, so an occasional glitch on long
  jumper wires doesn't break the setup.
- **Errors are reported.** The example program now exits with a message when a step
  fails or no measurement arrives for 2 seconds, instead of hanging silently.
  `vantage_proximity.py` then restarts it.

Run:

```bash
python3 vantage_proximity.py                         # defaults
python3 vantage_proximity.py --near 200 --far 1500   # change the range (mm)
python3 vantage_proximity.py --mode intensity        # strength only, no pulsing
python3 vantage_proximity.py --min-duty 0.45         # if the motor doesn't start at low levels
python3 vantage_proximity.py --simulate              # no hardware needed
```

## 6. Our own trained vision model (`vision/`)

The stock AI Camera model has never seen stairs, manholes, poles or traffic cones. `vision/`
builds a 29-class obstacle dataset (ROD street obstacles + COCO indoor objects), fine-tunes
YOLO11n on it, compares it with the stock model, exports it for the IMX500, and includes
a laptop demo for the expo. See [vision/README.md](vision/README.md).

```bash
pip install ultralytics gradio
python vision/demo_app.py              # expo demo at http://localhost:7860
```

On the Pi, run the trained model inside the normal app:
```bash
python3 vantage_core.py --model vision/models/vantage_rpk/network.rpk \
    --labels vision/models/vantage_imx_model/labels.txt --bbox-normalization --bbox-order xy
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `LiDAR no serial port` / `silent port` | Check that TX/RX are crossed, `dtparam=uart0=on` is set, the serial console is disabled, and you're in the `dialout` group. |
| LiDAR `weak signal` | The target is black, glass or more than 12 m away. Vision fallback still works for large objects. |
| No sound | Run `pactl get-default-sink`; it should name a `bluez_output…` sink. Run without sudo. Run `espeak-ng test`. |
| The first word gets clipped | That's the Bluetooth sink waking up. The beep starts with 150 ms of silence to cover it. Using `--no-beep` makes clipping more likely. |
| Very slow first start | The network firmware uploads to the IMX500 on the first run, which takes about a minute. |
| `No desktop display found` | Expected over SSH. Use `--stream-port 8080`. |
| Reader: `Could not open camera` | `vantage_core.py` (or another camera program) is still running. Stop it first. |
| Reader: reads only part of the text | Hold it steadier and closer, add light, or try `--size 4056x3040`. Use `--save-debug` to see what the camera captured. |
| Reader: "Tesseract is not installed" | `sudo apt install tesseract-ocr tesseract-ocr-eng` |
