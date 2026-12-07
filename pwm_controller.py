"""Serial transport and timed PWM output control."""

from __future__ import annotations

from dataclasses import dataclass
from string import Formatter
import math
import threading
import time
from typing import Callable, Iterator, Optional


@dataclass(frozen=True)
class SerialProtocol:
    set_frequency: str
    set_duty: str
    start: str = ""
    stop: str = ""
    line_ending: str = r"\r\n"
    read_settings: str = "read"
    acknowledgements: bool = False

    def validate(self) -> None:
        missing = [
            name
            for name in ("set_frequency", "set_duty")
            if not getattr(self, name).strip()
        ]
        if missing:
            raise ValueError("Configure the frequency and duty command templates.")
        if not self._has_placeholder(self.set_frequency, "frequency_hz"):
            raise ValueError("The frequency command must contain {frequency_hz}.")
        if not self._has_placeholder(self.set_duty, "duty_percent"):
            raise ValueError("The duty command must contain {duty_percent}.")
        if self.line_ending not in (r"\r", r"\n", r"\r\n"):
            raise ValueError(r"Line ending must be \r, \n, or \r\n.")

    @staticmethod
    def _has_placeholder(template: str, name: str) -> bool:
        try:
            return any(field == name for _, field, _, _ in Formatter().parse(template))
        except ValueError as exc:
            raise ValueError(f"Invalid command template: {exc}") from exc

    def render(self, template: str, **values: object) -> bytes:
        rendered = template.format(**values)
        ending = self.line_ending.encode("utf-8").decode("unicode_escape")
        return (rendered + ending).encode("utf-8")


@dataclass(frozen=True)
class RampPoint:
    elapsed_seconds: float
    duty_percent: int


