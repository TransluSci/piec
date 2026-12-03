"""
This is an outline for what the rf_source.py file should be like.

A rf source is defined as an instrument that has the typical features one expects a rf source to have
"""
import warnings

from ..instrument import Instrument, optional


class RFSource(Instrument):
    """
    All rf sources must be able to generate an RF signal.

    Instrument-management methods follow the shared contract in Instrument.
    """
    # Core capability attributes (required on all RF sources)
    channel = [1]
    frequency = (None, None)          # Carrier RF frequency in Hz
    power = (None, None)              # RF output power in dBm

    # Optional modulation, reference, and sweep capability attributes
    modulation_type = None            # e.g., ['AM', 'FM', 'PM', 'PULSE']
    modulation_source = None          # e.g., ['INT', 'EXT']
    modulation_coupling = None        # e.g., ['AC', 'DC']
    modulation_impedance = None       # e.g., [50, 600] in ohms
    am_depth = None                   # Internal AM depth in % (0 to 100)
    am_frequency = None               # Internal AM modulation rate in Hz
    am_sensitivity = None             # External AM sensitivity in %/V or dB/V
    fm_deviation = None               # Peak FM frequency deviation in Hz
    fm_frequency = None               # Internal FM modulation rate in Hz
    fm_sensitivity = None             # External FM sensitivity in Hz/V
    pm_deviation = None               # Peak phase modulation deviation in rad
    pm_sensitivity = None             # External phase modulation sensitivity in rad/V
    pulse_width = None                # Pulse width in seconds
    pulse_period = None               # Pulse period in seconds
    reference_source = None           # 10 MHz clock reference, e.g., ['INT', 'EXT']
    sweep_points = None               # Number of points in a frequency sweep
    sweep_mode = None                 # e.g., ['LIN', 'LOG']

    # --- Core RF Output Functions ---

    def set_frequency(self, frequency):
        """
        Sets the carrier frequency of the RF output.

        Args:
            frequency (float): Carrier RF frequency in Hz.
        """

    def set_power(self, power):
        """
        Sets the output power of the RF source.

        Args:
            power (float): RF output power in dBm.
        """

    def output(self, channel, on=True):
        """
        Turns the RF output on or off for the specified channel.

        Args:
            channel (int): Output channel index.
            on (bool): True to enable RF output, False to disable.
        """

    # --- General & External Modulation Controls ---

    @optional
    def set_modulation(self, modulation_type):
        """
        Sets the modulation type for the RF output.

        Args:
            modulation_type (str): Modulation type, e.g., 'AM', 'FM', 'PM', 'PULSE'.
        """

    @optional
    def enable_modulation(self, on=True):
        """
        Enables or disables modulation on the RF output.

        Args:
            on (bool): True to enable modulation, False to disable.
        """

    @optional
    def set_modulation_source(self, modulation_source):
        """
        Sets the modulation signal source (internal oscillator vs. external input).

        Args:
            modulation_source (str): Modulation source, e.g., 'INT' or 'EXT'.
        """

    @optional
    def set_modulation_coupling(self, modulation_coupling):
        """
        Sets the coupling mode of the external modulation input.

        Args:
            modulation_coupling (str): Coupling mode, e.g., 'AC' or 'DC'.
        """

    @optional
    def set_modulation_impedance(self, modulation_impedance):
        """
        Sets the input impedance for the external modulation input.

        Args:
            modulation_impedance (float or str): Input impedance in ohms (e.g., 50, 600)
                or model-specific impedance identifier.
        """

    def configure_modulation(
        self,
        modulation_type=None,
        modulation_source=None,
        modulation_coupling=None,
        modulation_impedance=None,
        on=None,
    ):
        """
        Configures shared modulation settings in a single call, invoking each
        corresponding setter only for arguments that are not None.

        Args:
            modulation_type (str, optional): Modulation type ('AM', 'FM', 'PM', 'PULSE').
            modulation_source (str, optional): Modulation source ('INT', 'EXT').
            modulation_coupling (str, optional): External input coupling ('AC', 'DC').
            modulation_impedance (float or str, optional): External input impedance (e.g., 50, 600).
            on (bool, optional): If provided, enables or disables modulation after setup.
        """
        if modulation_type is not None:
            self.set_modulation(modulation_type)
        if modulation_source is not None:
            self.set_modulation_source(modulation_source)
        if modulation_coupling is not None:
            self.set_modulation_coupling(modulation_coupling)
        if modulation_impedance is not None:
            self.set_modulation_impedance(modulation_impedance)
        if on is not None:
            self.enable_modulation(on=on)

    # --- AM Modulation ---

    @optional
    def set_am_depth(self, am_depth):
        """
        Sets the modulation depth for internal AM modulation.

        Args:
            am_depth (float): AM modulation depth in % (0 to 100).
        """

    @optional
    def set_am_frequency(self, am_frequency):
        """
        Sets the internal modulation frequency for AM modulation.

        Args:
            am_frequency (float): Internal AM rate in Hz.
        """

    @optional
    def set_am_sensitivity(self, am_sensitivity):
        """
        Sets the external AM modulation sensitivity.

        Args:
            am_sensitivity (float): External AM sensitivity in %/V (linear AM)
                or dB/V (log AM), depending on the instrument mode.
        """

    def configure_am(self, am_depth=None, am_frequency=None, am_sensitivity=None):
        """
        Configures AM modulation parameters, calling each setter only when provided.

        Args:
            am_depth (float, optional): Internal AM depth in % (0 to 100).
            am_frequency (float, optional): Internal AM rate in Hz.
            am_sensitivity (float, optional): External AM sensitivity in %/V or dB/V.
        """
        if am_depth is not None:
            self.set_am_depth(am_depth)
        if am_frequency is not None:
            self.set_am_frequency(am_frequency)
        if am_sensitivity is not None:
            self.set_am_sensitivity(am_sensitivity)

    # --- FM Modulation ---

    @optional
    def set_fm_deviation(self, fm_deviation):
        """
        Sets the peak frequency deviation for FM modulation.

        Args:
            fm_deviation (float): Peak FM deviation in Hz.
        """

    @optional
    def set_fm_frequency(self, fm_frequency):
        """
        Sets the internal modulation frequency for FM modulation.

        Args:
            fm_frequency (float): Internal FM rate in Hz.
        """

    @optional
    def set_fm_sensitivity(self, fm_sensitivity):
        """
        Sets the external FM modulation sensitivity.

        Args:
            fm_sensitivity (float): External FM sensitivity in Hz/V.
        """

    def configure_fm(self, fm_deviation=None, fm_frequency=None, fm_sensitivity=None):
        """
        Configures FM modulation parameters, calling each setter only when provided.

        Args:
            fm_deviation (float, optional): Peak FM deviation in Hz.
            fm_frequency (float, optional): Internal FM rate in Hz.
            fm_sensitivity (float, optional): External FM sensitivity in Hz/V.
        """
        if fm_deviation is not None:
            self.set_fm_deviation(fm_deviation)
        if fm_frequency is not None:
            self.set_fm_frequency(fm_frequency)
        if fm_sensitivity is not None:
            self.set_fm_sensitivity(fm_sensitivity)

    # --- PM (Phase Modulation) ---

    @optional
    def set_pm_deviation(self, pm_deviation):
        """
        Sets the peak phase deviation for phase modulation (PM).

        Args:
            pm_deviation (float): Peak phase deviation in radians.
        """

    @optional
    def set_pm_sensitivity(self, pm_sensitivity):
        """
        Sets the external phase modulation (PM) sensitivity.

        Args:
            pm_sensitivity (float): External phase sensitivity in rad/V.
        """

    def configure_pm(self, pm_deviation=None, pm_sensitivity=None):
        """
        Configures PM modulation parameters, calling each setter only when provided.

        Args:
            pm_deviation (float, optional): Peak phase deviation in radians.
            pm_sensitivity (float, optional): External PM sensitivity in rad/V.
        """
        if pm_deviation is not None:
            self.set_pm_deviation(pm_deviation)
        if pm_sensitivity is not None:
            self.set_pm_sensitivity(pm_sensitivity)

    # --- Pulse Modulation ---

    @optional
    def set_pulse_width(self, pulse_width):
        """
        Sets the pulse width for pulse modulation.

        Args:
            pulse_width (float): Pulse width in seconds.
        """

    @optional
    def set_pulse_period(self, pulse_period):
        """
        Sets the pulse period for pulse modulation.

        Args:
            pulse_period (float): Pulse repetition period in seconds.
        """

    def configure_pulse(self, pulse_width=None, pulse_period=None):
        """
        Configures pulse modulation parameters, calling each setter only when provided.

        Args:
            pulse_width (float, optional): Pulse width in seconds.
            pulse_period (float, optional): Pulse repetition period in seconds.
        """
        if pulse_width is not None:
            self.set_pulse_width(pulse_width)
        if pulse_period is not None:
            self.set_pulse_period(pulse_period)

    # --- Frequency Reference Control ---

    @optional
    def set_reference_source(self, reference_source):
        """
        Sets the frequency reference clock source (e.g., 10 MHz reference).

        Args:
            reference_source (str): Reference source, e.g., 'INT' or 'EXT'.
        """

    # --- Basic Sweep Functions ---

    @optional
    def set_sweep_start_frequency(self, frequency):
        """
        Sets the start frequency for a frequency sweep.

        Args:
            frequency (float): Sweep start frequency in Hz.
        """

    @optional
    def set_sweep_stop_frequency(self, frequency):
        """
        Sets the stop frequency for a frequency sweep.

        Args:
            frequency (float): Sweep stop frequency in Hz.
        """

    @optional
    def set_sweep_points(self, sweep_points):
        """
        Sets the number of points for a frequency sweep.

        Args:
            sweep_points (int): Number of sweep points.
        """

    @optional
    def output_sweep(self, on=True):
        """
        Turns the frequency sweep on or off.

        Args:
            on (bool): True to enable sweep output, False to disable.
        """

    @optional
    def set_sweep_mode(self, sweep_mode):
        """
        Sets the sweep mode.

        Args:
            sweep_mode (str): Sweep spacing mode, e.g., 'LIN' or 'LOG'.
        """

def __getattr__(name):
    """Provide the historical class name with a deprecation warning."""
    if name == "RF_source":
        warnings.warn(
            "RF_source is deprecated; use RFSource instead. The legacy name "
            "will remain supported through PIEC version 1.5.",
            DeprecationWarning,
            stacklevel=2,
        )
        return RFSource
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
