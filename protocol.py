"""FH-2 SysEx protocol: message builders, response parsers, CC maps, encoding."""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# SysEx Header
# ---------------------------------------------------------------------------

MANUFACTURER_ID = [0x00, 0x21, 0x27]  # Expert Sleepers
DEVICE_ID = 0x2F  # FH-2

SYSEX_HEADER = [0xF0] + MANUFACTURER_ID + [DEVICE_ID]


def sysex_msg(cmd: int, data: list[int] | None = None) -> list[int]:
    """Build a complete FH-2 SysEx message: F0 00 21 27 2F [cmd] [data] F7."""
    msg = SYSEX_HEADER + [cmd]
    if data:
        msg.extend(data)
    msg.append(0xF7)
    return msg


# ---------------------------------------------------------------------------
# 14-bit Safe Encoding (Expert Sleepers convention)
# ---------------------------------------------------------------------------

def sysex_safe_short(v: int) -> list[int]:
    """Encode a 14-bit value as 2 SysEx-safe bytes (Expert Sleepers convention)."""
    encoded = (v & 0x7F) | ((v << 1) & 0x7F00)
    return [encoded & 0x7F, (encoded >> 8) & 0x7F]


def decode_safe_short(lsb: int, msb: int) -> int:
    """Decode 2 SysEx-safe bytes back to a 14-bit value."""
    encoded = lsb | (msb << 8)
    return (encoded & 0x7F) | ((encoded >> 1) & 0x3F80)


# ---------------------------------------------------------------------------
# Command Constants — Host → Device
# ---------------------------------------------------------------------------

CMD_SCREENSHOT = 0x01        # Take screenshot (128x32 monochrome)
CMD_DISPLAY_MESSAGE = 0x02   # Display message on OLED
CMD_INSTALL_CONFIG = 0x10    # Install configuration (~4096 bytes)
CMD_INSTALL_SCALA = 0x11     # Install Scala tuning file (.scl)
CMD_INSTALL_KBM = 0x12       # Install keyboard mapping file (.kbm)
CMD_SAVE_PRESET = 0x19       # Save current preset to flash
CMD_REQUEST_CONFIG = 0x21    # Request configuration dump
CMD_REQUEST_FIRMWARE = 0x22  # Request firmware version
CMD_REQUEST_PRESET = 0x23    # Request preset dump
CMD_REQUEST_DISPLAY = 0x41   # Request full display (4 lines x 32 chars)
CMD_REQUEST_PARAM_NAME = 0x43  # Request parameter name
CMD_REQUEST_PARAM_VALUE = 0x44  # Request parameter value
CMD_TEXT_ENTRY = 0x47        # Text entry (send edited text)
CMD_PANEL_EVENT = 0x48       # Panel event (encoder/button)
CMD_REQUEST_CONFIG_NAME = 0x49  # Request config name
CMD_REQUEST_PRESET_NAME = 0x4A  # Request preset name
CMD_REQUEST_CLOCK_INFO = 0x4B   # Request clock info

# ---------------------------------------------------------------------------
# Response Constants — Device → Host
# ---------------------------------------------------------------------------

RESP_PRESET_DUMP = 0x13       # Preset dump response
RESP_SEQ_BANK_DUMP = 0x14     # Sequencer bank dump
RESP_DRUM_SEQ_DUMP = 0x16     # Drum sequencer bank dump
RESP_SCREENSHOT = 0x33        # Screenshot response
RESP_DISPLAY = 0x42           # Full display (4 lines + mode byte)
RESP_PARAM_NAME = 0x45        # Parameter name
RESP_PARAM_VALUE = 0x46       # Parameter value
RESP_CONFIG_NAME = 0x49       # Config name
RESP_PRESET_NAME = 0x4A       # Preset name
RESP_CLOCK_INFO = 0x4B        # Clock info

# ---------------------------------------------------------------------------
# Panel Event Codes (for CMD 0x48)
# ---------------------------------------------------------------------------

PANEL_ENCODER_PRESS = 0x01
PANEL_ENCODER_CW = 0x02
PANEL_ENCODER_CCW = 0x03
PANEL_LEFT_PRESS = 0x04
PANEL_LEFT_LONG_PRESS = 0x05

PANEL_EVENTS = {
    "encoder_press": PANEL_ENCODER_PRESS,
    "encoder_cw": PANEL_ENCODER_CW,
    "encoder_ccw": PANEL_ENCODER_CCW,
    "left_press": PANEL_LEFT_PRESS,
    "left_long_press": PANEL_LEFT_LONG_PRESS,
}


