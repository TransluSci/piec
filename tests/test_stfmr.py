"""Unit and integration tests for FieldCalibration, DaqFieldController, STFMR, and STFMRApp."""

import importlib.util
from pathlib import Path
import sys
import threading

import numpy as np
import pandas as pd
import pytest

from piec.drivers.daq.usb231 import USB231
from piec.drivers.emulators import DaqAsDMM, DaqAsGaussmeter, DaqFieldController
from piec.drivers.field_controller.virtual_field_controller import VirtualFieldController
from piec.drivers.gaussmeter.virtual_gaussmeter import VirtualGaussmeter
from piec.drivers.lockin.virtual_lockin import VirtualLockin
from piec.drivers.rf_source.virtual_rf_source import VirtualRFSource
from piec.drivers.stepper_motor.virtual_stepper import VirtualStepper
from piec.drivers.virtual_instrument import VirtualInstrument
from piec.measurement.calibration import FieldCalibration
from piec.measurement.moke import MOKE
from piec.measurement.stfmr import STFMR, load_stfmr_data


def _load_stfmr_gui_module():
    gui_path = Path(__file__).resolve().parents[1] / "Measurements" / "STFMR" / "stfmr_GUI.py"
    spec = importlib.util.spec_from_file_location("stfmr_gui_test_mod", gui_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# FieldCalibration & DaqFieldController
# ---------------------------------------------------------------------------


def test_field_calibration_csv_sorting_inverse_and_bounds(tmp_path):
    csv_path = tmp_path / "cal.csv"
    pd.DataFrame({
        "raw_field": [500.0, -500.0, 0.0],
        "sample_field": [600.0, -400.0, 0.0],
    }).to_csv(csv_path, index=False)

    cal = FieldCalibration(csv_path)
    assert list(cal.raw_fields) == [-500.0, 0.0, 500.0]
    assert cal.raw_range == (-500.0, 500.0)
    assert cal.sample_range == (-400.0, 600.0)
    assert cal.sample_from_raw(250.0) == pytest.approx(300.0)
    assert cal.raw_from_sample(300.0) == pytest.approx(250.0)
    np.testing.assert_allclose(cal.sample_from_raw([-500.0, 0.0, 500.0]), [-400.0, 0.0, 600.0])
    np.testing.assert_allclose(cal.raw_from_sample([-400.0, 0.0, 600.0]), [-500.0, 0.0, 500.0])

    with pytest.raises(ValueError, match="outside calibrated interval"):
        cal.sample_from_raw(600.0)
    with pytest.raises(ValueError, match="outside calibrated interval"):
        cal.sample_from_raw(float("nan"))
    with pytest.raises(ValueError, match="outside calibrated interval"):
        cal.raw_from_sample(700.0)


def test_field_calibration_rejects_invalid_tables():
    with pytest.raises(ValueError, match="columns"):
        FieldCalibration(pd.DataFrame({"wrong": [0, 1], "sample_field": [0, 1]}))
    with pytest.raises(ValueError, match="two or more"):
        FieldCalibration(([0.0, 0.0], [0.0, 1.0]))
    non_monotonic = FieldCalibration(([-100.0, 0.0, 100.0], [100.0, 0.0, 100.0]))
    with pytest.raises(ValueError, match="monotonic"):
        non_monotonic.raw_from_sample(50.0)


def test_stfmr_measurement_calibration_and_offset(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    cal_csv = tmp_path / "stfmr_cal.csv"
    pd.DataFrame({
        "raw_field": [-5.0, 0.0, 5.0],
        "sample_field": [-400.0, 0.0, 600.0],
    }).to_csv(cal_csv, index=False)

    # 1) Without gaussmeter using DaqFieldController(USB231('VIRTUAL'), 0, gain=1.0)
    u231 = USB231("VIRTUAL")
    fc_daq = DaqFieldController(u231, ao_channel=0, gain=1.0)
    lockin, rf = VirtualLockin("VIRTUAL"), VirtualRFSource("VIRTUAL")
    exp_daq = STFMR(
        fc_daq, lockin, rf,
        fields=(300.0, -200.0),
        field_calibration=cal_csv,
        measure_time=0.0, field_settle_s=0.0, rf_settle_s=0.0, lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    assert exp_daq.field_source == "calibrated"
    csv_daq = exp_daq.run_experiment()
    _, df_daq = load_stfmr_data(csv_daq)
    assert list(df_daq["field"]) == [300.0, -200.0]

    # 2) Without gaussmeter using VirtualFieldController + field_calibration + field_offset
    fc_v = VirtualFieldController("VIRTUAL")
    commanded = []
    orig_set = fc_v.set_field
    monkeypatch.setattr(fc_v, "set_field", lambda v: (commanded.append(float(v)), orig_set(v))[1])
    exp_v = STFMR(
        fc_v, lockin, rf,
        fields=(310.0,),
        field_calibration=cal_csv,
        field_offset=10.0,
        measure_time=0.0, field_settle_s=0.0, rf_settle_s=0.0, lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    exp_v.run_experiment()
    # Target 310 - offset 10 = 300 sample -> raw 2.5
    assert commanded[0] == pytest.approx(2.5)

    # 3) With gaussmeter + field_calibration + field_offset
    gm = VirtualGaussmeter("VIRTUAL")
    monkeypatch.setattr(gm, "get_field", lambda channel=1: 2.5)
    exp_gm = STFMR(
        fc_v, lockin, rf, gaussmeter=gm,
        fields=(315.0,),
        field_calibration=cal_csv,
        field_offset=15.0,
        field_tolerance=1.0,
        measure_time=0.0, field_settle_s=0.0, rf_settle_s=0.0, lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    csv_gm = exp_gm.run_experiment()
    _, df_gm = load_stfmr_data(csv_gm)
    assert df_gm.loc[0, "field"] == pytest.approx(315.0)


def test_moke_with_measurement_calibration_and_offset(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    u231 = USB231("VIRTUAL")
    cal_csv = tmp_path / "moke_cal.csv"
    pd.DataFrame({
        "raw_field": [-500.0, 0.0, 500.0],
        "sample_field": [-400.0, 0.0, 600.0],
    }).to_csv(cal_csv, index=False)

    fc = DaqFieldController(u231, ao_channel=0, gain=100.0)
    dmm = DaqAsDMM(u231, ai_channel=2)

    # MOKE stepped without gaussmeter, calibrated + offset
    moke_stepped = MOKE(
        fc, dmm, field_min=-400.0, field_max=400.0,
        cycles=1, points_per_cycle=16, dwell_time=0.0, mode="stepped",
        field_calibration=cal_csv, field_offset=20.0, save_dir=tmp_path,
    )
    stepped_df = moke_stepped.run_experiment(save=True)
    assert moke_stepped.field_source == "calibrated"
    assert max(stepped_df["field (Oe)"]) == pytest.approx(500.0)
    assert min(stepped_df["field (Oe)"]) == pytest.approx(-300.0)

    # MOKE continuous without gaussmeter, calibrated + offset
    moke_cont = MOKE(
        fc, dmm, field_min=-400.0, field_max=400.0,
        cycles=1, points_per_cycle=16, cycle_period=0.05, sample_rate=1000,
        mode="continuous", field_calibration=cal_csv, field_offset=-10.0, save_dir=tmp_path,
    )
    cont_df = moke_cont.run_experiment(save=True)
    assert not cont_df.empty
    assert moke_cont.field_source == "calibrated"

    # MOKE stepped and continuous with gaussmeter + calibration + offset
    u231.state["ai_values"][0] = 2.5  # gain=100 -> raw=250 -> sample=300 -> +15 = 315
    gm = DaqAsGaussmeter(u231, ai_channel=0, gain=100.0, offset=0.0)
    moke_gm_stepped = MOKE(
        fc, dmm, gaussmeter=gm, field_min=-400.0, field_max=400.0,
        cycles=1, points_per_cycle=16, dwell_time=0.0, mode="stepped",
        field_calibration=cal_csv, field_offset=15.0, save_dir=tmp_path,
    )
    gm_stepped_df = moke_gm_stepped.run_experiment(save=False)
    assert moke_gm_stepped.field_source == "measured"
    assert set(gm_stepped_df["field (Oe)"]) == {315.0}

    # Continuous with gaussmeter + calibration + offset (mock AI scan channel 2 within cal range)
    monkeypatch.setattr(gm, "field_from_voltage", lambda v: np.full_like(v, 250.0, dtype=float))
    moke_gm_cont = MOKE(
        fc, dmm, gaussmeter=gm, field_min=-400.0, field_max=400.0,
        cycles=1, points_per_cycle=16, cycle_period=0.05, sample_rate=1000,
        mode="continuous", field_calibration=cal_csv, field_offset=15.0, save_dir=tmp_path,
    )
    gm_cont_df = moke_gm_cont.run_experiment(save=False)
    np.testing.assert_allclose(gm_cont_df["field (Oe)"].to_numpy(), 315.0)


# ---------------------------------------------------------------------------
# STFMR core behavior
# ---------------------------------------------------------------------------


def _make_virtual_instruments():
    return (
        VirtualFieldController("VIRTUAL"),
        VirtualLockin("VIRTUAL"),
        VirtualRFSource("VIRTUAL"),
    )


def test_stfmr_angle_free_pipeline_without_gaussmeter_or_stepper(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    fc, lockin, rf = _make_virtual_instruments()

    exp = STFMR(
        fc,
        lockin,
        rf,
        fields=(200.0, 0.0, -200.0),
        rf_frequencies_hz=(2e9, 3e9),
        rf_powers_dbm=(5.0,),
        lockin_frequencies_hz=(17.37,),
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    csv_path = exp.run_experiment()
    assert Path(csv_path).is_file()
    assert exp._last_plot_path is not None and Path(exp._last_plot_path).is_file()

    meta, data = load_stfmr_data(csv_path)
    assert meta.loc[0, "mtype"] == "stfmr"
    assert meta.loc[0, "field_source"] == "setpoint"
    assert bool(meta.loc[0, "processed"]) is True
    for forbidden in ("dmm", "calibrator", "voltage_callibration"):
        assert forbidden not in meta.columns

    assert len(data) == 6
    assert list(data["requested_field"]) == [200.0, 0.0, -200.0, 200.0, 0.0, -200.0]
    assert list(data["field"]) == list(data["requested_field"])
    assert rf.state["output_on"][1] is False
    assert len(exp.history) == 1


def test_stfmr_requires_stepper_for_nonzero_or_multi_angle(tmp_path):
    fc, lockin, rf = _make_virtual_instruments()
    with pytest.raises(ValueError, match="stepper"):
        STFMR(fc, lockin, rf, angles_deg=(45.0,), save_dir=tmp_path)
    with pytest.raises(ValueError, match="stepper"):
        STFMR(fc, lockin, rf, angles_deg=(0.0, 90.0), save_dir=tmp_path)


def test_stfmr_gaussmeter_tolerance_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    fc, lockin, rf = _make_virtual_instruments()
    gm = VirtualGaussmeter("VIRTUAL")

    exp = STFMR(
        fc,
        lockin,
        rf,
        gaussmeter=gm,
        fields=(100.0, 0.0),
        field_tolerance=5.0,
        stability_timeout_s=0.5,
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    csv_path = exp.run_experiment()
    meta, data = load_stfmr_data(csv_path)
    assert meta.loc[0, "field_source"] == "measured"
    assert list(data["field"]) == [100.0, 0.0]

    # Force mismatched gaussmeter readout to confirm TimeoutError
    monkeypatch.setattr(gm, "get_field", lambda channel=1: 9999.0)
    exp_bad = STFMR(
        fc,
        lockin,
        rf,
        gaussmeter=gm,
        fields=(100.0,),
        field_tolerance=1.0,
        stability_timeout_s=0.12,
        sample_interval=0.02,
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    with pytest.raises(TimeoutError):
        exp_bad.run_experiment()
    assert rf.state["output_on"][1] is False


def test_stfmr_angle_sweep_zeros_and_settles_field_before_stepping(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    fc, lockin, rf = _make_virtual_instruments()
    stepper = VirtualStepper("VIRTUAL")

    events = []
    orig_set_field = fc.set_field
    orig_step = stepper.step

    def tracked_set_field(val):
        events.append(("set_field", float(val)))
        return orig_set_field(val)

    def tracked_step(steps, direction):
        events.append(("step", int(steps), int(direction)))
        return orig_step(steps, direction)

    waits = []
    monkeypatch.setattr(fc, "set_field", tracked_set_field)
    monkeypatch.setattr(stepper, "step", tracked_step)

    exp = STFMR(
        fc,
        lockin,
        rf,
        stepper=stepper,
        fields=(150.0,),
        angles_deg=(0.0, 90.0, -45.0),
        motor_steps_per_180_deg=380.0,
        forward_direction=0,
        measure_time=0.0,
        field_settle_s=0.05,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        angle_settle_s=0.0,
        save_dir=tmp_path,
    )
    orig_wait = exp._wait

    def tracked_wait(seconds):
        if seconds > 0:
            events.append(("wait", round(float(seconds), 4)))
            waits.append(seconds)
        return orig_wait(0.0)

    monkeypatch.setattr(exp, "_wait", tracked_wait)
    csv_path = exp.run_experiment()
    _, data = load_stfmr_data(csv_path)
    assert len(data) == 3

    # Before first step (to 90 deg), field must be zeroed and field_settle_s waited
    first_step_idx = next(i for i, ev in enumerate(events) if ev[0] == "step")
    assert events[first_step_idx - 2] == ("set_field", 0.0)
    assert events[first_step_idx - 1] == ("wait", 0.05)


def test_stfmr_configure_lockin_false_and_mid_sweep_settle(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    fc, lockin, rf = _make_virtual_instruments()

    calls = []
    monkeypatch.setattr(lockin, "set_amplitude", lambda v: calls.append(("amp", v)))
    monkeypatch.setattr(lockin, "set_sensitivity", lambda v: calls.append(("sens", v)))
    monkeypatch.setattr(lockin, "set_reference_frequency", lambda v: calls.append(("freq", v)))

    # Single lock-in frequency with configure_lockin=False: must NOT touch lock-in settings
    exp = STFMR(
        fc,
        lockin,
        rf,
        fields=(10.0,),
        lockin_frequencies_hz=(17.37,),
        lockin_sensitivity="50uv",
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    exp.run_experiment(configure_lockin=False)
    assert calls == []

    # Multiple lock-in frequencies: waits lockin_settle_s when frequency changes
    waits = []
    exp2 = STFMR(
        fc,
        lockin,
        rf,
        fields=(10.0,),
        lockin_frequencies_hz=(17.37, 83.1),
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.25,
        save_dir=tmp_path,
    )
    monkeypatch.setattr(exp2, "_wait", lambda s: waits.append(s) if s > 0 else None)
    exp2.run_experiment(configure_lockin=True)
    assert ("freq", 83.1) in calls
    assert 0.25 in waits


def test_stfmr_caches_idn_and_resets_between_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    fc, lockin, rf = _make_virtual_instruments()

    idn_counts = {"fc": 0, "li": 0, "rf": 0}
    orig_fc, orig_li, orig_rf = fc.idn, lockin.idn, rf.idn
    monkeypatch.setattr(fc, "idn", lambda: (idn_counts.__setitem__("fc", idn_counts["fc"] + 1), orig_fc())[1])
    monkeypatch.setattr(lockin, "idn", lambda: (idn_counts.__setitem__("li", idn_counts["li"] + 1), orig_li())[1])
    monkeypatch.setattr(rf, "idn", lambda: (idn_counts.__setitem__("rf", idn_counts["rf"] + 1), orig_rf())[1])

    exp = STFMR(
        fc,
        lockin,
        rf,
        fields=np.linspace(0, 100, 10),
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    first_csv = exp.run_experiment()
    # 1 from __init__ + 1 from initialize() — never per data point (10 points)
    assert all(count == 2 for count in idn_counts.values())

    exp.abort_requested = True
    exp.pause_requested = True
    second_csv = exp.run_experiment()
    assert second_csv != first_csv
    assert len(exp.data) == 10
    assert len(exp.history) == 2


def test_stfmr_shutoff_attempts_both_on_failure_and_thread_safe_analyze(tmp_path, monkeypatch):
    monkeypatch.setattr(VirtualInstrument, "sample", None)
    fc, lockin, rf = _make_virtual_instruments()
    events = []

    def fail_field(val):
        events.append(("fc", val))
        if val == 0.0:
            raise OSError("field supply offline")

    def track_rf_out(ch, on=True):
        events.append(("rf", ch, on))

    monkeypatch.setattr(fc, "set_field", fail_field)
    monkeypatch.setattr(rf, "output", track_rf_out)

    exp = STFMR(
        fc,
        lockin,
        rf,
        fields=(10.0,),
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    with pytest.raises(RuntimeError, match="Safety shutdown failed"):
        exp.run_experiment()
    assert ("fc", 0.0) in events
    assert ("rf", 1, False) in events

    # Thread-safe analyze off main thread
    fc2, lockin2, rf2 = _make_virtual_instruments()
    exp2 = STFMR(
        fc2,
        lockin2,
        rf2,
        fields=(10.0, 20.0),
        measure_time=0.0,
        field_settle_s=0.0,
        rf_settle_s=0.0,
        lockin_settle_s=0.0,
        save_dir=tmp_path,
    )
    worker_errors = []

    def run_in_thread():
        try:
            exp2.run_experiment()
        except Exception as exc:
            worker_errors.append(exc)

    thread = threading.Thread(target=run_in_thread)
    thread.start()
    thread.join(timeout=10.0)
    assert not worker_errors
    assert exp2._last_plot_path is not None and Path(exp2._last_plot_path).is_file()


# ---------------------------------------------------------------------------
# GUI helpers & STFMRApp virtual run
# ---------------------------------------------------------------------------


def test_parse_sweep_syntax():
    gui = _load_stfmr_gui_module()
    assert gui._parse_sweep("3.0") == (3.0,)
    assert gui._parse_sweep("2.0, 2.5, 3.0") == (2.0, 2.5, 3.0)
    assert gui._parse_sweep("2.0:3.0:0.5") == pytest.approx((2.0, 2.5, 3.0))
    assert gui._parse_sweep("700:500:-100, -500:0:250") == pytest.approx((700.0, 600.0, 500.0, -500.0, -250.0, 0.0))

    with pytest.raises(ValueError):
        gui._parse_sweep("")
    with pytest.raises(ValueError):
        gui._parse_sweep("0:10:-1")
    with pytest.raises(ValueError):
        gui._parse_sweep("0:10:0")


def test_stfmr_gui_runs_virtual_without_and_with_stepper(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
        root.withdraw()
    except tk.TclError:
        pytest.skip("A desktop display is required for Tk GUI test")

    gui = _load_stfmr_gui_module()
    from piec.measurement.gui_utils import MeasurementApp, messagebox

    monkeypatch.setattr(MeasurementApp, "get_visa_resources", lambda self: [])
    monkeypatch.setattr(
        MeasurementApp, "get_settings_file_path",
        lambda self: str(tmp_path / "STFMRApp.json"),
    )
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    errors = []
    monkeypatch.setattr(messagebox, "showerror", lambda *a, **k: errors.append(a))

    stdout, stderr = sys.stdout, sys.stderr
    app = gui.STFMRApp(root)
    try:
        app.save_dir_entry.delete(0, tk.END)
        app.save_dir_entry.insert(0, str(tmp_path / "runs"))
        for key, val in {
            "fields_start": "100",
            "fields_stop": "0",
            "field_points": "3",
            "rf_frequencies_ghz": "2.0, 3.0",
            "rf_powers_dbm": "10",
            "lockin_frequencies_hz": "17.37",
            "angles_deg": "0:45:45",
            "measure_time": "0",
            "field_settle_s": "0",
            "rf_settle_s": "0",
            "lockin_settle_s": "0",
            "angle_settle_s": "0",
        }.items():
            app.dynamic_inputs[key].delete(0, tk.END)
            app.dynamic_inputs[key].insert(0, val)

        # 1) Angle-free run (use_stepper=False)
        app.use_stepper.set(False)
        app.run_measurement()
        app._worker.join(timeout=10.0)
        for _ in range(10):
            root.update()
            if app._worker is None:
                break

        assert not errors
        csv_files = sorted((tmp_path / "runs").glob("*.csv"))
        assert len(csv_files) == 1
        _, df1 = load_stfmr_data(csv_files[0])
        assert len(df1) == 6
        assert set(df1["angle_deg"]) == {0.0}

        # 2) Angle-sweep run (use_stepper=True)
        app.use_stepper.set(True)
        app.run_measurement()
        app._worker.join(timeout=10.0)
        for _ in range(10):
            root.update()
            if app._worker is None:
                break

        assert not errors
        csv_files = sorted((tmp_path / "runs").glob("*.csv"))
        assert len(csv_files) == 2
        _, df2 = load_stfmr_data(csv_files[1])
        assert len(df2) == 12
        assert set(df2["angle_deg"]) == {0.0, 45.0}
    finally:
        app.on_closing()
        sys.stdout, sys.stderr = stdout, stderr
