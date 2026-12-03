"""ST-FMR GUI using PIEC's MeasurementApp framework.

Run from the repository root:
    python Measurements/STFMR/stfmr_GUI.py
"""

from functools import partial
import json
import math
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
import pandas as pd

from piec.drivers.autodetect import (
    _open_mcc_driver,
    _resolve_type_string,
    _safe_close,
    autodetect,
)
from piec.drivers.daq.daq import Daq
from piec.drivers.daq.usb231 import USB231
from piec.drivers.emulators.daq_to_field_controller import DaqFieldController
from piec.drivers.emulators.daq_to_gaussmeter import DaqAsGaussmeter
from piec.drivers.emulators.source_as_field_controller import SourceAsFieldController
from piec.measurement.gui_utils import MeasurementApp
from piec.measurement.stfmr import STFMR

DAQ_ADDRESS = "DAQ emulator"
SOURCE_ADDRESS = "Source emulator"
DAQ_AI_MODES = ("DIFF", "SE")

DEFAULT_DAQ = {
    "board": "0",
    "ai_mode": "DIFF",
    "ao_channel": 0,
    "ao_min": -10.0,
    "ao_max": 10.0,
    "ao_sample_rate": 1000.0,
    "command_gain": 100.0,
    "command_offset": 0.0,
    "field_input": 0,
    "monitor_gain": 100.0,
    "monitor_offset": 0.0,
}

DEFAULT_SOURCE = {
    "category": "sourcemeter",
    "address": "VIRTUAL",
    "mode": "current",
    "channel": 1,
    "gain": 100.0,
    "offset": 0.0,
    "minimum": -1.0,
    "maximum": 1.0,
    "compliance": 10.0,
}

DEFAULTS = {
    "fields_start": "700",
    "fields_stop": "0",
    "field_points": "50",
    "include_endpoint": "False",
    "custom_fields": "",
    "field_unit": "Oe",
    "field_calibration": "",
    "field_offset": "0",
    "rf_frequencies_ghz": "3.0",
    "rf_powers_dbm": "10",
    "lockin_frequencies_hz": "17.37",
    "angles_deg": "0",
    "lockin_amplitude": "0.4",
    "lockin_sensitivity": "",
    "measure_time": "3",
    "field_settle_s": "1",
    "rf_settle_s": "0",
    "lockin_settle_s": "0.5",
    "angle_settle_s": "1",
    "sample_interval": "0.1",
    "field_tolerance": "",
    "stability_timeout_s": "30",
    "motor_steps_per_180_deg": "380",
    "forward_direction": "0",
}

LABELS = {
    "fields_start": "First field (field units)",
    "fields_stop": "Last field (field units)",
    "field_points": "Number of field points",
    "include_endpoint": "Include last field (True/False)",
    "custom_fields": "Custom fields (optional, overrides start/stop)",
    "field_unit": "Magnetic field units (metadata)",
    "field_calibration": "Field calibration CSV (optional)",
    "field_offset": "Field offset (field units)",
    "rf_frequencies_ghz": "RF frequencies (GHz, list or start:stop:step)",
    "rf_powers_dbm": "RF powers (dBm, list or start:stop:step)",
    "lockin_frequencies_hz": "Lock-in frequencies (Hz, list or start:stop:step)",
    "angles_deg": "Relative angles (deg, list or start:stop:step)",
    "lockin_amplitude": "Lock-in oscillator amplitude (V)",
    "lockin_sensitivity": "Lock-in sensitivity (optional)",
    "measure_time": "Averaging duration per point (s)",
    "field_settle_s": "Field settling delay (s)",
    "rf_settle_s": "RF settling delay (s)",
    "lockin_settle_s": "Lock-in frequency settle delay (s)",
    "angle_settle_s": "Angle settling delay (s)",
    "sample_interval": "Sample interval (s)",
    "field_tolerance": "Field tolerance (optional, gaussmeter)",
    "stability_timeout_s": "Field settling timeout (s)",
    "motor_steps_per_180_deg": "Motor steps per 180 deg",
    "forward_direction": "Motor positive direction bit (0/1)",
}