# ---------------------------------------------------------------------------
# Message Builders
# ---------------------------------------------------------------------------

def msg_request_firmware() -> list[int]:
    """Request firmware version."""
    return sysex_msg(CMD_REQUEST_FIRMWARE)


def msg_request_display() -> list[int]:
    """Request full 4-line OLED display text."""
    return sysex_msg(CMD_REQUEST_DISPLAY)


def msg_take_screenshot() -> list[int]:
    """Request a 128x32 monochrome screenshot."""
    return sysex_msg(CMD_SCREENSHOT)


def msg_display_message(text: str) -> list[int]:
    """Show a text message on the FH-2 OLED display."""
    data = [b & 0x7F for b in text.encode("ascii", errors="replace")]
    return sysex_msg(CMD_DISPLAY_MESSAGE, data)


def msg_panel_event(code: int) -> list[int]:
    """Send a panel event (encoder/button press)."""
    return sysex_msg(CMD_PANEL_EVENT, [code & 0x7F])


def msg_request_config() -> list[int]:
    """Request full configuration dump."""
    return sysex_msg(CMD_REQUEST_CONFIG)


def msg_request_preset() -> list[int]:
    """Request full preset dump."""
    return sysex_msg(CMD_REQUEST_PRESET)


def msg_save_preset() -> list[int]:
    """Save current preset to flash."""
    return sysex_msg(CMD_SAVE_PRESET)


def msg_request_config_name() -> list[int]:
    """Request current config name."""
    return sysex_msg(CMD_REQUEST_CONFIG_NAME)


def msg_request_preset_name() -> list[int]:
    """Request current preset name."""
    return sysex_msg(CMD_REQUEST_PRESET_NAME)


def msg_request_clock_info() -> list[int]:
    """Request clock/tempo info."""
    return sysex_msg(CMD_REQUEST_CLOCK_INFO)


def msg_request_param_name() -> list[int]:
    """Request the name of the currently focused parameter."""
    return sysex_msg(CMD_REQUEST_PARAM_NAME)


def msg_request_param_value() -> list[int]:
    """Request the value of the currently focused parameter."""
    return sysex_msg(CMD_REQUEST_PARAM_VALUE)


def msg_text_entry(text: str) -> list[int]:
    """Send edited text for text entry mode."""
    data = [b & 0x7F for b in text.encode("ascii", errors="replace")]
    return sysex_msg(CMD_TEXT_ENTRY, data)


def msg_install_config(data: list[int]) -> list[int]:
    """Install configuration data (raw bytes from .syx file)."""
    return sysex_msg(CMD_INSTALL_CONFIG, data)


def msg_install_scala(data: list[int]) -> list[int]:
    """Install Scala tuning file data."""
    return sysex_msg(CMD_INSTALL_SCALA, data)


def msg_install_kbm(data: list[int]) -> list[int]:
    """Install keyboard mapping file data."""
    return sysex_msg(CMD_INSTALL_KBM, data)


# ---------------------------------------------------------------------------
# Response Parsers
# ---------------------------------------------------------------------------

def _strip_sysex(data: list[int]) -> list[int]:
    """Strip SysEx header (F0 00 21 27 2F CMD) and trailing F7."""
    if len(data) > 7:
        return data[6:-1]
    return data


def parse_display_response(data: list[int]) -> dict[str, Any]:
    """Parse display response (RESP 0x42): 4 lines of text + mode byte.

    Response format: [header] [mode_byte] [line1...] [line2...] [line3...] [line4...] F7
    Each line is 32 characters. Mode byte indicates display mode.
    """
    payload = _strip_sysex(data)
    if not payload:
        return {"error": "Empty response"}

    mode = payload[0] if payload else 0
    text_bytes = payload[1:] if len(payload) > 1 else []

    lines = []
    for i in range(4):
        start = i * 32
        end = start + 32
        chunk = text_bytes[start:end] if start < len(text_bytes) else []
        line = "".join(chr(b) if 32 <= b < 127 else " " for b in chunk)
        lines.append(line.rstrip())

    return {
        "mode": mode,
        "lines": lines,
        "text": "\n".join(lines),
    }


def parse_screenshot_response(data: list[int]) -> str:
    """Parse screenshot response (RESP 0x33): 128x32 monochrome → ASCII art.

    The screenshot is 128x32 = 4096 pixels, packed as bits.
    Each byte in the payload holds 7 usable bits (SysEx safe).
    """
    payload = _strip_sysex(data)
    if not payload:
        return "(empty screenshot)"

    # Unpack 7-bit encoded bytes to raw bits
    bits: list[int] = []
    for byte in payload:
        for bit_pos in range(6, -1, -1):
            bits.append((byte >> bit_pos) & 1)

    width = 128
    height = 32
    total_pixels = width * height

    lines = []
    for y in range(height):
        row = ""
        for x in range(width):
            idx = y * width + x
            if idx < len(bits):
                row += "#" if bits[idx] else " "
            else:
                row += " "
        lines.append(row.rstrip())

    return "\n".join(lines)


