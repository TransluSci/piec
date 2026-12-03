"""Spin-torque ferromagnetic resonance (ST-FMR) acquisition for PIEC.

This module orchestrates PIEC instrument interfaces without embedding physical
transport commands or calibration tables:

- ``field_controller`` (:class:`~piec.drivers.field_controller.field_controller.FieldController`):
  required magnetic-field source (dedicated magnet supply, :class:`DaqFieldController`,
  or :class:`SourceAsFieldController`).
- ``lockin`` (:class:`~piec.drivers.lockin.lockin.Lockin`): required lock-in amplifier.
- ``rf_source`` (:class:`~piec.drivers.rf_source.rf_source.RFSource`): required CW RF source.
- ``gaussmeter`` (:class:`~piec.drivers.gaussmeter.gaussmeter.Gaussmeter`, optional):
  optional field monitor (real gaussmeter or :class:`DaqAsGaussmeter`) for measured
  field recording and optional field-convergence checks.
- ``stepper`` (:class:`~piec.drivers.stepper_motor.stepper_motor.Stepper`, optional):
  optional sample rotation stage, required only when sweeping multiple angles or
  a nonzero angle.
"""

from __future__ import annotations

from itertools import product
from pathlib import Path
import math
import sys
import time
import warnings

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np
import pandas as pd

from piec.analysis.utilities import (
    create_measurement_filename,
    metadata_and_data_to_csv,
    standard_csv_to_metadata_and_data,
)
from piec.measurement.calibration import FieldCalibration
from piec.measurement.experiment import Experiment