def _parse_sweep(text):
    """Parse comma-separated numbers and/or ``start:stop:step`` ranges into a tuple of floats."""
    tokens = [token.strip() for token in str(text).split(",") if token.strip()]
    if not tokens:
        raise ValueError("A scan axis cannot be empty")
    values = []
    for token in tokens:
        if ":" in token:
            parts = [part.strip() for part in token.split(":")]
            if len(parts) != 3:
                raise ValueError(f"Range {token!r} must have format start:stop:step")
            start, stop, step = (float(p) for p in parts)
            if not all(math.isfinite(v) for v in (start, stop, step)) or step == 0:
                raise ValueError(f"Invalid range {token!r}: require finite values and nonzero step")
            if abs(stop - start) <= 1e-12:
                values.append(start)
                continue
            if (stop - start) * step < 0:
                raise ValueError(
                    f"Invalid range {token!r}: step {step} does not move from {start} toward {stop}"
                )
            count = int(math.floor((stop - start) / step + 1e-9)) + 1
            for idx in range(count):
                val = start + idx * step
                if abs(val - stop) <= 1e-9 * abs(step):
                    val = stop
                values.append(float(val))
        else:
            val = float(token)
            if not math.isfinite(val):
                raise ValueError(f"Nonfinite value in scan axis: {token!r}")
            values.append(val)
    return tuple(values)


class _QueuedConsole:
    """Forward worker stdout/stderr writes onto the Tk thread queue."""

    def __init__(self, events):
        self.events = events

    def write(self, text):
        self.events.put(("log", text))

    def flush(self):
        pass


