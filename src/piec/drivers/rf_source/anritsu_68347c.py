"""
Driver for the Anritsu 68347C Synthesized Signal Generator using Native GPIB commands.
"""

import time

from .rf_source import RFSource


class Anritsu68347C(RFSource):
    """
    Driver for the Anritsu 68347C (0.01 - 20 GHz) Synthesized Signal Generator
    using the Anritsu Native GPIB Product-Specific command set (PN 10370-10286 Rev. F).

    Native GPIB is supported across the Anritsu 682XXB / 683XXB / 683XXC / MG369x
    family without requiring Option 19 (SCPI), and directly supports external
    modulation input impedance selection (50 ohm / 600 ohm). Connecting
    (:meth:`__init__`) automatically detects if an Option 19 unit is currently
    in SCPI mode and switches it to Native GPIB without erroring on units that
    lack Option 19.

    Notes:
        - Native GPIB does **not** accept scientific notation (e.g., ``1e9``);
          all numeric arguments are formatted as plain decimal values with units.
        - ``modulation_source`` supports ``'INT'``, ``'EXT'``, ``'EXT1'``, and
          ``'EXT2'`` (``'EXT'`` and ``'EXT1'`` select the front-panel input;
          ``'EXT2'`` selects the rear-panel input).
        - ``modulation_impedance`` supports ``50`` and ``600`` ohms for AM, FM,
          and PM (via ``AM5``/``AM6``, ``FM5``/``FM6``, and ``PH5``/``PH6``).
        - External modulation AC/DC coupling is not available on the 68347C and
          inherits ``@optional`` skip behavior; 10 MHz reference INT/EXT switching
          happens automatically in hardware (no software switch), so
          :meth:`set_reference_source` prints a notice and is a no-op.
        - Phase modulation (PM) commands require hardware Option 6.
        - Frequency sweep in Native GPIB mode uses linear step sweep (``'LIN'``).
    """

    # --- Metadata & Autodetect Identifier ---
    AUTODETECT_ID = "68347C"
    AI_STATUS = "generated"
    HARDWARE_TESTED = False  # Untested on physical hardware

    # --- Class Attributes from RFSource ---
    channel = [1]

    # Carrier frequency: 0.01 to 20.0 GHz standard (Option 22 extends down to 0.1 Hz)
    frequency = (10e6, 20e9)

    # Leveled RF output power spans all 68347C attenuator/high-power options:
    # Standard: -15 to +13 dBm | Opt 2A: -120 to +11 dBm | Opt 2F: -140 to +3 dBm | Opt 15B: up to +17 dBm
    power = (-140.0, 17.0)

    # Modulation capabilities (modulation_coupling and reference_source left None)
    modulation_type = ['AM', 'FM', 'PM', 'PULSE']
    modulation_source = ['INT', 'EXT', 'EXT1', 'EXT2']
    modulation_impedance = [50, 600]

    # Linear AM limits
    am_depth = (0.0, 100.0)
    am_frequency = (0.1, 1e6)
    am_sensitivity = (0.0, 100.0)

    # FM limits (Locked/Narrow: 10 kHz-20 MHz, Unlocked Wide: 100 kHz-100 MHz)
    fm_deviation = (10e3, 100e6)
    fm_frequency = (0.1, 1e6)
    fm_sensitivity = (-100e6, 100e6)

    # PM limits (requires Option 6; Narrow: 0.0025-5 rad, Wide: 0.25-500 rad)
    pm_deviation = (0.0025, 500.0)
    pm_sensitivity = (-500.0, 500.0)

    # Pulse limits (40 MHz clock: 25 ns / 250 ns min; 10 MHz clock: up to 1.6 s max)
    pulse_width = (25e-9, 1.6)
    pulse_period = (250e-9, 1.6)

    # Sweep capabilities (Native GPIB supports linear step sweep SSP)
    sweep_points = (2, 10001)
    sweep_mode = ['LIN']

    # --- Private Native GPIB Mnemonic Maps (leading underscore avoids auto-check scanning) ---
    _OFF_CMD = {
        'am': 'AM0',
        'fm': 'FM0',
        'pm': 'PH0',
        'pulse': 'P0',
    }
    _INT_ON_CMD = {
        'am': 'AM7',   # Internal Linear AM
        'fm': 'FM9',   # Internal Locked FM
        'pm': 'PH7',   # Internal Narrow PM
        'pulse': 'IP', # Internal Pulse
    }
    _EXT_ON_CMD = {
        'am': 'AM1',   # External Linear AM
        'fm': 'FML',   # External Locked FM
        'pm': 'PH1',   # External Narrow PM
        'pulse': 'XP', # External Pulse
    }
    _EXT_PORT_CMD = {
        'am': {'ext': 'AM3', 'ext1': 'AM3', 'ext2': 'AM4'},
        'fm': {'ext': 'FM3', 'ext1': 'FM3', 'ext2': 'FM4'},
        'pm': {'ext': 'PH3', 'ext1': 'PH3', 'ext2': 'PH4'},
        'pulse': {'ext': 'P3', 'ext1': 'P3', 'ext2': 'P4'},
    }
    _IMPEDANCE_CMD = {
        'am': {50: 'AM5', 600: 'AM6'},
        'fm': {50: 'FM5', 600: 'FM6'},
        'pm': {50: 'PH5', 600: 'PH6'},
    }

    # --- Private Formatting & State Helpers ---

    @staticmethod
    def _fmt(value, decimals=6):
        """Format a number in plain decimal (no scientific notation, Section 2-3)."""
        text = f"{float(value):.{decimals}f}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("", "-0") else text

    @classmethod
    def _fmt_freq(cls, freq_hz):
        """Format a frequency value with GH/MH/KH/HZ terminator (Table 2-2/2-4)."""
        if freq_hz >= 1e9:
            return f"{cls._fmt(freq_hz / 1e9, 9)} GH"
        if freq_hz >= 1e6:
            return f"{cls._fmt(freq_hz / 1e6, 6)} MH"
        if freq_hz >= 1e3:
            return f"{cls._fmt(freq_hz / 1e3, 3)} KH"
        return f"{cls._fmt(freq_hz, 3)} HZ"

    @classmethod
    def _fmt_fm_dev(cls, dev_hz):
        """Format FM deviation using only MH or KH terminators (Table 2-2 p. 2-10)."""
        if dev_hz >= 1e6:
            return f"{cls._fmt(dev_hz / 1e6, 6)} MH"
        return f"{cls._fmt(dev_hz / 1e3, 3)} KH"

    @classmethod
    def _fmt_fm_sens(cls, sens_hz_per_v):
        """Format FM sensitivity using only MV or KV terminators (Table 2-2 p. 2-10)."""
        if abs(sens_hz_per_v) >= 1e6:
            return f"{cls._fmt(sens_hz_per_v / 1e6, 6)} MV"
        return f"{cls._fmt(sens_hz_per_v / 1e3, 3)} KV"

    @classmethod
    def _fmt_time(cls, seconds):
        """Format time duration with SEC/MS/US/NS terminator (Table 2-2/2-4)."""
        if seconds >= 1.0:
            return f"{cls._fmt(seconds, 6)} SEC"
        if seconds >= 1e-3:
            return f"{cls._fmt(seconds * 1e3, 6)} MS"
        if seconds >= 1e-6:
            return f"{cls._fmt(seconds * 1e6, 6)} US"
        return f"{cls._fmt(seconds * 1e9, 3)} NS"

    def _active_mod_type(self):
        """Return the currently selected modulation mode, defaulting to ``'am'``."""
        return getattr(self, "_current_modulation_type", None) or "am"

    def _active_mod_source(self):
        """Return the currently selected modulation source, defaulting to ``'int'``."""
        return getattr(self, "_current_modulation_source", None) or "int"

    def _is_mod_enabled(self):
        """Return whether modulation output has been enabled via ``enable_modulation``."""
        return getattr(self, "_mod_enabled", False)

    def __init__(self, address, **kwargs):
        """Open the instrument and ensure it is in Native GPIB mode."""
        super().__init__(address, **kwargs)
        self._ensure_native_language()

    # --- Instrument Management Commands ---

    def idn(self):
        """Query the IEEE-488.2 identification string via ``*IDN?``."""
        return self.instrument.query("*IDN?").strip()

    def reset(self):
        """Reset via ``RST`` and force RF output off via ``RF0``."""
        self.instrument.write("RST")
        # Default reset state (RO0) leaves RF ON; force RF OFF per PIEC safety contract.
        self.instrument.write("RF0")
        self._initialize_state()
        self._mod_enabled = False

    def clear(self):
        """Clear all GPIB status bytes via ``CSB``."""
        self.instrument.write("CSB")

    def error(self):
        """Query the last GPIB syntax error via ``OSE``."""
        return self.instrument.query("OSE").strip()

    def wait(self):
        """No-op in Native GPIB mode (commands are processed sequentially)."""
        print("[Anritsu68347C] wait() is not needed in Native GPIB mode — no-op.")

    def self_test(self):
        """Run built-in self-test via ``TST`` (returns ``'P'`` or ``'F'``)."""
        has_timeout = hasattr(self.instrument, "timeout")
        original_timeout = self.instrument.timeout if has_timeout else None
        if has_timeout:
            self.instrument.timeout = 60000
        try:
            return self.instrument.query("TST").strip()
        finally:
            if has_timeout:
                self.instrument.timeout = original_timeout

    def operation_complete(self):
        """Native GPIB has no *OPC? sync query; warn and return ``'1'`` immediately."""
        print(
            "[Anritsu68347C] operation_complete() is not supported in Native GPIB mode — "
            "returning '1' immediately."
        )
        return "1"

    def _ensure_native_language(self):
        """
        Ensure the instrument is in Native GPIB mode before sending Native commands.

        Probes ``OI`` first with a short timeout so units already in Native mode
        (with or without Option 19) succeed immediately with zero SCPI traffic.
        Only if ``OI`` fails/times out does it check ``:SYSTem:LANGuage?`` and
        switch from SCPI to Native; any non-Option-19 error is safely ignored.
        """
        has_timeout = hasattr(self.instrument, "timeout")
        original_timeout = self.instrument.timeout if has_timeout else None
        if has_timeout:
            self.instrument.timeout = 500
        try:
            try:
                self.instrument.query("OI")
                return
            except Exception:
                pass

            try:
                lang = str(self.instrument.query(":SYSTem:LANGuage?"))
            except Exception:
                return

            if "SCPI" in lang.upper():
                self.instrument.write("*CLS")
                self.instrument.write(':SYSTem:LANGuage "NATIVE"')
                # Manual 10370-10375 p. 3-71: commands within 1 s of switching may be lost.
                time.sleep(1.2)
        finally:
            if has_timeout:
                self.instrument.timeout = original_timeout

    def initialize(self):
        """Reset to known defaults with RF off and clear status bytes."""
        self.reset()
        self.clear()

    # --- Core RF Output Functions ---

    def set_frequency(self, frequency):
        """Set the CW carrier frequency on ``CF1``."""
        self.instrument.write(f"CF1 {self._fmt_freq(frequency)}")

    def set_power(self, power):
        """Set the RF output power on ``L1`` in dBm."""
        self.instrument.write(f"L1 {self._fmt(power, 2)} DM")

    def output(self, channel, on=True):
        """Enable (``RF1``) or disable (``RF0``) the RF output."""
        self.instrument.write("RF1" if on else "RF0")

    # --- General Modulation Controls ---

    def set_modulation(self, modulation_type):
        """Select the active modulation mode ('AM', 'FM', 'PM', or 'PULSE')."""
        self._current_modulation_type = modulation_type

    def enable_modulation(self, on=True):
        """Enable or disable the active modulation mode using tracked source selection."""
        mod_type = self._active_mod_type()
        if on:
            self._mod_enabled = True
            src = self._active_mod_source()
            if src == "int":
                self.instrument.write(self._INT_ON_CMD[mod_type])
            else:
                self.instrument.write(self._EXT_PORT_CMD[mod_type][src])
                self.instrument.write(self._EXT_ON_CMD[mod_type])
        else:
            self._mod_enabled = False
            self.instrument.write(self._OFF_CMD[mod_type])

    def set_modulation_source(self, modulation_source):
        """Select internal vs. external ('EXT'/'EXT1' front, 'EXT2' rear) modulation source."""
        self._current_modulation_source = modulation_source
        mod_type = self._active_mod_type()
        if modulation_source in ("ext", "ext1", "ext2"):
            self.instrument.write(self._EXT_PORT_CMD[mod_type][modulation_source])
            if self._is_mod_enabled():
                self.instrument.write(self._EXT_ON_CMD[mod_type])
        else:
            if self._is_mod_enabled():
                self.instrument.write(self._INT_ON_CMD[mod_type])

    def set_modulation_impedance(self, modulation_impedance):
        """Set external modulation input impedance (50 or 600 ohm) for AM, FM, or PM."""
        mod_type = self._active_mod_type()
        if mod_type not in self._IMPEDANCE_CMD:
            raise ValueError(
                f"Modulation impedance is only configurable for AM, FM, or PM (active mode: {mod_type!r})."
            )
        cmd = self._IMPEDANCE_CMD[mod_type][int(modulation_impedance)]
        self.instrument.write(cmd)

    # --- AM Modulation ---

    def set_am_depth(self, am_depth):
        """Set internal Linear AM depth in percent via ``ADP1``."""
        self.instrument.write(f"ADP1 {self._fmt(am_depth, 2)} PCT")

    def set_am_frequency(self, am_frequency):
        """Set internal AM modulation rate via ``AMR``."""
        self.instrument.write(f"AMR {self._fmt_freq(am_frequency)}")

    def set_am_sensitivity(self, am_sensitivity):
        """Set external Linear AM sensitivity in %/V via ``AMS``."""
        self.instrument.write(f"AMS {self._fmt(am_sensitivity, 2)} PCV")

    # --- FM Modulation ---

    def set_fm_deviation(self, fm_deviation):
        """Set internal peak FM deviation via ``FDV``."""
        self.instrument.write(f"FDV {self._fmt_fm_dev(fm_deviation)}")

    def set_fm_frequency(self, fm_frequency):
        """Set internal FM modulation rate via ``FMR``."""
        self.instrument.write(f"FMR {self._fmt_freq(fm_frequency)}")

    def set_fm_sensitivity(self, fm_sensitivity):
        """Set external FM sensitivity via ``FMS``."""
        self.instrument.write(f"FMS {self._fmt_fm_sens(fm_sensitivity)}")

    # --- PM (Phase Modulation, Option 6) ---

    def set_pm_deviation(self, pm_deviation):
        """Set internal peak PM phase deviation in radians via ``PHD`` (Option 6)."""
        self.instrument.write(f"PHD {self._fmt(pm_deviation, 4)} RD")

    def set_pm_sensitivity(self, pm_sensitivity):
        """Set external PM sensitivity in rad/V via ``PHS`` (Option 6)."""
        self.instrument.write(f"PHS {self._fmt(pm_sensitivity, 4)} RV")

    # --- Pulse Modulation ---

    def set_pulse_width(self, pulse_width):
        """Set internal pulse width via ``W1``."""
        self.instrument.write(f"W1 {self._fmt_time(pulse_width)}")

    def set_pulse_period(self, pulse_period):
        """Set internal pulse repetition period via ``PER``."""
        self.instrument.write(f"PER {self._fmt_time(pulse_period)}")

    # --- Frequency Reference Control ---

    def set_reference_source(self, reference_source):
        """Inform caller that 10 MHz INT/EXT switching is automatic in hardware."""
        print(
            "[Anritsu68347C] set_reference_source() has no software switch — "
            "10 MHz INT/EXT switching is handled automatically in hardware via the "
            "rear-panel 10 MHz REF IN connector."
        )

    # --- Sweep Functions ---

    def set_sweep_start_frequency(self, frequency):
        """Set sweep start frequency ``F1``."""
        self.instrument.write(f"F1 {self._fmt_freq(frequency)}")

    def set_sweep_stop_frequency(self, frequency):
        """Set sweep stop frequency ``F2``."""
        self.instrument.write(f"F2 {self._fmt_freq(frequency)}")

    def set_sweep_points(self, sweep_points):
        """Set step sweep step count via ``SNS`` (points - 1 steps)."""
        steps = int(sweep_points) - 1
        self.instrument.write(f"SNS {steps} SPS")

    def set_sweep_mode(self, sweep_mode):
        """Select linear step sweep mode via ``SSP``."""
        self.instrument.write("SSP")

    def output_sweep(self, on=True):
        """Enable auto-triggered F1-F2 step sweep (``SSP AUT SF1``) or return to CW (``CF1``)."""
        if on:
            self.instrument.write("SSP")
            self.instrument.write("AUT")
            self.instrument.write("SF1")
        else:
            self.instrument.write("CF1")