class STFMR(Experiment):
    """Acquire ST-FMR lock-in X/Y vs magnetic field, angle, RF frequency, and power.

    The outer Cartesian grid is ``RF frequency × RF power × lock-in frequency ×
    sample angle``; magnetic field is the fastest-varying inner axis. Use
    singleton sequences for fixed-field RF sweeps, field-only sweeps, or
    angle-free scans (``stepper=None``).

    Parameters
    ----------
    field_controller : FieldController
        Required magnetic-field controller implementing ``set_field(field)`` and ``idn()``.
    lockin : Lockin
        Required lock-in amplifier implementing ``set_amplitude``,
        ``set_reference_frequency``, ``get_X_Y`` (or ``read_data``), and ``idn()``.
    rf_source : RFSource
        Required RF source implementing ``set_frequency(Hz)``, ``set_power(dBm)``,
        ``output(channel, on=bool)``, and ``idn()``.
    gaussmeter : Gaussmeter, optional
        Optional magnetic-field readout implementing ``get_field(channel=...)`` and ``idn()``.
    stepper : Stepper, optional
        Optional stepper motor implementing ``step(steps, direction)`` and ``idn()``.
        Required only when ``angles_deg`` contains more than one value or a nonzero angle.
    """

    mtype = "stfmr"
    COLUMNS = [
        "requested_field", "field", "angle_deg", "rf_frequency_hz",
        "rf_power_dbm", "lockin_frequency_hz", "X", "Y", "timestamp",
    ]

    def __init__(
        self,
        field_controller,
        lockin,
        rf_source,
        gaussmeter=None,
        stepper=None,
        *,
        fields=(0.0,),
        rf_frequencies_hz=(3e9,),
        rf_powers_dbm=(10.0,),
        lockin_frequencies_hz=(17.37,),
        angles_deg=(0.0,),
        field_unit="Oe",
        gaussmeter_channel=1,
        lockin_amplitude=0.4,
        lockin_sensitivity=None,
        measure_time=3.0,
        sample_interval=0.1,
        field_settle_s=1.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.5,
        angle_settle_s=1.0,
        field_tolerance=None,
        stability_timeout_s=30.0,
        rf_channel=1,
        motor_steps_per_180_deg=380.0,
        forward_direction=0,
        field_calibration=None,
        field_offset=0.0,
        save_dir="scratch",
        on_update=None,
    ):
        if field_controller is None:
            raise ValueError("STFMR requires a field_controller")
        if lockin is None:
            raise ValueError("STFMR requires a lockin")
        if rf_source is None:
            raise ValueError("STFMR requires an rf_source")

        self.field_controller = field_controller
        self.lockin = lockin
        self.rf_source = rf_source
        self.gaussmeter = gaussmeter
        self.stepper = stepper

        self._instruments = (
            ("field_controller", "lockin", "rf_source")
            + (("gaussmeter",) if gaussmeter is not None else ())
            + (("stepper",) if stepper is not None else ())
        )

        self.fields = self._axis(fields, "fields")
        self.rf_frequencies_hz = self._axis(rf_frequencies_hz, "rf_frequencies_hz")
        self.rf_powers_dbm = self._axis(rf_powers_dbm, "rf_powers_dbm")
        self.lockin_frequencies_hz = self._axis(lockin_frequencies_hz, "lockin_frequencies_hz")
        self.angles_deg = self._axis(angles_deg, "angles_deg")

        if min(self.rf_frequencies_hz) <= 0 or min(self.lockin_frequencies_hz) <= 0:
            raise ValueError("RF and lock-in frequencies must be positive Hz")
        if min(self.angles_deg) < -360 or max(self.angles_deg) > 360:
            raise ValueError("angles_deg must be within [-360, 360] degrees")
        if (len(self.angles_deg) > 1 or self.angles_deg[0] != 0.0) and stepper is None:
            raise ValueError("A stepper is required for nonzero or multi-angle sweeps")

        self.field_unit = str(field_unit)
        self.field_offset = float(field_offset)
        if not math.isfinite(self.field_offset):
            raise ValueError("field_offset must be finite")
        self._field_calibration = (
            field_calibration
            if isinstance(field_calibration, FieldCalibration)
            else (FieldCalibration(field_calibration) if field_calibration is not None else None)
        )
        self.field_calibration = (
            self._field_calibration.source
            if self._field_calibration is not None
            else (str(field_calibration) if isinstance(field_calibration, (str, Path)) else None)
        )
        self.field_source = (
            "measured"
            if gaussmeter is not None
            else ("calibrated" if self._field_calibration is not None else "setpoint")
        )
        self.gaussmeter_channel = gaussmeter_channel if gaussmeter is not None else None
        self.lockin_amplitude = float(lockin_amplitude)
        self.lockin_sensitivity = lockin_sensitivity
        self.measure_time = float(measure_time)
        self.sample_interval = float(sample_interval)
        self.field_settle_s = float(field_settle_s)
        self.rf_settle_s = float(rf_settle_s)
        self.lockin_settle_s = float(lockin_settle_s)
        self.angle_settle_s = float(angle_settle_s)
        self.field_tolerance = float(field_tolerance) if field_tolerance is not None else None
        self.stability_timeout_s = float(stability_timeout_s)
        self.rf_channel = int(rf_channel)
        self.motor_steps_per_180_deg = float(motor_steps_per_180_deg)
        self.forward_direction = int(forward_direction)

        for key in (
            "measure_time", "field_settle_s", "rf_settle_s", "lockin_settle_s", "angle_settle_s"
        ):
            val = getattr(self, key)
            if not math.isfinite(val) or val < 0:
                raise ValueError(f"{key} must be finite and nonnegative")
        if not math.isfinite(self.sample_interval) or self.sample_interval <= 0:
            raise ValueError("sample_interval must be positive and finite")
        if not math.isfinite(self.stability_timeout_s) or self.stability_timeout_s <= 0:
            raise ValueError("stability_timeout_s must be positive and finite")
        if not math.isfinite(self.lockin_amplitude) or self.lockin_amplitude < 0:
            raise ValueError("lockin_amplitude must be finite and nonnegative")
        if not math.isfinite(self.motor_steps_per_180_deg) or self.motor_steps_per_180_deg <= 0:
            raise ValueError("motor_steps_per_180_deg must be positive and finite")
        if self.forward_direction not in (0, 1):
            raise ValueError("forward_direction must be 0 or 1")
        if self.field_tolerance is not None:
            if gaussmeter is None:
                raise ValueError("field_tolerance requires a gaussmeter")
            if not math.isfinite(self.field_tolerance) or self.field_tolerance <= 0:
                raise ValueError("field_tolerance must be positive and finite")
        if gaussmeter is not None:
            channels = getattr(gaussmeter, "channel", None)
            if channels and self.gaussmeter_channel not in channels:
                raise ValueError(f"Unavailable gaussmeter channel: {self.gaussmeter_channel}")
        rf_channels = getattr(rf_source, "channel", None)
        if rf_channels and self.rf_channel not in rf_channels:
            raise ValueError(f"Unavailable RF source channel: {self.rf_channel}")

        commands = [self._command_for_field(f) for f in self.fields]
        self._check_axis_bounds(commands, getattr(field_controller, "field", None), "fields")
        self._check_axis_bounds(self.rf_frequencies_hz, getattr(rf_source, "frequency", None), "rf_frequencies_hz")
        self._check_axis_bounds(self.rf_powers_dbm, getattr(rf_source, "power", None), "rf_powers_dbm")

        self.abort_requested = False
        self.pause_requested = False
        self.status = "ready"
        self.field = self.fields[0]
        self.filename = None
        self.data = pd.DataFrame(columns=self.COLUMNS)

        self._instrument_idns = {}
        self._motor_offset_steps = 0
        self._last_plot_path = None
        self._active = False
        self._completed = False
        self._processed = False
        self._current_rf = None
        self._current_li = None
        self._on_update = on_update

        super().__init__(save_dir=str(save_dir))

    @staticmethod
    def _axis(values, name):
        """Coerce an input scan axis to a nonempty tuple of finite floats."""
        try:
            result = tuple(float(value) for value in values)
        except (ValueError, TypeError) as error:
            raise ValueError(f"{name} must be a sequence of numbers") from error
        if not result or not all(math.isfinite(value) for value in result):
            raise ValueError(f"{name} must contain at least one finite value")
        return result

    @staticmethod
    def _check_axis_bounds(values, limits, name):
        """Reject setpoints outside a driver's advertised finite ``(min, max)`` range."""
        if (
            isinstance(limits, (tuple, list))
            and len(limits) == 2
            and limits[0] is not None
            and limits[1] is not None
        ):
            lo, hi = float(limits[0]), float(limits[1])
            if math.isfinite(lo) and math.isfinite(hi):
                for val in values:
                    if val < lo or val > hi:
                        raise ValueError(
                            f"Requested {name} value {val:g} is outside instrument limits [{lo:g}, {hi:g}]"
                        )

    def _update_metadata(self):
        """Refresh metadata using cached instrument IDs without bus polling per point."""
        excluded = ("data", "metadata", "history", "abort_requested", "pause_requested")
        params = {
            key: value for key, value in self.__dict__.items()
            if not key.startswith("_")
            and not callable(value)
            and key not in excluded
            and key not in self._instruments
        }
        self.metadata = pd.DataFrame([params])
        self.metadata["mtype"] = self.mtype
        for name in self._instruments:
            if name not in self._instrument_idns:
                self._instrument_idns[name] = getattr(self, name).idn()
            self.metadata[name] = self._instrument_idns[name]
        self.metadata["motor_offset_steps"] = self._motor_offset_steps
        self.metadata["timestamp"] = time.time()
        self.metadata["processed"] = self._processed

    def initialize(self):
        """Query and cache instrument IDs once without resetting or energizing outputs."""
        for name in self._instruments:
            self._instrument_idns[name] = getattr(self, name).idn()

    def configure_rf_source(self):
        """Configure CW RF frequency and power without enabling RF output."""
        freq = self.rf_frequencies_hz[0]
        power = self.rf_powers_dbm[0]
        self.rf_source.set_frequency(freq)
        self.rf_source.set_power(power)
        self._current_rf = (freq, power)

    def configure_lockin(self):
        """Configure lock-in oscillator amplitude, frequency, and optional sensitivity."""
        self.lockin.set_amplitude(self.lockin_amplitude)
        self.lockin.set_reference_frequency(self.lockin_frequencies_hz[0])
        if self.lockin_sensitivity is not None:
            self.lockin.set_sensitivity(self.lockin_sensitivity)
        self._current_li = self.lockin_frequencies_hz[0]

    def request_stop(self):
        """Request an orderly stop and safe shutdown."""
        self.abort_requested = True
        self.pause_requested = False

    def request_pause(self):
        """Request acquisition to pause between wait slices / points."""
        self.pause_requested = True

    def request_resume(self):
        """Resume a paused acquisition."""
        self.pause_requested = False

    def _check_controls(self):
        while self.pause_requested and not self.abort_requested:
            time.sleep(0.05)
        return not self.abort_requested

    def _wait(self, seconds):
        """Sleep in short increments to honor pause and stop requests."""
        remaining = float(seconds)
        while remaining > 0:
            if not self._check_controls():
                return
            interval = min(0.05, remaining)
            t0 = time.monotonic()
            time.sleep(interval)
            remaining -= time.monotonic() - t0

    def _command_for_field(self, target_field):
        if self.gaussmeter is None and self._field_calibration is not None:
            return self._field_calibration.raw_from_sample(float(target_field) - self.field_offset)
        return float(target_field)

    def _read_gaussmeter(self):
        raw = float(self.gaussmeter.get_field(channel=self.gaussmeter_channel))
        if not math.isfinite(raw):
            raise ValueError("Gaussmeter reading is nonfinite")
        calibrated = (
            self._field_calibration.sample_from_raw(raw)
            if self._field_calibration is not None
            else raw
        )
        return calibrated + self.field_offset

    def set_field(self, field=None):
        """Command the field controller and return measured (or calibrated/setpoint) field."""
        target = self.field if field is None else float(field)
        command = self._command_for_field(target)
        self.field_controller.set_field(command)
        self.field = target
        self._wait(self.field_settle_s)
        if self.abort_requested:
            return target
        if self.gaussmeter is None:
            return target if self._field_calibration is not None else target + self.field_offset
        if self.field_tolerance is None:
            return self._read_gaussmeter()

        deadline = time.monotonic() + self.stability_timeout_s
        while True:
            if not self._check_controls():
                return target
            measured = self._read_gaussmeter()
            if abs(measured - target) <= self.field_tolerance:
                return measured
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Magnetic field did not converge within {self.field_tolerance} "
                    f"{self.field_unit} of {target} {self.field_unit}"
                )
            self._wait(max(0.05, min(0.2, self.sample_interval)))

    def _move_to_angle(self, angle):
        target_steps = int(round(float(angle) * self.motor_steps_per_180_deg / 180.0))
        delta = target_steps - self._motor_offset_steps
        if delta:
            if self.stepper is None:
                raise RuntimeError("An angle sweep requires a stepper")
            direction = self.forward_direction if delta > 0 else (1 - self.forward_direction)
            self.stepper.step(abs(delta), direction)
            self._motor_offset_steps = target_steps
            self._wait(self.angle_settle_s)

    def capture_data_point(self):
        """Average lock-in X and Y over ``measure_time`` seconds."""
        xs, ys = [], []
        start = time.monotonic()
        while True:
            if not self._check_controls():
                break
            x, y = self.lockin.get_X_Y()
            xs.append(float(x))
            ys.append(float(y))
            elapsed = time.monotonic() - start
            if elapsed >= self.measure_time:
                break
            self._wait(min(self.sample_interval, max(0.0, self.measure_time - elapsed)))
        if not xs:
            return None
        return float(np.mean(xs)), float(np.mean(ys))

    def save_data_point(self):
        """Persist metadata and recorded rows in the standard PIEC CSV layout."""
        self._update_metadata()
        metadata_and_data_to_csv(self.metadata, self.data, self.filename)

    def capture_data(self):
        """Run the configured Cartesian parameter grid, saving after each point."""
        for rf_frequency, power, li_frequency, angle in product(
            self.rf_frequencies_hz,
            self.rf_powers_dbm,
            self.lockin_frequencies_hz,
            self.angles_deg,
        ):
            if not self._check_controls():
                break
            if self._current_rf != (rf_frequency, power):
                self.rf_source.set_frequency(rf_frequency)
                self.rf_source.set_power(power)
                self._current_rf = (rf_frequency, power)
                self._wait(self.rf_settle_s)
            if self._current_li != li_frequency:
                self.lockin.set_reference_frequency(li_frequency)
                self._current_li = li_frequency
                self._wait(self.lockin_settle_s)
            target_steps = int(round(angle * self.motor_steps_per_180_deg / 180.0))
            if self._motor_offset_steps != target_steps:
                # Ramp magnetic field to zero and settle before rotating the sample.
                self.field_controller.set_field(0.0)
                self._wait(self.field_settle_s)
                if not self._check_controls():
                    break
                self._move_to_angle(angle)
            for requested_field in self.fields:
                if not self._check_controls():
                    break
                measured_field = self.set_field(requested_field)
                if self.abort_requested:
                    break
                xy = self.capture_data_point()
                if xy is None:
                    break
                row = {
                    "requested_field": requested_field,
                    "field": measured_field,
                    "angle_deg": angle,
                    "rf_frequency_hz": rf_frequency,
                    "rf_power_dbm": power,
                    "lockin_frequency_hz": li_frequency,
                    "X": xy[0],
                    "Y": xy[1],
                    "timestamp": time.time(),
                }
                self.data.loc[len(self.data)] = row
                self.save_data_point()
                if self._on_update is not None:
                    self._on_update(self.data.copy())
            if self.abort_requested:
                break

    def analyze(self):
        """Plot captured X/Y traces off the TkAgg main thread and save a PNG next to the CSV.

        Returns
        -------
        str or None
            Path to the saved PNG, or ``None`` if no data rows exist.
        """
        if self.data is None or self.data.empty or not self.filename:
            return None
        varying = [
            column for column in (
                "field", "rf_frequency_hz", "rf_power_dbm", "lockin_frequency_hz", "angle_deg"
            )
            if self.data[column].nunique() > 1
        ]
        x_col = "field" if "field" in varying else (varying[0] if varying else "field")
        grouping = [
            col for col in (
                "rf_frequency_hz", "rf_power_dbm", "lockin_frequency_hz", "angle_deg", "field"
            )
            if col != x_col and self.data[col].nunique() > 1
        ]
        fig = Figure(figsize=(9, 7))
        FigureCanvasAgg(fig)
        axes = fig.subplots(2, 1, sharex=True)
        groups = [((), self.data)] if not grouping else list(self.data.groupby(grouping, sort=False))
        for key, group in groups[:20]:
            label = ", ".join(
                f"{k}={v:g}" for k, v in zip(grouping, key if isinstance(key, tuple) else (key,))
            )
            for ax, channel in zip(axes, ("X", "Y")):
                ax.plot(group[x_col], group[channel], "o-", markersize=3, label=label if label else None)
                ax.set_ylabel(f"Lock-in {channel} (V)")
                ax.grid(alpha=0.3)
        xlabel = (
            f"{x_col} ({self.field_unit})"
            if x_col in ("field", "requested_field")
            else f"{x_col} ({'Hz' if 'frequency' in x_col else 'dBm' if x_col == 'rf_power_dbm' else 'deg'})"
        )
        axes[1].set_xlabel(xlabel)
        if len(groups) > 1:
            axes[0].legend(fontsize=7, ncol=2)
        axes[0].set_title(
            f"ST-FMR (first 20 of {len(groups)} traces)" if len(groups) > 20 else "ST-FMR"
        )
        fig.tight_layout()
        path = str(Path(self.filename).with_suffix(".png"))
        fig.savefig(path, dpi=170)
        self._last_plot_path = path
        self._processed = True
        self.save_data_point()
        return path

    def shut_off(self):
        """Attempt *both* field=0 and RF off; report failures after attempting both."""
        errors = []
        for description, operation in (
            ("Field controller zero", lambda: self.field_controller.set_field(0.0)),
            ("RF output off", lambda: self.rf_source.output(self.rf_channel, on=False)),
        ):
            try:
                operation()
            except Exception as exc:
                errors.append(f"{description}: {exc}")
        self._active = False
        if errors:
            raise RuntimeError("Safety shutdown failed: " + "; ".join(errors))

    def safe_close(self):
        """Safely disable energized outputs (does not reset motor position)."""
        self.shut_off()

    def run_experiment(self, configure_lockin=True):
        """Connect, configure, capture, save, analyze, and switch outputs off.

        Returns
        -------
        str
            PIEC-style CSV data path. A PNG is written next to the CSV when data exists.
        """
        self.abort_requested = False
        self.pause_requested = False
        self._completed = False
        self._processed = False
        self._last_plot_path = None
        self.status = "running"
        self.data = pd.DataFrame(columns=self.COLUMNS)
        self.filename = create_measurement_filename(
            self.save_dir,
            self.mtype,
            f"{len(self.fields)}field_{len(self.rf_frequencies_hz)}freq_{len(self.angles_deg)}angle",
        )
        try:
            self.initialize()
            self.configure_rf_source()
            if configure_lockin:
                self.configure_lockin()
            else:
                self._current_li = self.lockin_frequencies_hz[0]
            self._active = True
            self.rf_source.output(self.rf_channel, on=True)
            self._wait(self.rf_settle_s)
            if not self.abort_requested:
                self.capture_data()
            self._completed = not self.abort_requested
            self.status = "stopped" if self.abort_requested else "completed"
            if not self.data.empty:
                self.save_data_point()
        except BaseException:
            self.status = "failed"
            raise
        finally:
            had_exception = sys.exc_info()[0] is not None
            try:
                self.shut_off()
            except Exception as error:
                if had_exception:
                    warnings.warn(f"Shutdown also failed: {error}", RuntimeWarning)
                else:
                    self.status = "shutdown_failed"
                    raise
        self.analyze()
        self._update_history()
        return self.filename


def load_stfmr_data(filename):
    """Load a standard PIEC ST-FMR CSV as ``(metadata DataFrame, data DataFrame)``."""
    return standard_csv_to_metadata_and_data(filename)


__all__ = ["FieldCalibration", "STFMR", "load_stfmr_data"]