def format_xyl_pwm_frequency(frequency_hz: float) -> str:
    """Encode an XY-LPWM frequency in the module's range-dependent notation."""
    frequency_hz = float(frequency_hz)
    if not math.isfinite(frequency_hz) or not 1 <= frequency_hz <= 150_000:
        raise ValueError("XY-LPWM frequency must be between 1 and 150000 Hz.")
    if frequency_hz < 1_000:
        if not frequency_hz.is_integer():
            raise ValueError("Frequencies below 1 kHz must use whole-Hz steps.")
        return str(int(frequency_hz))
    if frequency_hz < 10_000:
        if frequency_hz % 10:
            raise ValueError("Frequencies from 1 to 10 kHz use 10-Hz steps.")
        return f"{frequency_hz / 1000:.2f}"
    if frequency_hz < 100_000:
        if frequency_hz % 100:
            raise ValueError("Frequencies from 10 to 100 kHz use 100-Hz steps.")
        return f"{frequency_hz / 1000:.1f}"
    if frequency_hz % 1_000:
        raise ValueError("Frequencies from 100 to 150 kHz use 1-kHz steps.")
    khz = int(frequency_hz // 1_000)
    return f"{khz // 100}.{(khz // 10) % 10}.{khz % 10}"


def build_ramp(
    start_percent: int,
    end_percent: int,
    duration_seconds: float,
    mode: str,
    steps: int = 10,
) -> Iterator[RampPoint]:
    """Yield duty updates at 1% resolution for linear or stepped ramps."""
    if not 0 <= start_percent <= 100 or not 0 <= end_percent <= 100:
        raise ValueError("Duty cycle must be between 0 and 100%.")
    if duration_seconds <= 0:
        raise ValueError("Ramp duration must be greater than zero.")
    if mode == "linear":
        count = abs(end_percent - start_percent)
        if count == 0:
            return
    elif mode == "stepped":
        if steps < 1:
            raise ValueError("Ramp steps must be at least one.")
        count = steps
    else:
        raise ValueError("Ramp mode must be 'linear' or 'stepped'.")

    previous = start_percent
    for index in range(1, count + 1):
        duty = round(start_percent + (end_percent - start_percent) * index / count)
        if duty == previous and index != count:
            continue
        yield RampPoint(duration_seconds * index / count, duty)
        previous = duty


class SerialPwmController:
    """Thread-safe serial writes and background output/ramp scheduling."""

    def __init__(
        self,
        on_status: Callable[[str], None],
        serial_factory: Optional[Callable[..., object]] = None,
    ) -> None:
        self._on_status = on_status
        self._serial_factory = serial_factory
        self._serial = None
        self._write_lock = threading.Lock()
        self._cancel = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._running = False
        self._active_protocol: Optional[SerialProtocol] = None
        self._active_low = False

    @property
    def connected(self) -> bool:
        return self._serial is not None

    @property
    def running(self) -> bool:
        return self._running

    def connect(self, port: str, baud_rate: int) -> None:
        if self.connected:
            self.disconnect()
        if self._serial_factory is None:
            try:
                import serial
            except ImportError as exc:
                raise RuntimeError(
                    "pyserial is required. Install it with: python -m pip install -r requirements.txt"
                ) from exc
            factory = serial.Serial
        else:
            factory = self._serial_factory
        self._serial = factory(port=port, baudrate=baud_rate, timeout=1)

    def disconnect(self) -> None:
        if self._running:
            self.stop(self._active_protocol)
        connection, self._serial = self._serial, None
        if connection is not None:
            connection.close()

    def _write(
        self,
        payload: bytes,
        abort_if_cancelled: bool = False,
        expect_ack: bool = False,
    ) -> bool:
        with self._write_lock:
            if abort_if_cancelled and self._cancel.is_set():
                return False
            if self._serial is None:
                raise RuntimeError("Not connected to a serial port.")
            self._serial.write(payload)
            self._serial.flush()
            if expect_ack:
                response = self._serial.readline().decode("ascii", errors="replace").strip()
                if response == "FALL":
                    raise RuntimeError("The XY-LPWM rejected the command (FALL).")
                if response != "DOWN":
                    raise RuntimeError(
                        f"Expected XY-LPWM acknowledgement DOWN, received {response or 'no response'}."
                    )
            return True

    def _send_duty(
        self,
        protocol: SerialProtocol,
        duty_percent: int,
        active_low: bool,
        abort_if_cancelled: bool = False,
    ) -> bool:
        device_duty = 100 - duty_percent if active_low else duty_percent
        return self._write(
            protocol.render(protocol.set_duty, duty_percent=device_duty),
            abort_if_cancelled=abort_if_cancelled,
            expect_ack=protocol.acknowledgements,
        )

    def _stop_device_output(
        self, protocol: SerialProtocol, active_low: bool
    ) -> None:
        if protocol.stop.strip():
            self._write(
                protocol.render(protocol.stop),
                expect_ack=protocol.acknowledgements,
            )
        else:
            self._send_duty(protocol, 0, active_low)

    def start(
        self,
        protocol: SerialProtocol,
        frequency_hz: float,
        start_duty: int,
        active_low: bool,
        duration_seconds: Optional[float] = None,
        ramp_end_duty: Optional[int] = None,
        ramp_mode: str = "linear",
        ramp_steps: int = 10,
    ) -> None:
        protocol.validate()
        frequency_command = format_xyl_pwm_frequency(frequency_hz)
        if not 0 <= start_duty <= 100:
            raise ValueError("Duty cycle must be between 0 and 100%.")
        if duration_seconds is not None and duration_seconds <= 0:
            raise ValueError("Run duration must be greater than zero.")
        if ramp_end_duty is not None:
            if duration_seconds is None:
                raise ValueError("A ramp requires a finite run duration.")
            # Validate the ramp before sending any device commands.
            tuple(
                build_ramp(
                    start_duty, ramp_end_duty, duration_seconds, ramp_mode, ramp_steps
                )
            )
        if self._serial is None:
            raise RuntimeError("Connect to a serial port before starting output.")
        if self._running:
            raise RuntimeError("Output is already running.")

        self._cancel.clear()
        self._active_protocol = protocol
        self._active_low = active_low
        try:
            self._write(
                protocol.render(
                    protocol.set_frequency, frequency_hz=frequency_command
                ),
                expect_ack=protocol.acknowledgements,
            )
            self._send_duty(protocol, start_duty, active_low)
            if protocol.start.strip():
                self._write(
                    protocol.render(protocol.start),
                    expect_ack=protocol.acknowledgements,
                )
        except Exception as exc:
            try:
                self._stop_device_output(protocol, active_low)
            except Exception as stop_exc:
                raise RuntimeError(
                    f"Could not configure/start PWM ({exc}); the stop command also failed ({stop_exc})."
                ) from exc
            raise RuntimeError(
                f"Could not configure/start PWM ({exc}); a stop command was sent."
            ) from exc
        self._running = True
        self._on_status("Output running.")
        self._worker = threading.Thread(
            target=self._run_schedule,
            args=(
                protocol,
                duration_seconds,
                start_duty,
                ramp_end_duty,
                ramp_mode,
                ramp_steps,
                active_low,
            ),
            daemon=True,
        )
        self._worker.start()

    def _run_schedule(
        self,
        protocol: SerialProtocol,
        duration_seconds: Optional[float],
        start_duty: int,
        ramp_end_duty: Optional[int],
        ramp_mode: str,
        ramp_steps: int,
        active_low: bool,
    ) -> None:
        try:
            if ramp_end_duty is not None and duration_seconds is not None:
                started_at = time.monotonic()
                for point in build_ramp(
                    start_duty,
                    ramp_end_duty,
                    duration_seconds,
                    ramp_mode,
                    ramp_steps,
                ):
                    remaining = started_at + point.elapsed_seconds - time.monotonic()
                    if remaining > 0 and self._cancel.wait(remaining):
                        return
                    if self._cancel.is_set():
                        return
                    if not self._send_duty(
                        protocol, point.duty_percent, active_low, abort_if_cancelled=True
                    ):
                        return
                    self._on_status(f"Ramp: {point.duty_percent}%")
            elif duration_seconds is not None and self._cancel.wait(duration_seconds):
                return
            elif duration_seconds is None:
                self._cancel.wait()
                return

            if not self._cancel.is_set():
                self._stop_device_output(protocol, active_low)
                self._on_status("Output stopped.")
        except Exception as exc:
            self._on_status(f"Serial/output error: {exc}")
            try:
                self._stop_device_output(protocol, active_low)
            except Exception as stop_exc:
                self._on_status(f"Could not stop output: {stop_exc}")
        finally:
            self._running = False

    def read_settings(self, protocol: SerialProtocol) -> str:
        protocol.validate()
        with self._write_lock:
            if self._serial is None:
                raise RuntimeError("Not connected to a serial port.")
            self._serial.write(protocol.render(protocol.read_settings))
            self._serial.flush()
            response = self._serial.readline().decode("ascii", errors="replace").strip()
        if not response:
            raise RuntimeError("No settings response received from the XY-LPWM.")
        if response == "FALL":
            raise RuntimeError("The XY-LPWM rejected the read command (FALL).")
        return response

    def stop(
        self,
        protocol: Optional[SerialProtocol] = None,
        active_low: Optional[bool] = None,
    ) -> None:
        self._cancel.set()
        protocol = protocol or self._active_protocol
        if active_low is None:
            active_low = self._active_low
        if self._serial is not None and protocol is not None:
            self._stop_device_output(protocol, active_low)
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2)
        self._running = False
        self._on_status("Output stopped.")
