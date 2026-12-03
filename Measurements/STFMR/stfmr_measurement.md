# ST-FMR Measurement Documentation

This document describes the spin-torque ferromagnetic resonance (ST-FMR) measurement in PIEC (`src/piec/measurement/stfmr.py`), the testing notebook (`Measurements/STFMR/STFMR_testing.ipynb`), and the GUI (`Measurements/STFMR/stfmr_GUI.py`).

## Overview

An ST-FMR experiment drives the sample with continuous-wave RF excitation and records lock-in X and Y voltage while sweeping magnetic field, RF frequency, RF power, lock-in reference frequency, and (optionally) sample angle. **No Lorentzian line-shape fitting is imposed during acquisition**; raw lock-in X and Y traces are saved in PIEC's standard CSV format and plotted to a PNG.

## Instrument-independent architecture

`STFMR` inherits directly from `Experiment` and takes PIEC's generic driver interfaces:

| Role | Parameter | Required | Examples / Adapters |
|---|---|---|---|
| Magnetic field source | `field_controller` | Yes | `FieldController`, `DaqFieldController`, `SourceAsFieldController`, `VirtualFieldController` |
| Lock-in amplifier | `lockin` | Yes | `SRS830`, `VirtualLockin` |
| CW RF generator | `rf_source` | Yes | Physical `RFSource` driver, `VirtualRFSource` |
| Field readout | `gaussmeter` | Optional | `Gaussmeter`, `DaqAsGaussmeter`, `VirtualGaussmeter` |
| Rotation stage | `stepper` | Optional | `Geos_Stepper`, `VirtualStepper` (required only when `angles_deg` has multiple values or a nonzero angle) |

### Measurement-level field calibration & offset

`STFMR` (like `MOKE`) accepts optional `field_calibration` and `field_offset` parameters directly on the measurement class (`piec.measurement.calibration.FieldCalibration`), so calibration works identically with any `FieldController` or `Gaussmeter` (not just DAQs):

- Standard PIEC calibration CSV format has two columns: `raw_field` and `sample_field` (also accepts a `pandas.DataFrame` or `(raw_fields, sample_fields)` tuple).
- **Without a gaussmeter:** `field_calibration` maps desired sample fields back to raw controller setpoints (`raw_from_sample`) and sets `field_source="calibrated"`.
- **With a gaussmeter:** `field_calibration` and/or `field_offset` convert the probe reading to true sample field (`sample_from_raw(raw) + field_offset`).

### Optional gaussmeter & field convergence

When `gaussmeter=None`, the recorded `field` column equals the calibrated (or offset-adjusted) setpoint. When a `gaussmeter` is provided (`field_source="measured"`), `STFMR` reads the probe field via `gaussmeter.get_field(...)`, applies any `field_calibration` + `field_offset`, and when `field_tolerance` is set, waits for convergence before averaging lock-in X/Y.

### Optional angle control (`stepper`)

Angle-free ST-FMR scans (field, RF frequency, RF power, and/or lock-in frequency sweeps) run with `stepper=None` and `angles_deg=(0.0,)`. When a `stepper` is provided and an angle step changes, `STFMR` ramps the magnetic field to `0.0` and waits `field_settle_s` before rotating the stage.

## Scan modes

All scans are expressed as a Cartesian grid over `rf_frequencies_hz × rf_powers_dbm × lockin_frequencies_hz × angles_deg`, with `fields` as the fastest-varying inner axis:

- **Field sweep**: multiple `fields`, fixed RF frequency/power, `stepper=None`.
- **RF frequency / power sweep**: fixed field, multiple `rf_frequencies_hz` or `rf_powers_dbm`.
- **Angle-dependent field sweep**: multiple `fields` and `angles_deg` with `stepper` provided.
- **Combined sweep**: any combination of the above axes in one run.

## GUI usage

Run from the repository root:

```bash
python Measurements/STFMR/stfmr_GUI.py
```

- All instrument selectors default to `VIRTUAL`.
- Field controller and optional gaussmeter also support **Shared DAQ channel** (`DAQ emulator`) and **Current or voltage source** (`Source emulator`) configured under **CONNECTION SETUP...**.
- Optional **Field calibration CSV** (`raw_field,sample_field`) and **Field offset** in the measurement inputs apply to any field controller or gaussmeter.
- Optional **Use gaussmeter** and **Use angle control (stepper)** checkboxes control whether those instruments are connected; **Configure lock-in** controls whether `configure_lockin()` runs before acquisition.
- Sweep inputs (`RF frequencies`, `RF powers`, `Lock-in frequencies`, `Relative angles`, and `Custom fields`) accept comma-separated values and `start:stop:step` ranges (for example, `2.0:7.5:0.25` or `700:0:-50, -700:0:50`).

## Output files and safety

`create_measurement_filename` generates indexed `stfmr_*.csv` files with columns:

`requested_field`, `field`, `angle_deg`, `rf_frequency_hz`, `rf_power_dbm`, `lockin_frequency_hz`, `X`, `Y`, `timestamp`.

`STFMR` saves incrementally after each point, caches instrument `.idn()` strings once in `initialize()`, renders the summary PNG off the TkAgg main thread using `FigureCanvasAgg`, and attempts both `field_controller.set_field(0.0)` and `rf_source.output(rf_channel, on=False)` in a `finally` block even on abort or error.
