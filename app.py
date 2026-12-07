"""Tkinter desktop UI for the serial PWM controller."""

from __future__ import annotations

import json
import queue
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from pwm_controller import SerialProtocol, SerialPwmController


CONFIG_PATH = Path.home() / ".dollatek_pwm_controller.json"


class PwmApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("PWM Serial Controller")
        self.minsize(570, 650)
        self._messages: queue.Queue[str] = queue.Queue()
        self.controller = SerialPwmController(self._messages.put)
        self._variables: dict[str, tk.Variable] = {}
        self._build_ui()
        self._load_config()
        self._refresh_ports()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(100, self._drain_messages)

    def _var(self, name: str, value: Any) -> tk.Variable:
        variable = tk.StringVar(value=str(value))
        self._variables[name] = variable
        return variable

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)
        connection = ttk.LabelFrame(outer, text="Serial connection", padding=8)
        connection.pack(fill="x")
        self.port = ttk.Combobox(connection, width=17)
        self.port.grid(row=0, column=0, padx=(0, 6), sticky="ew")
        ttk.Button(connection, text="Refresh", command=self._refresh_ports).grid(
            row=0, column=1, padx=4
        )
        self.baud = ttk.Combobox(connection, width=10, state="readonly", values=("9600",))
        self.baud.set("9600")
        self.baud.grid(row=0, column=2, padx=4)
        self.connect_button = ttk.Button(
            connection, text="Connect", command=self._connect
        )
        self.connect_button.grid(row=0, column=3, padx=(4, 0))
        connection.columnconfigure(0, weight=1)

        output = ttk.LabelFrame(outer, text="Output", padding=8)
        output.pack(fill="x", pady=(10, 0))
        self._number_field(output, "Frequency (Hz)", "frequency_hz", "1000", 0)
        self.output_duty = self._number_field(
            output, "Duty cycle (%) (without ramp)", "duty_percent", "50", 1
        )
        self._variables["active_low"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            output,
            text="Invert output (active-low device)",
            variable=self._variables["active_low"],
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(3, 0))

        timing = ttk.LabelFrame(outer, text="Run time and ramp", padding=8)
        timing.pack(fill="x", pady=(10, 0))
        self._variables["run_mode"] = tk.StringVar(value="continuous")
        self.continuous_radio = ttk.Radiobutton(
            timing,
            text="Continuous",
            variable=self._variables["run_mode"],
            value="continuous",
            command=self._sync_timing_controls,
        )
        self.continuous_radio.grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(
            timing,
            text="Run for",
            variable=self._variables["run_mode"],
            value="timed",
            command=self._sync_timing_controls,
        ).grid(row=0, column=1, sticky="w")
        self.duration = self._number_field(timing, "Duration (seconds)", "duration", "10", 1)

        self._variables["ramp_enabled"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            timing,
            text="Ramp duty cycle",
            variable=self._variables["ramp_enabled"],
            command=self._sync_timing_controls,
        ).grid(row=2, column=0, sticky="w", pady=(7, 0))
        self._number_field(timing, "Start duty (%)", "ramp_start", "50", 3)
        self._number_field(timing, "End duty (%)", "ramp_end", "100", 4)
        ttk.Label(timing, text="Ramp mode").grid(row=5, column=0, sticky="w", pady=3)
        self.ramp_mode = ttk.Combobox(
            timing, state="readonly", values=("Linear", "Stepped"), width=12
        )
        self.ramp_mode.set("Linear")
        self.ramp_mode.grid(row=5, column=1, sticky="w", pady=3)
        self._number_field(timing, "Number of steps", "ramp_steps", "10", 6)
        ttk.Label(
            timing,
            text="Duty-cycle values use 1% resolution. Stepped changes are evenly timed.",
            wraplength=500,
        ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(4, 0))
        timing.columnconfigure(1, weight=1)

        commands = ttk.LabelFrame(
            outer, text="Device serial command templates", padding=8
        )
        commands.pack(fill="x", pady=(10, 0))
        ttk.Label(
            commands,
            text="XY-LPWM command templates are prefilled; edit only for a documented variant.",
            wraplength=520,
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self._number_field(
            commands,
            "Set frequency (include {frequency_hz})",
            "command_frequency",
            "F{frequency_hz}",
            1,
        )
        self._number_field(
            commands,
            "Set duty (include {duty_percent})",
            "command_duty",
            "D{duty_percent:03.0f}",
            2,
        )
        self._number_field(commands, "Start (optional)", "command_start", "", 3)
        self._number_field(commands, "Stop (optional)", "command_stop", "", 4)
        self._number_field(commands, r"Line ending (\r, \n, \r\n)", "line_ending", r"\r\n", 5)
        self._variables["acknowledgements"] = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            commands,
            text="Check XY-LPWM DOWN/FALL responses",
            variable=self._variables["acknowledgements"],
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(12, 0))
        self.start_button = ttk.Button(
            actions, text="Start output", command=self._start_output
        )
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            actions, text="Stop output", command=self._stop_output, state="disabled"
        )
        self.stop_button.pack(side="left", padx=8)
        self.read_button = ttk.Button(
            actions, text="Read settings", command=self._read_settings
        )
        self.read_button.pack(side="left")
        ttk.Button(actions, text="Save settings", command=self._save_config).pack(
            side="right"
        )

        self.status = tk.StringVar(value="Not connected.")
        ttk.Label(outer, textvariable=self.status, relief="sunken", anchor="w").pack(
            fill="x", pady=(10, 0)
        )
        self._sync_timing_controls()

    def _number_field(
        self,
        parent: ttk.Frame,
        label: str,
        name: str,
        default: str,
        row: int,
    ) -> ttk.Entry:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3)
        variable = self._var(name, default)
        entry = ttk.Entry(parent, textvariable=variable)
        entry.grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=3)
        parent.columnconfigure(1, weight=1)
        return entry

    def _sync_timing_controls(self) -> None:
        timed = self._variables["run_mode"].get() == "timed"
        ramp = bool(self._variables["ramp_enabled"].get())
        if ramp and not timed:
            self._variables["run_mode"].set("timed")
        self.continuous_radio.configure(state="disabled" if ramp else "normal")
        self.duration.configure(state="normal" if timed or ramp else "disabled")
        self.output_duty.configure(state="disabled" if ramp else "normal")

    def _refresh_ports(self) -> None:
        try:
            from serial.tools import list_ports

            ports = [port.device for port in list_ports.comports()]
        except ImportError:
            ports = []
        current = self.port.get()
        self.port["values"] = ports
        if current:
            self.port.set(current)
        elif ports:
            self.port.set(ports[0])

    def _connect(self) -> None:
        if self.controller.connected:
            try:
                self.controller.disconnect()
                self.connect_button.configure(text="Connect")
                self.status.set("Disconnected.")
            except Exception as exc:
                messagebox.showerror("Disconnect failed", str(exc))
            return
        try:
            port = self.port.get().strip()
            if not port:
                raise ValueError("Select or enter a serial port.")
            baud_rate = int(self.baud.get())
            self.controller.connect(port, baud_rate)
            self.connect_button.configure(text="Disconnect")
            self.status.set(f"Connected to {port} at {baud_rate} baud.")
        except Exception as exc:
            messagebox.showerror("Connection failed", str(exc))

    def _get_protocol(self) -> SerialProtocol:
        protocol = SerialProtocol(
            set_frequency=self._variables["command_frequency"].get(),
            set_duty=self._variables["command_duty"].get(),
            start=self._variables["command_start"].get(),
            stop=self._variables["command_stop"].get(),
            line_ending=self._variables["line_ending"].get(),
            acknowledgements=bool(self._variables["acknowledgements"].get()),
        )
        protocol.validate()
        return protocol

    def _read_settings(self) -> None:
        try:
            response = self.controller.read_settings(self._get_protocol())
            self.status.set(f"Device settings: {response}")
        except Exception as exc:
            messagebox.showerror("Could not read settings", str(exc))

    def _start_output(self) -> None:
        try:
            protocol = self._get_protocol()
            ramp_enabled = bool(self._variables["ramp_enabled"].get())
            duty = self._integer_value(
                "ramp_start" if ramp_enabled else "duty_percent",
                "Ramp start duty" if ramp_enabled else "Duty cycle",
                0,
                100,
            )
            timed = self._variables["run_mode"].get() == "timed" or ramp_enabled
            duration = float(self._variables["duration"].get()) if timed else None
            if duration is not None and duration <= 0:
                raise ValueError("Duration must be greater than zero.")
            ramp_end = (
                self._integer_value("ramp_end", "Ramp end duty", 0, 100)
                if ramp_enabled
                else None
            )
            steps = self._integer_value("ramp_steps", "Ramp steps", 1, 100000)
            self.controller.start(
                protocol=protocol,
                frequency_hz=float(self._variables["frequency_hz"].get()),
                start_duty=duty,
                active_low=bool(self._variables["active_low"].get()),
                duration_seconds=duration,
                ramp_end_duty=ramp_end,
                ramp_mode=self.ramp_mode.get().lower(),
                ramp_steps=steps,
            )
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="normal")
            self.read_button.configure(state="disabled")
        except Exception as exc:
            messagebox.showerror("Cannot start output", str(exc))

    def _integer_value(self, key: str, label: str, minimum: int, maximum: int) -> int:
        value = float(self._variables[key].get())
        if not value.is_integer() or not minimum <= value <= maximum:
            raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}.")
        return int(value)

    def _stop_output(self) -> None:
        try:
            self.controller.stop()
        except Exception as exc:
            messagebox.showerror("Stop failed", str(exc))
        finally:
            self.start_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            self.read_button.configure(state="normal")

    def _drain_messages(self) -> None:
        try:
            while True:
                self.status.set(self._messages.get_nowait())
                if not self.controller.running:
                    self.start_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    self.read_button.configure(state="normal")
        except queue.Empty:
            pass
        self.after(100, self._drain_messages)

    def _save_config(self) -> None:
        values = {name: variable.get() for name, variable in self._variables.items()}
        values["ramp_mode"] = self.ramp_mode.get()
        values["baud"] = self.baud.get()
        values["port"] = self.port.get()
        try:
            CONFIG_PATH.write_text(json.dumps(values, indent=2), encoding="utf-8")
            self.status.set(f"Settings saved to {CONFIG_PATH}")
        except OSError as exc:
            messagebox.showerror("Could not save settings", str(exc))

    def _load_config(self) -> None:
        try:
            values = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as exc:
            messagebox.showerror("Could not load settings", str(exc))
            return
        for name, variable in self._variables.items():
            if name in values:
                variable.set(values[name])
        self.ramp_mode.set(values.get("ramp_mode", "Linear"))
        self.baud.set("9600")
        self.port.set(values.get("port", ""))
        self._sync_timing_controls()

    def _close(self) -> None:
        try:
            if self.controller.connected:
                self.controller.disconnect()
        except Exception as exc:
            messagebox.showerror("Disconnect failed", str(exc))
        self.destroy()


if __name__ == "__main__":
    PwmApp().mainloop()
