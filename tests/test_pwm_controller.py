import time
import unittest

from pwm_controller import (
    SerialProtocol,
    SerialPwmController,
    build_ramp,
    format_xyl_pwm_frequency,
)


class FakeSerial:
    def __init__(self, **_kwargs):
        self.writes = []
        self.closed = False
        self.responses = []

    def write(self, payload):
        self.writes.append(payload)

    def flush(self):
        pass

    def readline(self):
        return self.responses.pop(0) if self.responses else b""

    def close(self):
        self.closed = True


PROTOCOL = SerialProtocol(
    set_frequency="F{frequency_hz}",
    set_duty="D{duty_percent}",
)


class RampTests(unittest.TestCase):
    def test_formats_frequency_using_xy_lpwm_ranges(self):
        self.assertEqual(format_xyl_pwm_frequency(101), "101")
        self.assertEqual(format_xyl_pwm_frequency(1050), "1.05")
        self.assertEqual(format_xyl_pwm_frequency(10500), "10.5")
        self.assertEqual(format_xyl_pwm_frequency(105000), "1.0.5")

    def test_rejects_frequency_outside_range_or_resolution(self):
        for frequency in (0, 150001, 1001, 10050, 100500):
            with self.subTest(frequency=frequency), self.assertRaises(ValueError):
                format_xyl_pwm_frequency(frequency)

    def test_linear_ramp_changes_in_one_percent_steps(self):
        points = list(build_ramp(0, 3, 9, "linear"))
        self.assertEqual(
            [(point.elapsed_seconds, point.duty_percent) for point in points],
            [(3.0, 1), (6.0, 2), (9.0, 3)],
        )

    def test_stepped_ramp_divides_duration_evenly(self):
        points = list(build_ramp(0, 100, 100, "stepped", steps=10))
        self.assertEqual(points[0].elapsed_seconds, 10.0)
        self.assertEqual(points[0].duty_percent, 10)
        self.assertEqual(points[-1].elapsed_seconds, 100.0)
        self.assertEqual(points[-1].duty_percent, 100)

    def test_example_ramp_from_20_to_80_over_180_seconds_in_12_steps(self):
        points = list(build_ramp(20, 80, 180, "stepped", steps=12))
        self.assertEqual(len(points), 12)
        self.assertEqual(points[0].elapsed_seconds, 15.0)
        self.assertEqual(points[0].duty_percent, 25)
        self.assertEqual(points[-1].elapsed_seconds, 180.0)
        self.assertEqual(points[-1].duty_percent, 80)

    def test_rejects_invalid_ramp(self):
        with self.assertRaises(ValueError):
            list(build_ramp(0, 100, 10, "stepped", steps=0))

    def test_rejects_invalid_line_ending(self):
        protocol = SerialProtocol(
            "F{frequency_hz}", "D{duty_percent}", "START", "STOP", "\\x00"
        )
        with self.assertRaises(ValueError):
            protocol.validate()


class SerialControllerTests(unittest.TestCase):
    def setUp(self):
        self.serial = FakeSerial()
        self.statuses = []
        self.controller = SerialPwmController(
            self.statuses.append, serial_factory=lambda **kwargs: self.serial
        )
        self.controller.connect("COM1", 9600)

    def tearDown(self):
        if self.controller.connected:
            self.controller.disconnect()

    def test_active_low_inverts_duty_before_sending(self):
        self.controller.start(
            PROTOCOL, 1000, 100, active_low=True, duration_seconds=0.02
        )
        self._wait_until_stopped()
        self.assertEqual(
            self.serial.writes[:2],
            [b"F1.00\r\n", b"D0\r\n"],
        )
        self.assertEqual(self.serial.writes[-1], b"D100\r\n")

    def test_linear_ramp_applies_inverted_duty_and_stops(self):
        self.controller.start(
            PROTOCOL,
            1000,
            0,
            active_low=True,
            duration_seconds=0.03,
            ramp_end_duty=2,
            ramp_mode="linear",
        )
        self._wait_until_stopped()
        self.assertIn(b"D99\r\n", self.serial.writes)
        self.assertIn(b"D98\r\n", self.serial.writes)
        self.assertEqual(self.serial.writes[-1], b"D100\r\n")

    def test_continuous_output_stops_on_request(self):
        self.controller.start(PROTOCOL, 1000, 50, active_low=False)
        self.assertTrue(self.controller.running)
        self.controller.stop()
        self._wait_until_stopped()
        self.assertEqual(self.serial.writes[-1], b"D0\r\n")

    def test_xy_lpwm_acknowledgement_is_checked(self):
        protocol = SerialProtocol(
            "F{frequency_hz}",
            "D{duty_percent:03.0f}",
            acknowledgements=True,
        )
        self.serial.responses.extend([b"DOWN\r\n", b"FALL\r\n"])
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            self.controller.start(protocol, 1000, 50, active_low=False)
        self.assertEqual(self.serial.writes[-1], b"D000\r\n")

    def test_reads_device_settings(self):
        self.serial.responses.append(b"F5.00 D060\r\n")
        response = self.controller.read_settings(PROTOCOL)
        self.assertEqual(response, "F5.00 D060")
        self.assertEqual(self.serial.writes[-1], b"read\r\n")

    def _wait_until_stopped(self):
        deadline = time.monotonic() + 1
        while self.controller.running and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertFalse(self.controller.running)


if __name__ == "__main__":
    unittest.main()