def parse_name_response(data: list[int]) -> str:
    """Parse a name response (config name, preset name, param name/value)."""
    payload = _strip_sysex(data)
    if not payload:
        return "(empty)"
    return "".join(chr(b) if 32 <= b < 127 else "" for b in payload).strip()


def parse_clock_info(data: list[int]) -> dict[str, Any]:
    """Parse clock info response (RESP 0x4B)."""
    payload = _strip_sysex(data)
    if not payload:
        return {"error": "Empty response"}

    result: dict[str, Any] = {"raw_bytes": len(payload)}

    # Clock info format may include BPM and source info
    if len(payload) >= 2:
        bpm = decode_safe_short(payload[0], payload[1])
        result["bpm_raw"] = bpm
        result["bpm"] = bpm / 10.0  # typically stored as BPM * 10

    if len(payload) >= 3:
        result["clock_source"] = payload[2]

    return result


def parse_firmware_response(data: list[int]) -> str:
    """Parse firmware version response."""
    payload = _strip_sysex(data)
    if not payload:
        return "Unknown"
    # Firmware version as dotted numbers
    return ".".join(str(b) for b in payload[:4])


def parse_config_dump(messages: list[list[int]]) -> dict[str, Any]:
    """Parse config dump SysEx messages into a structured dict."""
    config: dict[str, Any] = {
        "raw_messages": len(messages),
        "parsed": False,
    }

    if not messages:
        return config

    payload = bytearray()
    for msg in messages:
        if len(msg) > 7:
            payload.extend(msg[6:-1])

    config["payload_bytes"] = len(payload)
    config["parsed"] = True

    return config


def parse_preset_dump(messages: list[list[int]]) -> dict[str, Any]:
    """Parse preset dump SysEx messages into a structured dict."""
    result: dict[str, Any] = {
        "raw_messages": len(messages),
        "parsed": False,
    }

    if not messages:
        return result

    payload = bytearray()
    for msg in messages:
        if len(msg) > 7:
            payload.extend(msg[6:-1])

    result["payload_bytes"] = len(payload)
    result["parsed"] = True

    return result


# ---------------------------------------------------------------------------
# LFO CC Mapping
# ---------------------------------------------------------------------------
# LFO 1: CC 10-19 + CC 90 (phase)
# LFO 2-8: offset by +10 per LFO, phase CC 91-97

LFO_PARAM_NAMES = [
    "level", "base", "mult", "speed",
    "sine", "square", "pulse_width", "triangle", "saw", "random",
]

# Build CC lookup: lfo_cc_map[lfo_num][param_name] = cc_number
LFO_CC_MAP: dict[int, dict[str, int]] = {}
for _lfo in range(1, 9):
    base_cc = 10 + (_lfo - 1) * 10
    mapping = {}
    for _i, _name in enumerate(LFO_PARAM_NAMES):
        mapping[_name] = base_cc + _i
    # Phase is on CC 90 + (lfo - 1)
    mapping["phase"] = 90 + (_lfo - 1)
    LFO_CC_MAP[_lfo] = mapping


def get_lfo_cc(lfo: int, param: str) -> int:
    """Get CC number for an LFO parameter.

    Args:
        lfo: LFO number 1-8.
        param: Parameter name (level, base, mult, speed, sine, square,
               pulse_width, triangle, saw, random, phase).

    Returns:
        CC number.

    Raises:
        ValueError: If lfo or param is invalid.
    """
    if lfo < 1 or lfo > 8:
        raise ValueError(f"LFO must be 1-8, got {lfo}")
    param_lower = param.lower().replace(" ", "_").replace("-", "_")
    mapping = LFO_CC_MAP.get(lfo)
    if mapping is None:
        raise ValueError(f"LFO {lfo} not found")
    cc = mapping.get(param_lower)
    if cc is None:
        raise ValueError(
            f"Unknown LFO param '{param}'. "
            f"Available: {sorted(mapping.keys())}"
        )
    return cc


# Direct CV output CC numbers: outputs 1-8 → CC 0-7
CV_OUTPUT_CCS = {i: i - 1 for i in range(1, 9)}  # {1: 0, 2: 1, ..., 8: 7}
