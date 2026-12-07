# XY-LPWM Serial Controller

A Python/PySide6 app for controlling the XY-LPWM PWM signal generator over TTL
UART. It supports frequency and duty settings, continuous or timed output,
linear and stepped duty ramps, and active-low inversion.

## Requirements and launch

- Python 3.10 or later
- PySide6
- USB-to-TTL serial adapter and `pyserial`

```powershell
python -m pip install -r requirements.txt
python app.py
```

The app defaults to 9600 baud, 8 data bits, no parity, one stop bit (8N1), and
CRLF line endings. Select the serial port and connect.

## XY-LPWM commands and response handling

The default command templates match the supplied XY-LPWM reference:

- Frequency: `F{frequency_hz}` (e.g. `F101`, `F1.05`, `F10.5`, `F1.0.5`)
- Duty: `D{duty_percent:03.0f}` (e.g. `D025`, `D100`)
- Read settings: `read`
- Accepted command response: `DOWN`; rejected command response: `FALL`

The frequency entry is in hertz. The app formats it in the module's range-based
notation: whole Hz below 1 kHz, 10-Hz steps from 1–10 kHz, 100-Hz steps from
10–100 kHz, and 1-kHz steps from 100–150 kHz. Values outside those increments
or the 1–150,000 Hz range are rejected before sending. Duty cycle is sent as an
integer percentage, including leading zeroes.

**Start** configures frequency and duty; the supplied command reference has no
separate output-enable command. **Stop** therefore sets the output to steady
low: 0% device duty for active-high, or 100% device duty for active-low. A timed
run or ramp sends this safe duty when it completes. Optional custom Start/Stop
templates are available if your device variant defines dedicated commands.
The app checks `DOWN`/`FALL` responses by default. **Read settings** displays
the module's reply (for example `F5.00 D060`).

## Operation

- **Continuous** runs until **Stop output** is pressed.
- **Run for** stops after the chosen duration.
- **Ramp duty cycle** runs for the duration and ramps from the starting to end
  duty. Set the ramp's **Start duty (%)**, **End duty (%)**, duration, and
  (for stepped mode) **Number of steps** independently. For example, start at
  20%, end at 80%, set 180 seconds and 12 steps to increase by 5% every 15
  seconds.
- **Linear** changes duty by 1% increments across the ramp duration.
- **Stepped** divides the duration into the requested equally timed steps. For
  example, 100 seconds and 10 steps changes duty every 10 seconds.
- **Invert output** maps requested duty `d` to device duty `100 - d`.

The module output is a low-current signal (approximately 5–30 mA per the
provided reference). Do not drive motors, heaters, LED strips, solenoids, or
other high-current loads directly. Use an appropriately rated driver. Connect
TTL UART only with compatible voltage levels; do not connect RS-232 directly.

Settings are saved in `~/.dollatek_pwm_controller.json` using **Save settings**.
The UI follows the operating system's light or dark display mode and updates
when the system preference changes.

## Tests

```powershell
python -m unittest discover -s tests -v
```
