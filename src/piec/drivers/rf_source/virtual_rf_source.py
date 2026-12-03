"""
Virtual RF Source class for testing and simulation.
This module provides a software simulation of an RF Source device for development
and testing without physical hardware.
"""
from .rf_source import RFSource
from ..virtual_instrument import VirtualInstrument


class VirtualRFSource(VirtualInstrument, RFSource):
    """
    Virtual version of an RF Source device for simulation/testing.
    Stores state internally but produces no physical output.
    """

    def __init__(self, address='VIRTUAL', **kwargs):
        """
        Initialize virtual RF source with default settings.

        Args:
            address (str): Virtual address (default: 'VIRTUAL').
            **kwargs: Additional arguments passed to parent classes.
        """
        super().__init__(address=address, **kwargs)

        # Internal state tracker
        self.state = {
            'frequency': 1e9,           # 1 GHz default
            'power': -20.0,             # -20 dBm default
            'output_on': {ch: False for ch in self.channel},
            
            # Modulation state
            'modulation_type': 'AM',
            'modulation_enabled': False,
            'modulation_source': 'INT',
            'modulation_coupling': 'AC',
            'modulation_impedance': 50,
            'am_depth': 50.0,           # 50%
            'am_frequency': 1000.0,     # 1 kHz
            'am_sensitivity': 50.0,     # 50 %/V
            'fm_deviation': 10000.0,    # 10 kHz
            'fm_frequency': 1000.0,     # 1 kHz
            'fm_sensitivity': 10000.0,  # 10 kHz/V
            'pm_deviation': 1.0,        # 1 rad
            'pm_sensitivity': 1.0,      # 1 rad/V
            'pulse_width': 1e-6,        # 1 us
            'pulse_period': 10e-6,      # 10 us
            
            # Reference/Sweep state
            'reference_source': 'INT',
            'sweep_start_freq': 1e6,
            'sweep_stop_freq': 1e9,
            'sweep_points': 1001,
            'sweep_output_on': False,
            'sweep_mode': 'LIN'
        }

    # --- SCPI-Equivalent Commands ---

    def idn(self):
        return "PIEC,Virtual_RF_Source,s/n_virtual,ver1.0"

    def reset(self):
        self.__init__()

    def error(self):
        return "No errors."

    def self_test(self):
        return "0"

    def operation_complete(self):
        return "1"

    def initialize(self):
        self.reset()

    # --- RF Source-Specific Methods ---

    # Core RF output functions
    def set_frequency(self, frequency):
        self.state['frequency'] = frequency

    def set_power(self, power):
        self.state['power'] = power

    def output(self, channel, on=True):
        self.state['output_on'][channel] = on

    # Basic modulation functions
    def set_modulation(self, modulation_type):
        self.state['modulation_type'] = modulation_type.upper()

    def enable_modulation(self, on=True):
        self.state['modulation_enabled'] = on

    def set_modulation_source(self, modulation_source):
        self.state['modulation_source'] = modulation_source.upper()

    def set_modulation_coupling(self, modulation_coupling):
        self.state['modulation_coupling'] = modulation_coupling.upper()

    def set_modulation_impedance(self, modulation_impedance):
        self.state['modulation_impedance'] = (
            modulation_impedance.upper()
            if isinstance(modulation_impedance, str)
            else modulation_impedance
        )

    # AM
    def set_am_depth(self, am_depth):
        self.state['am_depth'] = am_depth

    def set_am_frequency(self, am_frequency):
        self.state['am_frequency'] = am_frequency

    def set_am_sensitivity(self, am_sensitivity):
        self.state['am_sensitivity'] = am_sensitivity

    # FM
    def set_fm_deviation(self, fm_deviation):
        self.state['fm_deviation'] = fm_deviation

    def set_fm_frequency(self, fm_frequency):
        self.state['fm_frequency'] = fm_frequency

    def set_fm_sensitivity(self, fm_sensitivity):
        self.state['fm_sensitivity'] = fm_sensitivity

    # PM (Phase Modulation)
    def set_pm_deviation(self, pm_deviation):
        self.state['pm_deviation'] = pm_deviation

    def set_pm_sensitivity(self, pm_sensitivity):
        self.state['pm_sensitivity'] = pm_sensitivity

    # Pulse
    def set_pulse_width(self, pulse_width):
        self.state['pulse_width'] = pulse_width

    def set_pulse_period(self, pulse_period):
        self.state['pulse_period'] = pulse_period

    # Frequency reference control
    def set_reference_source(self, reference_source):
        self.state['reference_source'] = reference_source.upper()

    # Basic sweep functions
    def set_sweep_start_frequency(self, frequency):
        self.state['sweep_start_freq'] = frequency

    def set_sweep_stop_frequency(self, frequency):
        self.state['sweep_stop_freq'] = frequency

    def set_sweep_points(self, sweep_points):
        self.state['sweep_points'] = sweep_points

    def output_sweep(self, on=True):
        self.state['sweep_output_on'] = on

    def set_sweep_mode(self, sweep_mode):
        self.state['sweep_mode'] = sweep_mode.upper()
