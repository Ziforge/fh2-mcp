"""FH-2 engine: thread-safe MIDI wrapper + SysEx commands + cached state."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import rtmidi

from protocol import (
    CV_OUTPUT_CCS,
    DEVICE_ID,
    LFO_CC_MAP,
    MANUFACTURER_ID,
    PANEL_EVENTS,
    get_lfo_cc,
    msg_display_message,
    msg_install_config,
    msg_install_kbm,
    msg_install_scala,
    msg_panel_event,
    msg_request_clock_info,
    msg_request_config,
    msg_request_config_name,
    msg_request_display,
    msg_request_firmware,
    msg_request_param_name,
    msg_request_param_value,
    msg_request_preset,
    msg_request_preset_name,
    msg_save_preset,
    msg_take_screenshot,
    msg_text_entry,
    parse_clock_info,
    parse_config_dump,
    parse_display_response,
    parse_firmware_response,
    parse_name_response,
    parse_preset_dump,
    parse_screenshot_response,
)


@dataclass
class MidiMessage:
    """Parsed MIDI message with timestamp."""

    raw: list[int]
    timestamp: float
    type: str = ""
    channel: int | None = None
    description: str = ""

    def __post_init__(self) -> None:
        if not self.type:
            self.type, self.channel, self.description = _parse_message(self.raw)


def _parse_message(data: list[int]) -> tuple[str, int | None, str]:
    """Parse raw MIDI bytes into type, channel, description."""
    if not data:
        return "unknown", None, "empty"

    status = data[0]

    # System messages
    if status == 0xFA:
        return "start", None, "Start"
    if status == 0xFB:
        return "continue", None, "Continue"
    if status == 0xFC:
        return "stop", None, "Stop"
    if status == 0xF8:
        return "clock", None, "Clock"
    if status == 0xFE:
        return "active_sense", None, "Active Sensing"
    if status == 0xF0:
        return "sysex", None, f"SysEx ({len(data)} bytes)"

    # Channel messages
    msg_type = status & 0xF0
    ch = (status & 0x0F) + 1

    if msg_type == 0x90 and len(data) >= 3:
        vel = data[2]
        if vel == 0:
            return "note_off", ch, f"Note Off ch{ch} note={data[1]}"
        return "note_on", ch, f"Note On ch{ch} note={data[1]} vel={vel}"
    if msg_type == 0x80 and len(data) >= 3:
        return "note_off", ch, f"Note Off ch{ch} note={data[1]} vel={data[2]}"
    if msg_type == 0xB0 and len(data) >= 3:
        return "cc", ch, f"CC ch{ch} cc={data[1]} val={data[2]}"
    if msg_type == 0xC0 and len(data) >= 2:
        return "program_change", ch, f"PC ch{ch} prog={data[1]}"
    if msg_type == 0xE0 and len(data) >= 3:
        val = data[1] | (data[2] << 7)
        return "pitch_bend", ch, f"PitchBend ch{ch} val={val}"
    if msg_type == 0xD0 and len(data) >= 2:
        return "aftertouch", ch, f"Aftertouch ch{ch} val={data[1]}"
    if msg_type == 0xA0 and len(data) >= 3:
        return "poly_aftertouch", ch, f"PolyAT ch{ch} note={data[1]} val={data[2]}"

    return "unknown", None, f"Unknown 0x{status:02X}"


class FH2Engine:
    """Thread-safe FH-2 MIDI engine with SysEx command support."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._midi_out: rtmidi.MidiOut | None = None
        self._midi_in: rtmidi.MidiIn | None = None
        self._out_port_name: str = ""
        self._in_port_name: str = ""
        self._connected = False

        # Monitoring
        self._monitoring = False
        self._message_log: deque[MidiMessage] = deque(maxlen=1000)

        # SysEx accumulation
        self._sysex_buffer: list[list[int]] = []
        self._sysex_event = threading.Event()
        self._collecting_sysex = False

        # Cached state
        self._firmware_version: str | None = None
        self._display_cache: dict[str, Any] | None = None
        self._config_cache: dict[str, Any] | None = None
        self._preset_cache: dict[str, Any] | None = None
        self._config_name: str | None = None
        self._preset_name: str | None = None

    # -- Port Discovery --

    @staticmethod
    def list_output_ports() -> list[str]:
        tmp = rtmidi.MidiOut()
        try:
            return tmp.get_ports()
        finally:
            del tmp

    @staticmethod
    def list_input_ports() -> list[str]:
        tmp = rtmidi.MidiIn()
        try:
            return tmp.get_ports()
        finally:
            del tmp

    @staticmethod
    def _find_port(ports: list[str], query: str) -> int | None:
        """Find port index by case-insensitive substring match."""
        q = query.lower()
        for i, name in enumerate(ports):
            if q in name.lower():
                return i
        return None

    # -- Connection --

    def connect(
        self,
        output_port: str | int = "",
        input_port: str | int = "",
    ) -> str:
        """Connect to FH-2 MIDI ports. Accepts port name (substring) or index."""
        with self._lock:
            if self._connected:
                self._disconnect_locked()

            # Output
            self._midi_out = rtmidi.MidiOut()
            out_ports = self._midi_out.get_ports()

            if isinstance(output_port, int):
                out_idx = output_port
            elif output_port:
                out_idx = self._find_port(out_ports, output_port)
                if out_idx is None:
                    raise ValueError(
                        f"Output port '{output_port}' not found. "
                        f"Available: {out_ports}"
                    )
            else:
                # Auto-detect FH-2
                out_idx = self._find_port(out_ports, "FH-2")
                if out_idx is None:
                    raise ValueError(
                        f"FH-2 not found in output ports. Available: {out_ports}"
                    )

            self._midi_out.open_port(out_idx)
            self._out_port_name = out_ports[out_idx]

            # Input
            self._midi_in = rtmidi.MidiIn()
            self._midi_in.ignore_types(
                sysex=False, timing=False, active_sense=True
            )
            in_ports = self._midi_in.get_ports()

            if isinstance(input_port, int):
                in_idx = input_port
            elif input_port:
                in_idx = self._find_port(in_ports, input_port)
                if in_idx is None:
                    raise ValueError(
                        f"Input port '{input_port}' not found. "
                        f"Available: {in_ports}"
                    )
            else:
                # Match output query or auto-detect
                query = output_port if isinstance(output_port, str) and output_port else "FH-2"
                in_idx = self._find_port(in_ports, query)

            if in_idx is not None:
                self._midi_in.open_port(in_idx)
                self._in_port_name = in_ports[in_idx]
                self._midi_in.set_callback(self._input_callback)
            else:
                self._in_port_name = "(none)"

            self._connected = True
            return (
                f"Connected: out='{self._out_port_name}', "
                f"in='{self._in_port_name}'"
            )

    def _disconnect_locked(self) -> None:
        """Disconnect MIDI (must hold lock)."""
        self._monitoring = False
        if self._midi_out:
            self._midi_out.close_port()
            del self._midi_out
            self._midi_out = None
        if self._midi_in:
            self._midi_in.close_port()
            del self._midi_in
            self._midi_in = None
        self._connected = False
        self._out_port_name = ""
        self._in_port_name = ""

    def disconnect(self) -> str:
        """Disconnect from MIDI ports."""
        with self._lock:
            self._disconnect_locked()
        return "Disconnected"

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def port_info(self) -> str:
        if not self._connected:
            return "Not connected"
        return f"out='{self._out_port_name}', in='{self._in_port_name}'"

    # -- Input Callback --

    def _input_callback(
        self, event: tuple[list[int], float], data: Any = None
    ) -> None:
        message, delta = event

        if self._monitoring:
            msg = MidiMessage(raw=message, timestamp=time.time())
            self._message_log.append(msg)

        # SysEx collection
        if self._collecting_sysex and message and message[0] == 0xF0:
            self._sysex_buffer.append(message)
            self._sysex_event.set()

    # -- Send Helpers --

    def _send(self, message: list[int]) -> None:
        """Send raw MIDI message (thread-safe)."""
        with self._lock:
            if not self._connected or not self._midi_out:
                raise RuntimeError("Not connected to FH-2 MIDI")
            self._midi_out.send_message(message)

    def send_and_wait(
        self, message: list[int], timeout: float = 2.0
    ) -> list[int] | None:
        """Send a SysEx message and wait for a single response."""
        self._sysex_buffer.clear()
        self._sysex_event.clear()
        self._collecting_sysex = True
        self._send(message)
        got = self._sysex_event.wait(timeout=timeout)
        self._collecting_sysex = False
        if got and self._sysex_buffer:
            return self._sysex_buffer[0]
        return None

    def send_and_collect(
        self, message: list[int], timeout: float = 5.0, idle_timeout: float = 1.0
    ) -> list[list[int]]:
        """Send a SysEx and collect multiple responses (for config/preset dumps)."""
        self._sysex_buffer.clear()
        self._sysex_event.clear()
        self._collecting_sysex = True
        self._send(message)

        start = time.time()
        last_count = 0
        last_activity = time.time()

        while True:
            time.sleep(0.1)
            count = len(self._sysex_buffer)
            if count > last_count:
                last_count = count
                last_activity = time.time()

            if time.time() - start > timeout:
                break
            if count > 0 and time.time() - last_activity > idle_timeout:
                break

        self._collecting_sysex = False
        return list(self._sysex_buffer)

    # -- Channel Messages --

    @staticmethod
    def _validate_channel(channel: int) -> int:
        if not 1 <= channel <= 16:
            raise ValueError(f"Channel must be 1-16, got {channel}")
        return channel

    def send_note_on(self, channel: int, note: int, velocity: int = 100) -> None:
        self._validate_channel(channel)
        self._send([0x90 | (channel - 1), note & 0x7F, velocity & 0x7F])

    def send_note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        self._validate_channel(channel)
        self._send([0x80 | (channel - 1), note & 0x7F, velocity & 0x7F])

    def send_cc(self, channel: int, cc: int, value: int) -> None:
        self._validate_channel(channel)
        self._send([0xB0 | (channel - 1), cc & 0x7F, value & 0x7F])

    def send_program_change(self, channel: int, program: int) -> None:
        self._validate_channel(channel)
        self._send([0xC0 | (channel - 1), program & 0x7F])

    def send_pitch_bend(self, channel: int, value: int = 8192) -> None:
        self._validate_channel(channel)
        value = max(0, min(16383, value))
        lsb = value & 0x7F
        msb = (value >> 7) & 0x7F
        self._send([0xE0 | (channel - 1), lsb, msb])

    def send_aftertouch(self, channel: int, value: int) -> None:
        self._validate_channel(channel)
        self._send([0xD0 | (channel - 1), value & 0x7F])

    def send_poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        self._validate_channel(channel)
        self._send([0xA0 | (channel - 1), note & 0x7F, value & 0x7F])

    def send_bank_select(
        self, channel: int, bank_msb: int, bank_lsb: int | None = None
    ) -> None:
        self.send_cc(channel, 0, bank_msb)
        if bank_lsb is not None:
            self.send_cc(channel, 32, bank_lsb)

    # -- Safety --

    def all_notes_off(self, channel: int) -> None:
        self.send_cc(channel, 123, 0)

    def panic(self) -> None:
        """All Notes Off + Reset All Controllers + center pitch bend on all 16 channels + Stop."""
        for ch in range(1, 17):
            self.send_cc(ch, 123, 0)
            self.send_cc(ch, 121, 0)
            self.send_pitch_bend(ch, 8192)
        self._send([0xFC])

    # -- SysEx --

    def send_sysex(self, data: list[int]) -> None:
        """Send SysEx. Auto-frames with F0/F7 if not present."""
        if data[0] != 0xF0:
            data = [0xF0] + data
        if data[-1] != 0xF7:
            data = data + [0xF7]
        self._send(data)

    def send_raw(self, data: list[int]) -> None:
        self._send(data)

    def wait_for_sysex(self, timeout: float = 5.0) -> list[int] | None:
        """Wait for a single incoming SysEx message."""
        self._sysex_buffer.clear()
        self._sysex_event.clear()
        self._collecting_sysex = True
        got = self._sysex_event.wait(timeout=timeout)
        self._collecting_sysex = False
        if got and self._sysex_buffer:
            return self._sysex_buffer[0]
        return None

    # -- Monitor --

    def start_monitor(self) -> None:
        self._message_log.clear()
        self._monitoring = True

    def stop_monitor(self) -> None:
        self._monitoring = False

    @property
    def is_monitoring(self) -> bool:
        return self._monitoring

    @property
    def log_count(self) -> int:
        return len(self._message_log)

    def get_log(
        self, count: int = 50, type_filter: str | None = None
    ) -> list[MidiMessage]:
        msgs = list(self._message_log)
        if type_filter:
            f = type_filter.lower()
            msgs = [m for m in msgs if f in m.type]
        return msgs[-count:]

    # -- FH-2 SysEx Commands --

    def get_firmware_version(self) -> str:
        """Request firmware version from FH-2."""
        resp = self.send_and_wait(msg_request_firmware())
        if resp is None:
            return "No response (is FH-2 connected?)"
        version = parse_firmware_response(resp)
        self._firmware_version = version
        return version

    def get_display(self) -> dict[str, Any]:
        """Request and parse the 4-line OLED display."""
        resp = self.send_and_wait(msg_request_display())
        if resp is None:
            return {"error": "No response"}
        result = parse_display_response(resp)
        self._display_cache = result
        return result

    def get_screenshot(self) -> str:
        """Take a screenshot and return ASCII art."""
        resp = self.send_and_wait(msg_take_screenshot(), timeout=3.0)
        if resp is None:
            return "No response (is FH-2 connected?)"
        return parse_screenshot_response(resp)

    def display_message(self, text: str) -> None:
        """Show a text message on the FH-2 OLED."""
        self._send(msg_display_message(text))

    def panel_event(self, action: str) -> None:
        """Send a panel event by name."""
        code = PANEL_EVENTS.get(action.lower())
        if code is None:
            raise ValueError(
                f"Unknown panel action '{action}'. "
                f"Available: {sorted(PANEL_EVENTS.keys())}"
            )
        self._send(msg_panel_event(code))

    def get_config_name(self) -> str:
        """Request the current config name."""
        resp = self.send_and_wait(msg_request_config_name())
        if resp is None:
            return "(no response)"
        name = parse_name_response(resp)
        self._config_name = name
        return name

    def get_preset_name(self) -> str:
        """Request the current preset name."""
        resp = self.send_and_wait(msg_request_preset_name())
        if resp is None:
            return "(no response)"
        name = parse_name_response(resp)
        self._preset_name = name
        return name

    def get_clock_info(self) -> dict[str, Any]:
        """Request clock/tempo info."""
        resp = self.send_and_wait(msg_request_clock_info())
        if resp is None:
            return {"error": "No response"}
        return parse_clock_info(resp)

    def get_param_name(self) -> str:
        """Request the currently focused parameter name."""
        resp = self.send_and_wait(msg_request_param_name())
        if resp is None:
            return "(no response)"
        return parse_name_response(resp)

    def get_param_value(self) -> str:
        """Request the currently focused parameter value."""
        resp = self.send_and_wait(msg_request_param_value())
        if resp is None:
            return "(no response)"
        return parse_name_response(resp)

    def send_text_entry(self, text: str) -> None:
        """Send text for the FH-2 text entry mode."""
        self._send(msg_text_entry(text))

    def download_config(self) -> dict[str, Any]:
        """Request full config dump."""
        messages = self.send_and_collect(
            msg_request_config(), timeout=10.0, idle_timeout=2.0
        )
        config = parse_config_dump(messages)
        self._config_cache = config
        return config

    def download_preset(self) -> dict[str, Any]:
        """Request full preset dump."""
        messages = self.send_and_collect(
            msg_request_preset(), timeout=10.0, idle_timeout=2.0
        )
        preset = parse_preset_dump(messages)
        self._preset_cache = preset
        return preset

    def save_preset(self) -> None:
        """Save current preset to flash."""
        self._send(msg_save_preset())

    def upload_config(self, filepath: str) -> int:
        """Install config from a .syx file. Returns bytes sent."""
        path = Path(filepath)
        raw = path.read_bytes()
        data = list(raw)
        self._send(msg_install_config(data))
        return len(data)

    def install_scala(self, filepath: str) -> int:
        """Upload a Scala tuning file (.scl). Returns bytes sent."""
        path = Path(filepath)
        raw = path.read_bytes()
        data = [b & 0x7F for b in raw]
        self._send(msg_install_scala(data))
        return len(data)

    def install_kbm(self, filepath: str) -> int:
        """Upload a keyboard mapping file (.kbm). Returns bytes sent."""
        path = Path(filepath)
        raw = path.read_bytes()
        data = [b & 0x7F for b in raw]
        self._send(msg_install_kbm(data))
        return len(data)

    # -- CV Outputs via CC --

    def set_cv_output(self, output: int, value: int, channel: int = 1) -> None:
        """Set CV output 1-8 via CC 0-7."""
        if output < 1 or output > 8:
            raise ValueError(f"Output must be 1-8, got {output}")
        cc = CV_OUTPUT_CCS[output]
        self.send_cc(channel, cc, value & 0x7F)

    def set_all_cv(self, values: list[int], channel: int = 1) -> None:
        """Set all 8 CV outputs at once. values should have up to 8 entries."""
        for i, val in enumerate(values[:8], start=1):
            self.set_cv_output(i, val, channel)

    def zero_all_cv(self, channel: int = 1) -> None:
        """Reset all 8 CV outputs to 0."""
        for i in range(1, 9):
            self.set_cv_output(i, 0, channel)

    # -- LFO Control via CC --

    def set_lfo_param(
        self, lfo: int, param: str, value: int, channel: int = 1
    ) -> None:
        """Set a single LFO parameter via CC."""
        cc = get_lfo_cc(lfo, param)
        self.send_cc(channel, cc, value & 0x7F)

    def configure_lfo(
        self, lfo: int, params: dict[str, int], channel: int = 1
    ) -> None:
        """Set multiple LFO parameters at once."""
        for param, value in params.items():
            self.set_lfo_param(lfo, param, value, channel)

    def reset_lfo(self, lfo: int, channel: int = 1) -> None:
        """Zero all parameters for a given LFO."""
        if lfo < 1 or lfo > 8:
            raise ValueError(f"LFO must be 1-8, got {lfo}")
        mapping = LFO_CC_MAP[lfo]
        for cc in mapping.values():
            self.send_cc(channel, cc, 0)
