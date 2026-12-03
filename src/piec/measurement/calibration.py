"""Instrument-agnostic CSV field calibration for measurement classes."""
from pathlib import Path

import numpy as np
import pandas as pd


class FieldCalibration:
    """Piecewise-linear calibration mapping between raw and sample magnetic fields."""

    def __init__(self, source, *, raw_column='raw_field', sample_column='sample_field'):
        self.raw_column = str(raw_column)
        self.sample_column = str(sample_column)
        if isinstance(source, (str, Path)):
            self.source = str(source)
            table = pd.read_csv(source)
        elif isinstance(source, pd.DataFrame):
            self.source = None
            table = source.copy()
        elif isinstance(source, (tuple, list)) and len(source) == 2:
            self.source = None
            table = pd.DataFrame({
                self.raw_column: list(source[0]),
                self.sample_column: list(source[1]),
            })
        else:
            raise TypeError('calibration source must be a CSV path, DataFrame, or (raw_fields, sample_fields) pair')

        required = [self.raw_column, self.sample_column]
        if not set(required).issubset(table.columns):
            raise ValueError(f'Calibration table must contain columns: {required}')
        table = table[required].dropna().apply(pd.to_numeric, errors='raise').sort_values(self.raw_column)
        self.raw_fields = table[self.raw_column].to_numpy(dtype=float)
        self.sample_fields = table[self.sample_column].to_numpy(dtype=float)
        if (len(self.raw_fields) < 2 or not np.isfinite(self.raw_fields).all()
                or not np.isfinite(self.sample_fields).all() or np.any(np.diff(self.raw_fields) <= 0)):
            raise ValueError('Calibration needs two or more unique, finite raw_field values')
        self.raw_range = (float(self.raw_fields[0]), float(self.raw_fields[-1]))
        self.sample_range = (float(np.min(self.sample_fields)), float(np.max(self.sample_fields)))

    @staticmethod
    def _interp(x, xp, fp, label):
        arr = np.asarray(x, dtype=float)
        scalar = arr.ndim == 0
        if not np.isfinite(arr).all() or np.any(arr < xp[0]) or np.any(arr > xp[-1]):
            raise ValueError(f'{label} {x} is outside calibrated interval [{xp[0]}, {xp[-1]}]')
        out = np.interp(arr, xp, fp)
        return float(out) if scalar else out

    def sample_from_raw(self, raw_field):
        """Convert raw commanded/probe field(s) to sample field(s), rejecting extrapolation."""
        return self._interp(raw_field, self.raw_fields, self.sample_fields, 'Raw field')

    def raw_from_sample(self, sample_field):
        """Convert desired sample field(s) to raw setpoint field(s), rejecting extrapolation."""
        order = np.argsort(self.sample_fields)
        samples = self.sample_fields[order]
        raws = self.raw_fields[order]
        if np.any(np.diff(samples) <= 0):
            raise ValueError('Calibration sample_fields must be strictly monotonic to invert sample to raw')
        return self._interp(sample_field, samples, raws, 'Sample field')