class STFMRApp(MeasurementApp):
    """ST-FMR GUI with required field/lock-in/RF and optional gaussmeter/stepper."""

    _instruments = ("field_controller", "lockin", "rf_source", "gaussmeter", "stepper_motor")

    def __init__(self, root):
        self._worker = None
        self._events = queue.Queue()
        self._updates = queue.Queue(maxsize=1)
        self._closing = False
        self._last_frame = None
        self._owned_daq = None
        self._owned_source = None
        self._source_output = None
        self._setup_window = None
        self.connection_setup = {
            "daq": dict(DEFAULT_DAQ),
            "source": dict(DEFAULT_SOURCE),
        }
        self.dynamic_inputs = {}
        self.paused = False

        super().__init__(root, title="ST-FMR Measurement GUI", geometry="1600x900")
        sys.stdout = sys.stderr = _QueuedConsole(self._events)
        self.save_dir_entry.insert(0, "scratch")

        for role in ("field_controller", "gaussmeter"):
            widget = self.instrument_address_entries[role]
            widget["values"] = list(widget["values"]) + [DAQ_ADDRESS]
        fc_widget = self.instrument_address_entries["field_controller"]
        fc_widget["values"] = list(fc_widget["values"]) + [SOURCE_ADDRESS]

        self.use_gaussmeter = tk.BooleanVar(root, value=False)
        self.use_stepper = tk.BooleanVar(root, value=False)
        self.configure_lockin_var = tk.BooleanVar(root, value=True)
        self.use_gaussmeter.trace_add("write", lambda *_: self._update_optional_instruments())
        self.use_stepper.trace_add("write", lambda *_: self._update_optional_instruments())

        self.gaussmeter_toggle = ttk.Checkbutton(
            self.static_frame, text="Use gaussmeter", variable=self.use_gaussmeter,
        )
        self.gaussmeter_toggle.grid(row=2, column=0, sticky="w", pady=4)
        self.stepper_toggle = ttk.Checkbutton(
            self.static_frame, text="Use angle control (stepper)", variable=self.use_stepper,
        )
        self.stepper_toggle.grid(row=2, column=1, sticky="w", pady=4)
        self.configure_lockin_toggle = ttk.Checkbutton(
            self.static_frame, text="Configure lock-in", variable=self.configure_lockin_var,
        )
        self.configure_lockin_toggle.grid(row=2, column=2, sticky="w", pady=4)

        self.setup_button = ttk.Button(
            self.static_frame, text="CONNECTION SETUP...", command=self.open_connection_setup,
        )
        self.setup_button.grid(row=3, column=0, columnspan=3, sticky="ew", pady=4)

        self.control_frame = ttk.Frame(self.right_panel, style="TFrame")
        self.control_frame.grid(row=1, column=0, pady=10)
        self.pause_button = ttk.Button(self.control_frame, text="PAUSE", command=self.toggle_pause)
        self.pause_button.pack(side="left", padx=5)
        self.stop_button = ttk.Button(self.control_frame, text="STOP", command=self.stop_measurement)
        self.stop_button.pack(side="left", padx=5)
        self.control_frame.grid_remove()

        self.setup_dynamic_inputs()
        self._update_optional_instruments()
        self._poll_id = self.root.after(100, self._poll)
        self.console.write("ST-FMR ready: instrument addresses default to VIRTUAL.\n")

    def setup_dynamic_inputs(self):
        self.dynamic_frame.config(text="ST-FMR MEASUREMENT INPUTS")
        canvas = tk.Canvas(self.dynamic_frame, height=340, bg="#2B2B2B", highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.dynamic_frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        grid = ttk.Frame(canvas, style="Card.TFrame")
        canvas.create_window((0, 0), window=grid, anchor="nw")
        grid.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))

        for index, (name, value) in enumerate(DEFAULTS.items()):
            ttk.Label(grid, text=LABELS[name]).grid(row=index, column=0, sticky="w", pady=2)
            entry = ttk.Entry(grid, width=25)
            entry.grid(row=index, column=1, sticky="w", padx=4, pady=2)
            entry.insert(0, str(value))
            self.dynamic_inputs[name] = entry
            if name == "field_calibration":
                def _browse_field_cal(target=entry):
                    chosen = filedialog.askopenfilename(
                        parent=self.root,
                        filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
                    )
                    if chosen:
                        target.delete(0, tk.END)
                        target.insert(0, chosen)
                ttk.Button(grid, text="...", width=3, command=_browse_field_cal).grid(
                    row=index, column=2, padx=(0, 4), pady=2
                )
        if hasattr(self, "_apply_saved_dynamic"):
            self._apply_saved_dynamic()

        ttk.Label(self.plot_config_frame, text="X axis:").grid(row=0, column=0, sticky="w")
        self.x_axis = ttk.Combobox(
            self.plot_config_frame,
            values=[
                "field", "requested_field", "rf_frequency_hz",
                "rf_power_dbm", "angle_deg", "lockin_frequency_hz",
            ],
            state="readonly",
            width=23,
        )
        self.x_axis.grid(row=0, column=1, pady=2)
        self.x_axis.set("field")
        self.x_axis.bind("<<ComboboxSelected>>", lambda event: self._draw())

        ttk.Label(self.plot_config_frame, text="Y axis:").grid(row=1, column=0, sticky="w")
        self.y_axis = ttk.Combobox(
            self.plot_config_frame, values=["X", "Y"], state="readonly", width=23,
        )
        self.y_axis.grid(row=1, column=1, pady=2)
        self.y_axis.set("X")
        self.y_axis.bind("<<ComboboxSelected>>", lambda event: self._draw())

        self.status_label = ttk.Label(self.plot_config_frame, text="Ready", wraplength=470)
        self.status_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _active_roles(self):
        return (
            ("field_controller", "lockin", "rf_source")
            + (("gaussmeter",) if self.use_gaussmeter.get() else ())
            + (("stepper_motor",) if self.use_stepper.get() else ())
        )

    def _update_optional_instruments(self):
        if self._worker is not None:
            return
        self.instrument_address_entries["gaussmeter"].state(
            ["!disabled" if self.use_gaussmeter.get() else "disabled"]
        )
        self.instrument_address_entries["stepper_motor"].state(
            ["!disabled" if self.use_stepper.get() else "disabled"]
        )

    def _open_daq_device(self, board=None, ai_mode=None):
        daq_cfg = self.connection_setup["daq"]
        board_str = str(daq_cfg["board"] if board is None else board).strip()
        mode = daq_cfg["ai_mode"] if ai_mode is None else ai_mode
        if board_str.upper() == "VIRTUAL":
            device = USB231("VIRTUAL")
        else:
            board_num = int(board_str)
            if board_num < 0:
                raise ValueError("MCC board number must be nonnegative")
            device = _open_mcc_driver(Daq, board_num, allow_generic=True)
        device.set_input_mode(mode)
        return device

    def _discover_daq(self, board_widget=None, ai_mode_widget=None):
        device = None
        try:
            board = board_widget.get() if board_widget is not None else self.connection_setup["daq"]["board"]
            ai_mode = ai_mode_widget.get() if ai_mode_widget is not None else self.connection_setup["daq"]["ai_mode"]
            device = self._open_daq_device(board=board, ai_mode=ai_mode)
            summary = f"Detected DAQ: {device.idn()} ({ai_mode}: {len(device.ai_channel)} AI / {len(device.ao_channel)} AO)"
            self.console.write(summary + "\n")
        except Exception as error:
            messagebox.showerror("DAQ discovery", str(error), parent=self.root)
        finally:
            _safe_close(device)

    def _discover_source(self, widgets=None):
        settings = self.connection_setup.get("source", DEFAULT_SOURCE)
        category = widgets["category"].get() if widgets else settings["category"]
        device = None
        try:
            device = autodetect(address=category, required_type=_resolve_type_string(category))
            if device is None:
                raise ConnectionError("No matching source detected")
            address = device.instrument.resource_name
            if widgets:
                widgets["address"].set(address)
            else:
                self.connection_setup.setdefault("source", dict(DEFAULT_SOURCE))["address"] = address
            self.console.write(f"Detected source: {device.idn()} at {address}\n")
        except Exception as error:
            messagebox.showerror("Source discovery", str(error), parent=self.root)
        finally:
            _safe_close(device)

    def autodetect_instruments(self):
        if self._worker is not None:
            return
        original = self.instrument_address_entries
        try:
            self.instrument_address_entries = {
                name: original[name]
                for name in self._active_roles()
                if original[name].get() not in (DAQ_ADDRESS, SOURCE_ADDRESS)
            }
            super().autodetect_instruments()
        finally:
            self.instrument_address_entries = original
        if any(original[name].get() == DAQ_ADDRESS for name in self._active_roles() if name in original):
            self._discover_daq()
        if original["field_controller"].get() == SOURCE_ADDRESS:
            self._discover_source()

    def open_connection_setup(self):
        if self._worker is not None:
            return
        if self._setup_window is not None and self._setup_window.winfo_exists():
            self._setup_window.lift()
            return
        window = tk.Toplevel(self.root)
        self._setup_window = window
        window.title("ST-FMR Connection Setup")
        window.transient(self.root)
        window.grab_set()

        notebook = ttk.Notebook(window)
        notebook.pack(fill="both", expand=True)

        conn_tab = ttk.Frame(notebook, style="Card.TFrame", padding=15)
        daq_tab = ttk.Frame(notebook, style="Card.TFrame", padding=15)
        src_tab = ttk.Frame(notebook, style="Card.TFrame", padding=15)
        notebook.add(conn_tab, text="Connections")
        notebook.add(daq_tab, text="DAQ settings")
        notebook.add(src_tab, text="Source settings")

        choices = {
            "Instrument address": None,
            "Shared DAQ channel": DAQ_ADDRESS,
            "Current or voltage source": SOURCE_ADDRESS,
        }
        backends = {}
        for row, (role, label, options) in enumerate((
            ("field_controller", "Field controller", ("Instrument address", "Shared DAQ channel", "Current or voltage source")),
            ("gaussmeter", "Gaussmeter (optional)", ("Instrument address", "Shared DAQ channel")),
        )):
            ttk.Label(conn_tab, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=5)
            widget = ttk.Combobox(conn_tab, values=options, width=28, state="readonly")
            selected = self.instrument_address_entries[role].get()
            widget.set(next((lbl for lbl in options if choices[lbl] == selected), "Instrument address"))
            widget.grid(row=row, column=1, sticky="ew", pady=5)
            backends[role] = widget
        ttk.Label(
            conn_tab,
            text=(
                "Instrument address uses the selector on the main window (including VIRTUAL).\n"
                "Shared DAQ channel adapts a DAQ board via DaqFieldController / DaqAsGaussmeter.\n"
                "Current or voltage source adapts a sourcemeter or calibrator via SourceAsFieldController."
            ),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(12, 0))

        daq_cfg = {**DEFAULT_DAQ, **self.connection_setup.get("daq", {})}
        daq_widgets = {}
        daq_fields = [
            ("board", "MCC board number (or VIRTUAL)", None),
            ("ai_mode", "Analog input mode", DAQ_AI_MODES),
            ("ao_channel", "Magnet AO channel", None),
            ("ao_min", "AO minimum voltage (V)", None),
            ("ao_max", "AO maximum voltage (V)", None),
            ("command_gain", "Command gain (field_unit / V)", None),
            ("command_offset", "Command offset (field_unit)", None),
            ("field_input", "Gaussmeter AI channel", None),
            ("monitor_gain", "Monitor gain (field_unit / V)", None),
            ("monitor_offset", "Monitor offset (field_unit)", None),
        ]
        for row, (key, label, options) in enumerate(daq_fields):
            ttk.Label(daq_tab, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=2)
            if options is not None:
                widget = ttk.Combobox(daq_tab, values=options, state="readonly", width=26)
                widget.set(str(daq_cfg[key]))
            else:
                widget = ttk.Entry(daq_tab, width=28)
                widget.insert(0, str(daq_cfg[key]))
            widget.grid(row=row, column=1, sticky="ew", pady=2)
            daq_widgets[key] = widget
            if key == "board":
                ttk.Button(
                    daq_tab, text="DISCOVER DAQ",
                    command=lambda: self._discover_daq(daq_widgets["board"], daq_widgets["ai_mode"]),
                ).grid(row=row, column=2, padx=6)

        src_cfg = {**DEFAULT_SOURCE, **self.connection_setup.get("source", {})}
        src_widgets = {}
        src_fields = [
            ("category", "PIEC source category", ("sourcemeter", "dc_calibrator")),
            ("address", "Source address", ("VIRTUAL", *self.get_visa_resources())),
            ("mode", "Output mode", ("current", "voltage")),
            ("channel", "Sourcemeter channel", None),
            ("gain", "Calibration (field_unit/A or field_unit/V)", None),
            ("offset", "Field offset (field_unit)", None),
            ("minimum", "Minimum source output (A or V)", None),
            ("maximum", "Maximum source output (A or V)", None),
            ("compliance", "SMU compliance (V in current mode; A in voltage mode)", None),
        ]
        for row, (key, label, options) in enumerate(src_fields):
            ttk.Label(src_tab, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=3)
            if options is not None:
                widget = ttk.Combobox(
                    src_tab, values=options,
                    state="normal" if key == "address" else "readonly", width=26,
                )
                widget.set(str(src_cfg[key]))
            else:
                widget = ttk.Entry(src_tab, width=28)
                widget.insert(0, str(src_cfg[key]))
            widget.grid(row=row, column=1, sticky="ew", pady=3)
            src_widgets[key] = widget
        ttk.Button(
            src_tab, text="DISCOVER SOURCE", command=lambda: self._discover_source(src_widgets),
        ).grid(row=len(src_fields), column=1, pady=8)

        def apply():
            try:
                new_daq = {}
                board_text = daq_widgets["board"].get().strip()
                if board_text.upper() != "VIRTUAL":
                    if int(board_text) < 0:
                        raise ValueError("MCC board number must be nonnegative")
                new_daq["board"] = board_text
                new_daq["ai_mode"] = daq_widgets["ai_mode"].get()
                new_daq["ao_channel"] = int(daq_widgets["ao_channel"].get())
                new_daq["field_input"] = int(daq_widgets["field_input"].get())
                if new_daq["ao_channel"] < 0 or new_daq["field_input"] < 0:
                    raise ValueError("DAQ channel indices must be nonnegative")
                for key in ("ao_min", "ao_max", "command_gain", "command_offset",
                            "monitor_gain", "monitor_offset"):
                    new_daq[key] = float(daq_widgets[key].get())
                    if not math.isfinite(new_daq[key]):
                        raise ValueError(f"{key} must be finite")
                if new_daq["ao_min"] >= new_daq["ao_max"]:
                    raise ValueError("AO minimum voltage must be less than AO maximum voltage")
                if new_daq["command_gain"] == 0 or new_daq["monitor_gain"] == 0:
                    raise ValueError("Gains must be nonzero")
                new_daq["ao_sample_rate"] = float(daq_cfg.get("ao_sample_rate", 1000.0))

                new_src = {key: widget.get().strip() for key, widget in src_widgets.items()}
                new_src["channel"] = int(new_src["channel"])
                for key in ("gain", "offset", "minimum", "maximum", "compliance"):
                    new_src[key] = float(new_src[key])
                    if not math.isfinite(new_src[key]):
                        raise ValueError(f"Source {key} must be finite")
                if new_src["minimum"] >= new_src["maximum"] or new_src["channel"] < 1:
                    raise ValueError("Require increasing source limits and a positive channel")
                if new_src["gain"] == 0:
                    raise ValueError("Source calibration gain must be nonzero")
                if new_src["category"] == "sourcemeter" and new_src["compliance"] <= 0:
                    raise ValueError("Sourcemeter compliance must be positive")

                for role, widget in backends.items():
                    selector = self.instrument_address_entries[role]
                    backend = choices[widget.get()]
                    if backend is not None:
                        selector.set(backend)
                    elif selector.get() in (DAQ_ADDRESS, SOURCE_ADDRESS):
                        selector.set("VIRTUAL")

                self.connection_setup = {"daq": new_daq, "source": new_src}
            except Exception as error:
                messagebox.showerror("Invalid connection setup", str(error), parent=window)
                return
            window.destroy()

        actions = ttk.Frame(window, padding=10)
        actions.pack(fill="x")
        ttk.Button(actions, text="APPLY", command=apply).pack(side="right", padx=5)
        ttk.Button(actions, text="CANCEL", command=window.destroy).pack(side="right", padx=5)

    def save_settings(self):
        if not super().save_settings():
            return False
        try:
            path = Path(self.get_settings_file_path())
            settings = json.loads(path.read_text(encoding="utf-8"))
            settings["stfmr_connection"] = self.connection_setup
            path.write_text(json.dumps(settings, indent=4), encoding="utf-8")
            return True
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror("Save settings", str(error), parent=self.root)
            return False

    def load_settings(self):
        try:
            path = self.get_settings_file_path()
            if path and Path(path).exists():
                settings = json.loads(Path(path).read_text(encoding="utf-8"))
                setup = settings.get("stfmr_connection")
                if isinstance(setup, dict):
                    daq_cfg = {**DEFAULT_DAQ, **setup.get("daq", {})}
                    src_cfg = {**DEFAULT_SOURCE, **setup.get("source", {})}
                    self.connection_setup = {"daq": daq_cfg, "source": src_cfg}
        except (OSError, ValueError, TypeError) as error:
            print(f"Could not load ST-FMR connection setup: {error}")
        super().load_settings()
        self._update_optional_instruments()

    def close_instruments(self):
        try:
            super().close_instruments()
        finally:
            try:
                if self._owned_source is not None:
                    source, self._owned_source = self._owned_source, None
                    output, self._source_output = self._source_output, None
                    try:
                        if output is not None:
                            output(on=False)
                    finally:
                        source.close()
            finally:
                if self._owned_daq is not None:
                    device, self._owned_daq = self._owned_daq, None
                    device.close()

    def _connect_roles(self, roles):
        """Connect active instruments, adapting shared DAQ or source when selected."""
        self.close_instruments()
        daq_cfg = self.connection_setup["daq"]
        src_cfg = self.connection_setup["source"]
        try:
            if any(self.instrument_address_entries[role].get() == DAQ_ADDRESS for role in roles):
                self._owned_daq = self._open_daq_device()
            for role in roles:
                address = self.instrument_address_entries[role].get().strip()
                if role == "field_controller" and address == SOURCE_ADDRESS:
                    src_addr = src_cfg["address"]
                    if src_addr.upper() == "VIRTUAL":
                        src_addr = "VIRTUAL_" + src_cfg["category"]
                    self._owned_source = autodetect(
                        address=src_addr,
                        required_type=_resolve_type_string(src_cfg["category"]),
                    )
                    if self._owned_source is None:
                        raise ConnectionError("Could not connect to the selected source")
                    source = self._owned_source
                    channel, mode = src_cfg["channel"], src_cfg["mode"]
                    if src_cfg["category"] == "sourcemeter":
                        if mode == "current":
                            def setter(value):
                                source.set_source_current(channel=channel, current=value)
                        else:
                            def setter(value):
                                source.set_source_voltage(channel=channel, voltage=value)
                    else:
                        setter = partial(source.set_output, mode=mode)
                    self.instruments[role] = SourceAsFieldController(
                        source,
                        setter,
                        src_cfg["gain"],
                        (src_cfg["minimum"], src_cfg["maximum"]),
                        offset=src_cfg["offset"],
                    )
                elif address == DAQ_ADDRESS and role == "field_controller":
                    self.instruments[role] = DaqFieldController(
                        self._owned_daq,
                        daq_cfg["ao_channel"],
                        gain=daq_cfg["command_gain"],
                        offset=daq_cfg["command_offset"],
                        output_limits=(daq_cfg["ao_min"], daq_cfg["ao_max"]),
                        ao_sample_rate=float(daq_cfg.get("ao_sample_rate", 1000.0)),
                    )
                elif address == DAQ_ADDRESS and role == "gaussmeter":
                    self.instruments[role] = DaqAsGaussmeter(
                        self._owned_daq,
                        daq_cfg["field_input"],
                        gain=daq_cfg["monitor_gain"],
                        offset=daq_cfg["monitor_offset"],
                    )
                else:
                    self.instruments[role] = super().connect_instrument(role)
            return self.instruments
        except Exception:
            self.close_instruments()
            raise

    def _get_parameters(self):
        params = {key: entry.get().strip() for key, entry in self.dynamic_inputs.items()}
        if params["custom_fields"]:
            fields = _parse_sweep(params["custom_fields"])
        else:
            points = int(params["field_points"])
            if points < 1:
                raise ValueError("field_points must be >= 1")
            fields = np.linspace(
                float(params["fields_start"]),
                float(params["fields_stop"]),
                points,
                endpoint=params["include_endpoint"].lower() in ("true", "yes", "1"),
            )
        angles_deg = _parse_sweep(params["angles_deg"]) if self.use_stepper.get() else (0.0,)
        field_tolerance = (
            float(params["field_tolerance"])
            if self.use_gaussmeter.get() and params["field_tolerance"]
            else None
        )
        return dict(
            fields=fields,
            rf_frequencies_hz=tuple(v * 1e9 for v in _parse_sweep(params["rf_frequencies_ghz"])),
            rf_powers_dbm=_parse_sweep(params["rf_powers_dbm"]),
            lockin_frequencies_hz=_parse_sweep(params["lockin_frequencies_hz"]),
            angles_deg=angles_deg,
            field_unit=params["field_unit"] or "Oe",
            field_calibration=params["field_calibration"] or None,
            field_offset=float(params["field_offset"]),
            lockin_amplitude=float(params["lockin_amplitude"]),
            lockin_sensitivity=params["lockin_sensitivity"] or None,
            measure_time=float(params["measure_time"]),
            field_settle_s=float(params["field_settle_s"]),
            rf_settle_s=float(params["rf_settle_s"]),
            lockin_settle_s=float(params["lockin_settle_s"]),
            angle_settle_s=float(params["angle_settle_s"]),
            sample_interval=float(params["sample_interval"]),
            field_tolerance=field_tolerance,
            stability_timeout_s=float(params["stability_timeout_s"]),
            motor_steps_per_180_deg=float(params["motor_steps_per_180_deg"]),
            forward_direction=int(params["forward_direction"]),
            save_dir=self.save_dir_entry.get().strip() or "scratch",
            on_update=self._queue_update,
        )

    def _is_physical_run(self, roles):
        for role in roles:
            addr = self.instrument_address_entries[role].get().strip()
            if addr == DAQ_ADDRESS:
                if self.connection_setup["daq"]["board"].strip().upper() != "VIRTUAL":
                    return True
            elif addr == SOURCE_ADDRESS:
                if self.connection_setup["source"]["address"].strip().upper() != "VIRTUAL":
                    return True
            elif addr.upper() != "VIRTUAL":
                return True
        return False

    def _configure_source(self):
        source = self._owned_source
        src_cfg = self.connection_setup["source"]
        channel, mode = src_cfg["channel"], src_cfg["mode"]
        if src_cfg["category"] == "sourcemeter":
            self._source_output = partial(source.output, channel=channel)
            self._source_output(on=False)
            if mode == "current":
                source.configure_current_source(
                    channel=channel, current=0.0, voltage_compliance=src_cfg["compliance"]
                )
            else:
                source.configure_voltage_source(
                    channel=channel, voltage=0.0, current_compliance=src_cfg["compliance"]
                )
        else:
            self._source_output = source.output
            self._source_output(on=False)
        self.experiment.field_controller.set_field(0.0)
        self._source_output(on=True)

    def _set_editing(self, enabled):
        state = ["!disabled" if enabled else "disabled"]
        for role, widget in self.instrument_address_entries.items():
            widget.state(state)
        self.gaussmeter_toggle.state(state)
        self.stepper_toggle.state(state)
        self.configure_lockin_toggle.state(state)
        self.setup_button.state(state)
        if enabled:
            self._update_optional_instruments()

    def run_measurement(self):
        if self._worker is not None:
            return
        try:
            roles = self._active_roles()
            params = self._get_parameters()
            if self._is_physical_run(roles) and not messagebox.askyesno(
                "Physical instrument safety",
                "Verify field calibration, output limits, RF power, and stepper orientation.\n"
                "Continue with physical instrument outputs?",
                parent=self.root,
            ):
                return
            inst = self._connect_roles(roles)
            self.experiment = STFMR(
                inst["field_controller"],
                inst["lockin"],
                inst["rf_source"],
                gaussmeter=inst.get("gaussmeter"),
                stepper=inst.get("stepper_motor"),
                **params,
            )
            self._configure_lockin = bool(self.configure_lockin_var.get())
        except Exception as error:
            self.close_instruments()
            self.experiment = None
            messagebox.showerror("ST-FMR configuration", str(error), parent=self.root)
            return

        self._last_frame = None
        self.paused = False
        self.pause_button.configure(text="PAUSE")
        self.pause_button.state(["!disabled"])
        self.stop_button.state(["!disabled"])
        self.run_button.grid_remove()
        self.control_frame.grid()
        self._set_editing(False)
        self.status_label.configure(text="Running")
        try:
            self._updates.get_nowait()
        except queue.Empty:
            pass
        self._worker = threading.Thread(target=self._acquire, daemon=False)
        self._worker.start()

    def _acquire(self):
        try:
            if self._owned_source is not None:
                self._configure_source()
            self.experiment.run_experiment(configure_lockin=self._configure_lockin)
            self._events.put(("done", f"{self.experiment.status}: {self.experiment.filename or 'no data'}"))
        except Exception as error:
            self._events.put(("error", str(error)))
        finally:
            try:
                self.close_instruments()
            except Exception as error:
                self._events.put(("error", f"Connection close failed: {error}"))
            self._events.put(("finished", None))

    def _queue_update(self, frame):
        try:
            self._updates.get_nowait()
        except queue.Empty:
            pass
        self._updates.put_nowait(frame)

    def toggle_pause(self):
        if self._worker is None or self.experiment is None:
            return
        self.paused = not self.paused
        if self.paused:
            self.experiment.request_pause()
            self.status_label.configure(text="Paused")
        else:
            self.experiment.request_resume()
            self.status_label.configure(text="Running")
        self.pause_button.configure(text="RESUME" if self.paused else "PAUSE")

    def stop_measurement(self):
        if self._worker is not None and self.experiment is not None:
            self.experiment.request_stop()
            self.stop_button.state(["disabled"])
            self.status_label.configure(text="Stopping; disabling RF and zeroing field...")

    def _poll(self):
        should_reschedule = True
        try:
            try:
                self._last_frame = self._updates.get_nowait()
                self._draw()
            except queue.Empty:
                pass
            except Exception as error:
                self.console.write(f"Plot update failed: {error}\n")

            while True:
                try:
                    kind, message = self._events.get_nowait()
                except queue.Empty:
                    break
                if kind == "log":
                    self.console.write(message)
                elif kind == "finished":
                    self._worker = None
                    self.control_frame.grid_remove()
                    self.run_button.grid()
                    self.run_button.state(["!disabled"])
                    self._set_editing(True)
                    self.experiment = None
                    if self._closing:
                        should_reschedule = False
                        self._finish_close()
                        return
                else:
                    if kind == "done":
                        try:
                            self._last_frame = self._updates.get_nowait()
                        except queue.Empty:
                            pass
                        self._draw()
                    self.status_label.configure(text=message)
                    self.console.write(message + "\n")
                    if kind == "error":
                        messagebox.showerror("ST-FMR acquisition failed", message, parent=self.root)
        finally:
            if should_reschedule:
                try:
                    if self.root.winfo_exists():
                        self._poll_id = self.root.after(60, self._poll)
                except tk.TclError:
                    self._poll_id = None

    def _draw(self):
        frame = self._last_frame
        if frame is None or frame.empty:
            return
        x_col = self.x_axis.get()
        y_col = self.y_axis.get()
        if x_col not in frame.columns or y_col not in frame.columns:
            return
        grouping = [
            col for col in (
                "rf_frequency_hz", "rf_power_dbm", "lockin_frequency_hz", "angle_deg", "field"
            )
            if col != x_col and col in frame.columns and frame[col].nunique() > 1
        ]
        self.ax.clear()
        groups = [((), frame)] if not grouping else list(frame.groupby(grouping, sort=False))
        for key, group in groups[:20]:
            label = ", ".join(
                f"{k}={v:g}" for k, v in zip(grouping, key if isinstance(key, tuple) else (key,))
            )
            self.ax.plot(group[x_col], group[y_col], "o-", markersize=3, label=label if label else None)
        if len(groups) > 1:
            self.ax.legend(fontsize=7, ncol=2)
        self.ax.set_xlabel(x_col)
        self.ax.set_ylabel(f"Lock-in {y_col} (V)")
        self.ax.set_title("ST-FMR live acquisition")
        self.ax.grid(alpha=0.3)
        self.canvas.draw_idle()

    def on_closing(self):
        if self._worker is not None and self._worker.is_alive():
            self._closing = True
            self.stop_measurement()
            return
        if self._worker is not None:
            self._worker = None
            if not self.instruments and self._owned_daq is None and self._owned_source is None:
                self.experiment = None
        if getattr(self, "_poll_id", None) is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        self._finish_close()

    def _finish_close(self):
        self._closing = False
        super().on_closing()
        try:
            if self.root.winfo_exists():
                self._poll_id = self.root.after(100, self._poll)
        except tk.TclError:
            pass


if __name__ == "__main__":
    root = tk.Tk()
    app = STFMRApp(root)
    root.mainloop()
