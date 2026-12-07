"""PySide6 desktop UI for the serial PWM controller."""

from __future__ import annotations

import json
import queue
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pwm_controller import SerialProtocol, SerialPwmController


CONFIG_PATH = Path.home() / ".dollatek_pwm_controller.json"


class PwmApp(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PWM Serial Controller")
        self.setMinimumSize(620, 680)
        self.resize(760, 860)
        self._messages: queue.Queue[str] = queue.Queue()
        self.controller = SerialPwmController(self._messages.put)
        self._text_fields: dict[str, QLineEdit] = {}
        self._checks: dict[str, QCheckBox] = {}
        self._build_ui()
        style_hints = QApplication.styleHints()
        style_hints.colorSchemeChanged.connect(self._apply_theme)
        self._apply_theme(style_hints.colorScheme())
        self._load_config()
        self._refresh_ports()
        self._sync_timing_controls()
        self._message_timer = QTimer(self)
        self._message_timer.timeout.connect(self._drain_messages)
        self._message_timer.start(100)

    def _build_ui(self) -> None:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(14)

        heading = QLabel("PWM Serial Controller")
        heading.setObjectName("pageTitle")
        subtitle = QLabel("Configure and control your XY-LPWM signal generator.")
        subtitle.setObjectName("subtitle")
        layout.addWidget(heading)
        layout.addWidget(subtitle)

        connection = QGroupBox("Serial connection")
        connection_layout = QHBoxLayout(connection)
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.port.setMinimumWidth(140)
        self.port.setPlaceholderText("Select or enter a port")
        connection_layout.addWidget(self.port, 1)
        refresh_button = self._button("Refresh", self._refresh_ports)
        connection_layout.addWidget(refresh_button)
        self.baud = QComboBox()
        self.baud.addItem("9600")
        self.baud.setCurrentText("9600")
        self.baud.setMinimumWidth(92)
        connection_layout.addWidget(self.baud)
        self.connect_button = self._button("Connect", self._connect, "primary")
        connection_layout.addWidget(self.connect_button)
        layout.addWidget(connection)

        output = QGroupBox("Output")
        output_form = QFormLayout(output)
        output_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._add_field(output_form, "Frequency (Hz)", "frequency_hz", "1000")
        self.output_duty = self._add_field(
            output_form, "Duty cycle (%) (without ramp)", "duty_percent", "50"
        )
        self._add_check(
            output_form, "Invert output (active-low device)", "active_low"
        )
        layout.addWidget(output)

        timing = QGroupBox("Run time and ramp")
        timing_layout = QVBoxLayout(timing)
        mode_row = QHBoxLayout()
        self.continuous_radio = QRadioButton("Continuous")
        self.timed_radio = QRadioButton("Run for")
        self.continuous_radio.setChecked(True)
        self.continuous_radio.toggled.connect(self._sync_timing_controls)
        self.timed_radio.toggled.connect(self._sync_timing_controls)
        mode_row.addWidget(self.continuous_radio)
        mode_row.addWidget(self.timed_radio)
        mode_row.addStretch(1)
        timing_layout.addLayout(mode_row)

        timing_form = QFormLayout()
        timing_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.duration = self._add_field(
            timing_form, "Duration (seconds)", "duration", "10"
        )
        timing_layout.addLayout(timing_form)
        self._add_check(timing_layout, "Ramp duty cycle", "ramp_enabled")

        ramp_form = QFormLayout()
        ramp_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._add_field(ramp_form, "Start duty (%)", "ramp_start", "50")
        self._add_field(ramp_form, "End duty (%)", "ramp_end", "100")
        self.ramp_mode = QComboBox()
        self.ramp_mode.addItems(("Linear", "Stepped"))
        ramp_form.addRow("Ramp mode", self.ramp_mode)
        self._add_field(ramp_form, "Number of steps", "ramp_steps", "10")
        timing_layout.addLayout(ramp_form)
        help_text = QLabel(
            "Duty-cycle values use 1% resolution. Stepped changes are evenly timed."
        )
        help_text.setObjectName("helpText")
        help_text.setWordWrap(True)
        timing_layout.addWidget(help_text)
        layout.addWidget(timing)

        commands = QGroupBox("Device serial command templates")
        commands_layout = QVBoxLayout(commands)
        command_help = QLabel(
            "XY-LPWM command templates are prefilled; edit only for a documented variant."
        )
        command_help.setObjectName("helpText")
        command_help.setWordWrap(True)
        commands_layout.addWidget(command_help)
        command_form = QFormLayout()
        command_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._add_field(
            command_form,
            "Set frequency (include {frequency_hz})",
            "command_frequency",
            "F{frequency_hz}",
        )
        self._add_field(
            command_form,
            "Set duty (include {duty_percent})",
            "command_duty",
            "D{duty_percent:03.0f}",
        )
        self._add_field(command_form, "Start (optional)", "command_start", "")
        self._add_field(command_form, "Stop (optional)", "command_stop", "")
        self._add_field(
            command_form, r"Line ending (\r, \n, \r\n)", "line_ending", r"\r\n"
        )
        commands_layout.addLayout(command_form)
        self._add_check(
            commands_layout, "Check XY-LPWM DOWN/FALL responses", "acknowledgements"
        )
        layout.addWidget(commands)

        actions = QHBoxLayout()
        self.start_button = self._button("Start output", self._start_output, "primary")
        self.stop_button = self._button("Stop output", self._stop_output, "danger")
        self.read_button = self._button("Read settings", self._read_settings)
        self.save_button = self._button("Save settings", self._save_config)
        self.stop_button.setEnabled(False)
        actions.addWidget(self.start_button)
        actions.addWidget(self.stop_button)
        actions.addWidget(self.read_button)
        actions.addStretch(1)
        actions.addWidget(self.save_button)
        layout.addLayout(actions)
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)
        self.statusBar().showMessage("Not connected.")

    def _apply_theme(self, color_scheme: Qt.ColorScheme | None = None) -> None:
        if color_scheme is None:
            color_scheme = QApplication.styleHints().colorScheme()
        if color_scheme == Qt.ColorScheme.Dark:
            colors = {
                "window": "#171a21",
                "text": "#e5e9f0",
                "surface": "#202630",
                "border": "#394454",
                "group_title": "#dbe5f3",
                "page_title": "#f2f5fb",
                "muted": "#aab6c8",
                "field": "#171d27",
                "field_border": "#455266",
                "focus": "#6ca8f5",
                "button": "#293342",
                "button_hover": "#354256",
                "primary": "#3478c8",
                "primary_hover": "#4389d8",
                "danger": "#ff8585",
            }
        else:
            colors = {
                "window": "#f4f6f9",
                "text": "#202938",
                "surface": "#ffffff",
                "border": "#dce2ea",
                "group_title": "#34445a",
                "page_title": "#17263c",
                "muted": "#637187",
                "field": "#ffffff",
                "field_border": "#cbd4df",
                "focus": "#3b78c8",
                "button": "#ffffff",
                "button_hover": "#edf2f8",
                "primary": "#2468b4",
                "primary_hover": "#1d5899",
                "danger": "#a63232",
            }
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background: %(window)s; color: %(text)s;
            }
            QGroupBox {
                background: %(surface)s; border: 1px solid %(border)s;
                border-radius: 8px; margin-top: 10px; padding: 14px 12px 12px;
                font-weight: 600;
            }
            QGroupBox::title {
                subcontrol-origin: margin; left: 10px; padding: 0 5px;
                color: %(group_title)s;
            }
            QLabel#pageTitle {
                font-size: 19pt; font-weight: 700; color: %(page_title)s;
            }
            QLabel#subtitle, QLabel#helpText { color: %(muted)s; }
            QLineEdit, QComboBox {
                background: %(field)s; border: 1px solid %(field_border)s;
                border-radius: 5px; padding: 6px 8px; min-height: 20px;
            }
            QComboBox QAbstractItemView {
                background: %(field)s; color: %(text)s;
                selection-background-color: %(primary)s;
            }
            QLineEdit:focus, QComboBox:focus { border-color: %(focus)s; }
            QPushButton {
                background: %(button)s; border: 1px solid %(field_border)s;
                border-radius: 5px; padding: 7px 12px; min-height: 20px;
            }
            QPushButton:hover { background: %(button_hover)s; }
            QPushButton#primaryButton {
                background: %(primary)s; border-color: %(primary)s; color: white;
                font-weight: 600;
            }
            QPushButton#primaryButton:hover { background: %(primary_hover)s; }
            QPushButton#dangerButton { color: %(danger)s; }
            QStatusBar {
                background: %(surface)s; border-top: 1px solid %(border)s;
            }
            """ % colors
        )

    @staticmethod
    def _button(text: str, callback: Any, style: str = ""):
        from PySide6.QtWidgets import QPushButton

        button = QPushButton(text)
        if style == "primary":
            button.setObjectName("primaryButton")
        elif style == "danger":
            button.setObjectName("dangerButton")
        button.clicked.connect(callback)
        return button

    def _add_field(
        self, form: QFormLayout, label: str, name: str, default: str
    ) -> QLineEdit:
        field = QLineEdit(default)
        field.setClearButtonEnabled(bool(default))
        form.addRow(label, field)
        self._text_fields[name] = field
        return field

    def _add_check(self, layout: Any, label: str, name: str) -> QCheckBox:
        checkbox = QCheckBox(label)
        checkbox.setChecked(name == "acknowledgements")
        if name == "ramp_enabled":
            checkbox.toggled.connect(self._sync_timing_controls)
        layout.addWidget(checkbox)
        self._checks[name] = checkbox
        return checkbox

    def _sync_timing_controls(self, *_: Any) -> None:
        ramp = self._checks.get("ramp_enabled")
        ramp_enabled = bool(ramp and ramp.isChecked())
        if ramp_enabled:
            self.timed_radio.setChecked(True)
        timed = self.timed_radio.isChecked() or ramp_enabled
        self.continuous_radio.setEnabled(not ramp_enabled)
        self.duration.setEnabled(timed)
        self.output_duty.setEnabled(not ramp_enabled)

    def _refresh_ports(self) -> None:
        try:
            from serial.tools import list_ports

            ports = [port.device for port in list_ports.comports()]
        except ImportError:
            ports = []
        current = self.port.currentText()
        self.port.clear()
        self.port.addItems(ports)
        self.port.setEditText(current if current else (ports[0] if ports else ""))

    def _connect(self) -> None:
        if self.controller.connected:
            try:
                self.controller.disconnect()
                self.connect_button.setText("Connect")
                self.statusBar().showMessage("Disconnected.")
            except Exception as exc:
                QMessageBox.critical(self, "Disconnect failed", str(exc))
            return
        try:
            port = self.port.currentText().strip()
            if not port:
                raise ValueError("Select or enter a serial port.")
            baud_rate = int(self.baud.currentText())
            self.controller.connect(port, baud_rate)
            self.connect_button.setText("Disconnect")
            self.statusBar().showMessage(f"Connected to {port} at {baud_rate} baud.")
        except Exception as exc:
            QMessageBox.critical(self, "Connection failed", str(exc))

    def _get_protocol(self) -> SerialProtocol:
        protocol = SerialProtocol(
            set_frequency=self._text_fields["command_frequency"].text(),
            set_duty=self._text_fields["command_duty"].text(),
            start=self._text_fields["command_start"].text(),
            stop=self._text_fields["command_stop"].text(),
            line_ending=self._text_fields["line_ending"].text(),
            acknowledgements=self._checks["acknowledgements"].isChecked(),
        )
        protocol.validate()
        return protocol

    def _read_settings(self) -> None:
        try:
            response = self.controller.read_settings(self._get_protocol())
            self.statusBar().showMessage(f"Device settings: {response}")
        except Exception as exc:
            QMessageBox.critical(self, "Could not read settings", str(exc))

    def _start_output(self) -> None:
        try:
            protocol = self._get_protocol()
            ramp_enabled = self._checks["ramp_enabled"].isChecked()
            duty = self._integer_value(
                "ramp_start" if ramp_enabled else "duty_percent",
                "Ramp start duty" if ramp_enabled else "Duty cycle",
                0,
                100,
            )
            timed = self.timed_radio.isChecked() or ramp_enabled
            duration = (
                float(self._text_fields["duration"].text()) if timed else None
            )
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
                frequency_hz=float(self._text_fields["frequency_hz"].text()),
                start_duty=duty,
                active_low=self._checks["active_low"].isChecked(),
                duration_seconds=duration,
                ramp_end_duty=ramp_end,
                ramp_mode=self.ramp_mode.currentText().lower(),
                ramp_steps=steps,
            )
            self.start_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.read_button.setEnabled(False)
        except Exception as exc:
            QMessageBox.critical(self, "Cannot start output", str(exc))

    def _integer_value(self, key: str, label: str, minimum: int, maximum: int) -> int:
        value = float(self._text_fields[key].text())
        if not value.is_integer() or not minimum <= value <= maximum:
            raise ValueError(
                f"{label} must be a whole number from {minimum} to {maximum}."
            )
        return int(value)

    def _stop_output(self) -> None:
        try:
            self.controller.stop()
        except Exception as exc:
            QMessageBox.critical(self, "Stop failed", str(exc))
        finally:
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self.read_button.setEnabled(True)

    def _drain_messages(self) -> None:
        try:
            while True:
                self.statusBar().showMessage(self._messages.get_nowait())
                if not self.controller.running:
                    self.start_button.setEnabled(True)
                    self.stop_button.setEnabled(False)
                    self.read_button.setEnabled(True)
        except queue.Empty:
            pass

    def _save_config(self) -> None:
        values = {
            name: field.text() for name, field in self._text_fields.items()
        }
        values.update(
            {name: checkbox.isChecked() for name, checkbox in self._checks.items()}
        )
        values["run_mode"] = "timed" if self.timed_radio.isChecked() else "continuous"
        values["ramp_mode"] = self.ramp_mode.currentText()
        values["baud"] = self.baud.currentText()
        values["port"] = self.port.currentText()
        try:
            CONFIG_PATH.write_text(json.dumps(values, indent=2), encoding="utf-8")
            self.statusBar().showMessage(f"Settings saved to {CONFIG_PATH}")
        except OSError as exc:
            QMessageBox.critical(self, "Could not save settings", str(exc))

    def _load_config(self) -> None:
        try:
            values = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "Could not load settings", str(exc))
            return
        for name, field in self._text_fields.items():
            if name in values:
                field.setText(str(values[name]))
        for name, checkbox in self._checks.items():
            if name in values:
                checkbox.setChecked(bool(values[name]))
        self.timed_radio.setChecked(values.get("run_mode") == "timed")
        self.continuous_radio.setChecked(not self.timed_radio.isChecked())
        self.ramp_mode.setCurrentText(values.get("ramp_mode", "Linear"))
        self.baud.setCurrentText("9600")
        self.port.setEditText(values.get("port", ""))

    def closeEvent(self, event: Any) -> None:
        try:
            if self.controller.connected:
                self.controller.disconnect()
        except Exception as exc:
            QMessageBox.critical(self, "Disconnect failed", str(exc))
        event.accept()


def main() -> int:
    app = QApplication([])
    app.setStyle("Fusion")
    window = PwmApp()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
