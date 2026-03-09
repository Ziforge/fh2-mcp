"""FH-2 MCP Server — control an Expert Sleepers FH-2 MIDI-to-CV module."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from mcp.server.fastmcp import Context, FastMCP

from config import FH2Config
from fh2_engine import FH2Engine
from protocol import LFO_CC_MAP, LFO_PARAM_NAMES, PANEL_EVENTS

# ---------------------------------------------------------------------------
# Lifespan: initialize engine + optional auto-connect
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(server: FastMCP) -> AsyncIterator[dict]:
    config = FH2Config.from_env()
    engine = FH2Engine()

    if config.auto_connect and config.output_port:
        try:
            result = engine.connect(
                output_port=config.output_port,
                input_port=config.input_port or config.output_port,
            )
            print(f"[fh2-mcp] Auto-connected: {result}")
        except Exception as e:
            print(f"[fh2-mcp] Auto-connect failed: {e}")

    yield {"engine": engine, "config": config}

    # Cleanup
    engine.disconnect()


mcp = FastMCP(
    "fh2-midi",
    instructions=(
        "Control an Expert Sleepers FH-2 MIDI-to-CV Eurorack module. "
        "Provides direct CV output control, LFO configuration, "
        "display/panel remote control, preset/config management, "
        "and standard MIDI messaging."
    ),
    lifespan=lifespan,
)


def _engine(ctx: Context) -> FH2Engine:
    return ctx.request_context.lifespan_context["engine"]


def _config(ctx: Context) -> FH2Config:
    return ctx.request_context.lifespan_context["config"]


def _require_connection(ctx: Context) -> FH2Engine:
    engine = _engine(ctx)
    if not engine.connected:
        raise ValueError("Not connected to FH-2. Use connect_fh2 first.")
    return engine


# ===================================================================
# 1. CONNECTION TOOLS (3)
# ===================================================================


@mcp.tool()
async def list_midi_ports(ctx: Context) -> str:
    """List all available MIDI input and output ports."""
    engine = _engine(ctx)
    loop = asyncio.get_event_loop()
    out_ports = await loop.run_in_executor(None, engine.list_output_ports)
    in_ports = await loop.run_in_executor(None, engine.list_input_ports)

    lines = ["=== Output Ports ==="]
    for i, p in enumerate(out_ports):
        lines.append(f"  [{i}] {p}")
    if not out_ports:
        lines.append("  (none)")

    lines.append("\n=== Input Ports ===")
    for i, p in enumerate(in_ports):
        lines.append(f"  [{i}] {p}")
    if not in_ports:
        lines.append("  (none)")

    return "\n".join(lines)


@mcp.tool()
async def connect_fh2(
    ctx: Context,
    output_port: str = "",
    input_port: str = "",
) -> str:
    """Connect to FH-2 MIDI ports. Auto-detects "FH-2" if no port specified.

    Args:
        output_port: Port name substring or index (e.g. "FH-2" or "0").
            If empty, uses FH2_OUTPUT_PORT from .env or auto-detects.
        input_port: Port name substring or index. If empty, matches output.
    """
    engine = _engine(ctx)
    config = _config(ctx)

    out = output_port or config.output_port
    inp = input_port or config.input_port or out

    # Try numeric index
    try:
        out = int(out)
    except (ValueError, TypeError):
        pass
    try:
        inp = int(inp)
    except (ValueError, TypeError):
        pass

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, lambda: engine.connect(output_port=out, input_port=inp)
    )
    return result


@mcp.tool()
async def disconnect_fh2(ctx: Context) -> str:
    """Disconnect from FH-2 MIDI ports."""
    engine = _engine(ctx)
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, engine.disconnect)


# ===================================================================
# 2. DISPLAY & PANEL TOOLS (5)
# ===================================================================


@mcp.tool()
async def read_display(ctx: Context) -> str:
    """Read the FH-2 4-line OLED display text (CMD 0x41 → 0x42).

    Returns the current display contents as 4 lines of text.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, engine.get_display)

    if "error" in result:
        return f"Error: {result['error']}"

    lines = ["=== FH-2 Display ==="]
    for i, line in enumerate(result.get("lines", [])):
        lines.append(f"  [{i}] {line}")
    lines.append(f"  Mode: {result.get('mode', '?')}")
    return "\n".join(lines)


@mcp.tool()
async def take_screenshot(ctx: Context) -> str:
    """Capture the FH-2 128x32 OLED display as ASCII art (CMD 0x01 → 0x33).

    Returns a text representation of the screen pixels.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, engine.get_screenshot)


@mcp.tool()
async def display_message(ctx: Context, text: str) -> str:
    """Show a text message on the FH-2 OLED display (CMD 0x02).

    Args:
        text: Text to display (ASCII only).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.display_message(text))
    return f"Displayed: {text!r}"


@mcp.tool()
async def panel_press(ctx: Context, action: str) -> str:
    """Send a virtual encoder/button event to navigate the FH-2 menu (CMD 0x48).

    Args:
        action: One of: encoder_press, encoder_cw, encoder_ccw,
                left_press, left_long_press.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.panel_event(action))
    return f"Panel event: {action}"


@mcp.tool()
async def navigate_menu(
    ctx: Context,
    actions: list[str],
    delay_ms: int = 200,
) -> str:
    """Send a sequence of panel events with delays, then return display text.

    Useful for menu navigation sequences like: turn encoder 3 times, press.

    Args:
        actions: List of panel actions (encoder_press, encoder_cw, encoder_ccw,
                 left_press, left_long_press).
        delay_ms: Delay between actions in milliseconds (default 200).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    for action in actions:
        await loop.run_in_executor(None, lambda a=action: engine.panel_event(a))
        await asyncio.sleep(delay_ms / 1000.0)

    # Small delay for display to update
    await asyncio.sleep(0.1)

    # Read display after navigation
    result = await loop.run_in_executor(None, engine.get_display)

    lines = [f"Sent {len(actions)} panel events"]
    if "error" not in result:
        lines.append("=== Display After ===")
        for i, line in enumerate(result.get("lines", [])):
            lines.append(f"  [{i}] {line}")
    else:
        lines.append(f"Display read error: {result['error']}")

    return "\n".join(lines)


# ===================================================================
# 3. DIRECT CV VIA CC (4)
# ===================================================================


@mcp.tool()
async def set_cv_output(
    ctx: Context,
    output: int,
    value: int,
    channel: int = 0,
) -> str:
    """Set a CV output (1-8) via MIDI CC 0-7.

    Args:
        output: CV output number 1-8.
        value: CC value 0-127 (maps to output voltage range).
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.set_cv_output(output, value, ch)
    )
    return f"CV output {output}: value={value} (CC {output - 1} on ch {ch})"


@mcp.tool()
async def set_cv_voltage(
    ctx: Context,
    output: int,
    voltage: float,
    range_min: float = -5.0,
    range_max: float = 5.0,
    channel: int = 0,
) -> str:
    """Set a CV output by target voltage, mapped from the output's voltage range.

    Args:
        output: CV output number 1-8.
        voltage: Target voltage.
        range_min: Minimum voltage of the output range (default -5V).
        range_max: Maximum voltage of the output range (default +5V).
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel

    # Map voltage to 0-127
    t = (voltage - range_min) / (range_max - range_min)
    cc_val = max(0, min(127, round(t * 127)))

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.set_cv_output(output, cc_val, ch)
    )
    return f"CV output {output}: {voltage:+.2f}V → CC value {cc_val} (ch {ch})"


@mcp.tool()
async def set_all_cv(
    ctx: Context,
    values: list[int],
    channel: int = 0,
) -> str:
    """Set all 8 CV outputs at once via CC 0-7.

    Args:
        values: List of up to 8 CC values (0-127). Missing values default to 0.
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel

    # Pad to 8 values
    padded = (values + [0] * 8)[:8]

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.set_all_cv(padded, ch)
    )

    vals = ", ".join(str(v) for v in padded)
    return f"CV outputs 1-8: [{vals}] on ch {ch}"


@mcp.tool()
async def zero_all_cv(ctx: Context, channel: int = 0) -> str:
    """Reset all 8 CV outputs to 0 (CC 0-7 = 0).

    Args:
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.zero_all_cv(ch))
    return f"All 8 CV outputs zeroed on ch {ch}"


# ===================================================================
# 4. LFO CONTROL VIA CC (3)
# ===================================================================


@mcp.tool()
async def set_lfo_param(
    ctx: Context,
    lfo: int,
    param: str,
    value: int,
    channel: int = 0,
) -> str:
    """Set a single LFO parameter via MIDI CC.

    Args:
        lfo: LFO number 1-8.
        param: Parameter name: level, base, mult, speed, sine, square,
               pulse_width, triangle, saw, random, phase.
        value: CC value 0-127.
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.set_lfo_param(lfo, param, value, ch)
    )
    from protocol import get_lfo_cc
    cc = get_lfo_cc(lfo, param)
    return f"LFO {lfo} {param}={value} (CC {cc} on ch {ch})"


@mcp.tool()
async def configure_lfo(
    ctx: Context,
    lfo: int,
    params: dict[str, int],
    channel: int = 0,
) -> str:
    """Set multiple LFO parameters at once.

    Args:
        lfo: LFO number 1-8.
        params: Dict of param_name → value (0-127).
            Available params: level, base, mult, speed, sine, square,
            pulse_width, triangle, saw, random, phase.
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.configure_lfo(lfo, params, ch)
    )
    param_str = ", ".join(f"{k}={v}" for k, v in params.items())
    return f"LFO {lfo}: {param_str} on ch {ch}"


@mcp.tool()
async def reset_lfo(ctx: Context, lfo: int, channel: int = 0) -> str:
    """Zero all parameters for a given LFO.

    Args:
        lfo: LFO number 1-8.
        channel: MIDI channel 1-16. 0 = use config default.
    """
    engine = _require_connection(ctx)
    config = _config(ctx)
    ch = channel if channel > 0 else config.midi_channel
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.reset_lfo(lfo, ch)
    )
    return f"LFO {lfo}: all parameters zeroed on ch {ch}"


# ===================================================================
# 5. CONFIGURATION (5)
# ===================================================================


@mcp.tool()
async def get_config_name(ctx: Context) -> str:
    """Request the current configuration name from FH-2 (CMD 0x49)."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    name = await loop.run_in_executor(None, engine.get_config_name)
    return f"Config name: {name}"


@mcp.tool()
async def download_config(ctx: Context) -> str:
    """Request full configuration dump from FH-2 (CMD 0x21).

    Downloads and caches the complete configuration data.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    config = await loop.run_in_executor(None, engine.download_config)

    lines = ["=== FH-2 Config Dump ==="]
    lines.append(f"  Messages received: {config.get('raw_messages', 0)}")
    lines.append(f"  Payload bytes: {config.get('payload_bytes', 0)}")
    lines.append(f"  Parsed: {config.get('parsed', False)}")
    return "\n".join(lines)


@mcp.tool()
async def upload_config(ctx: Context, filepath: str) -> str:
    """Install configuration from a .syx file (CMD 0x10).

    Args:
        filepath: Path to the .syx configuration file.
    """
    engine = _require_connection(ctx)
    # Validate path
    path = Path(filepath)
    if not path.exists():
        return f"File not found: {filepath}"
    if not path.suffix.lower() == ".syx":
        return f"Expected .syx file, got: {path.suffix}"

    loop = asyncio.get_event_loop()
    size = await loop.run_in_executor(None, lambda: engine.upload_config(filepath))
    return f"Uploaded config from {path.name} ({size} bytes)"


@mcp.tool()
async def install_scala(ctx: Context, filepath: str) -> str:
    """Upload a Scala tuning file to FH-2 (CMD 0x11).

    Args:
        filepath: Path to the .scl Scala tuning file.
    """
    engine = _require_connection(ctx)
    path = Path(filepath)
    if not path.exists():
        return f"File not found: {filepath}"

    loop = asyncio.get_event_loop()
    size = await loop.run_in_executor(None, lambda: engine.install_scala(filepath))
    return f"Installed Scala tuning from {path.name} ({size} bytes)"


@mcp.tool()
async def install_kbm(ctx: Context, filepath: str) -> str:
    """Upload a keyboard mapping file to FH-2 (CMD 0x12).

    Args:
        filepath: Path to the .kbm keyboard mapping file.
    """
    engine = _require_connection(ctx)
    path = Path(filepath)
    if not path.exists():
        return f"File not found: {filepath}"

    loop = asyncio.get_event_loop()
    size = await loop.run_in_executor(None, lambda: engine.install_kbm(filepath))
    return f"Installed keyboard mapping from {path.name} ({size} bytes)"


# ===================================================================
# 6. PRESETS (4)
# ===================================================================


@mcp.tool()
async def get_preset_name(ctx: Context) -> str:
    """Request the current preset name from FH-2 (CMD 0x4A)."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    name = await loop.run_in_executor(None, engine.get_preset_name)
    return f"Preset name: {name}"


@mcp.tool()
async def download_preset(ctx: Context) -> str:
    """Request full preset dump from FH-2 (CMD 0x23 → 0x13).

    Downloads and caches the complete preset data.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    preset = await loop.run_in_executor(None, engine.download_preset)

    lines = ["=== FH-2 Preset Dump ==="]
    lines.append(f"  Messages received: {preset.get('raw_messages', 0)}")
    lines.append(f"  Payload bytes: {preset.get('payload_bytes', 0)}")
    lines.append(f"  Parsed: {preset.get('parsed', False)}")
    return "\n".join(lines)


@mcp.tool()
async def save_preset(ctx: Context) -> str:
    """Save the current FH-2 state to flash (CMD 0x19)."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, engine.save_preset)
    return "Preset saved to flash"


@mcp.tool()
async def get_clock_info(ctx: Context) -> str:
    """Request clock/tempo info from FH-2 (CMD 0x4B)."""
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    info = await loop.run_in_executor(None, engine.get_clock_info)

    if "error" in info:
        return f"Error: {info['error']}"

    lines = ["=== Clock Info ==="]
    if "bpm" in info:
        lines.append(f"  BPM: {info['bpm']:.1f}")
    if "clock_source" in info:
        lines.append(f"  Source: {info['clock_source']}")
    lines.append(f"  Raw bytes: {info.get('raw_bytes', '?')}")
    return "\n".join(lines)


# ===================================================================
# 7. STANDARD MIDI (5)
# ===================================================================


@mcp.tool()
async def send_note(
    ctx: Context,
    channel: int,
    note: int,
    velocity: int = 100,
    duration_ms: int = 500,
) -> str:
    """Send a note (Note On, wait, Note Off) on a MIDI channel.

    Args:
        channel: MIDI channel 1-16.
        note: MIDI note number 0-127 (60 = middle C).
        velocity: Note velocity 0-127.
        duration_ms: Note duration in milliseconds.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    await loop.run_in_executor(
        None, lambda: engine.send_note_on(channel, note, velocity)
    )
    await asyncio.sleep(duration_ms / 1000.0)
    await loop.run_in_executor(
        None, lambda: engine.send_note_off(channel, note)
    )
    return f"Note {note} vel={velocity} dur={duration_ms}ms on ch {channel}"


@mcp.tool()
async def send_cc(
    ctx: Context, channel: int, cc: int, value: int
) -> str:
    """Send a MIDI CC message.

    Args:
        channel: MIDI channel 1-16.
        cc: CC number 0-127.
        value: CC value 0-127.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_cc(channel, cc, value)
    )
    return f"CC {cc}={value} on ch {channel}"


@mcp.tool()
async def send_program_change(
    ctx: Context,
    channel: int,
    program: int,
    bank_msb: int = -1,
    bank_lsb: int = -1,
) -> str:
    """Send Program Change with optional bank select.

    Args:
        channel: MIDI channel 1-16.
        program: Program number 0-127.
        bank_msb: Bank select MSB (CC#0). -1 to skip.
        bank_lsb: Bank select LSB (CC#32). -1 to skip.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    if bank_msb >= 0:
        lsb = bank_lsb if bank_lsb >= 0 else None
        await loop.run_in_executor(
            None, lambda: engine.send_bank_select(channel, bank_msb, lsb)
        )

    await loop.run_in_executor(
        None, lambda: engine.send_program_change(channel, program)
    )

    parts = [f"PC {program} on ch {channel}"]
    if bank_msb >= 0:
        parts.append(f"bank MSB={bank_msb}")
    if bank_lsb >= 0:
        parts.append(f"LSB={bank_lsb}")
    return "Sent " + ", ".join(parts)


@mcp.tool()
async def send_pitch_bend(
    ctx: Context, channel: int, value: int = 8192
) -> str:
    """Send 14-bit pitch bend.

    Args:
        channel: MIDI channel 1-16.
        value: Pitch bend value 0-16383 (8192 = center/no bend).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None, lambda: engine.send_pitch_bend(channel, value)
    )
    return f"Pitch bend {value} on ch {channel}"


@mcp.tool()
async def send_chord(
    ctx: Context,
    channel: int,
    notes: list[int],
    velocity: int = 100,
    duration_ms: int = 500,
) -> str:
    """Send multiple notes simultaneously as a chord.

    Args:
        channel: MIDI channel 1-16.
        notes: List of MIDI note numbers (e.g. [60, 64, 67] for C major).
        velocity: Velocity 0-127.
        duration_ms: Chord duration in milliseconds.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    for n in notes:
        await loop.run_in_executor(
            None, lambda note=n: engine.send_note_on(channel, note, velocity)
        )

    await asyncio.sleep(duration_ms / 1000.0)

    for n in notes:
        await loop.run_in_executor(
            None, lambda note=n: engine.send_note_off(channel, note)
        )

    note_str = ", ".join(str(n) for n in notes)
    return f"Chord [{note_str}] vel={velocity} dur={duration_ms}ms on ch {channel}"


# ===================================================================
# 8. MONITOR (3)
# ===================================================================


@mcp.tool()
async def start_midi_monitor(ctx: Context) -> str:
    """Start logging incoming MIDI messages to a ring buffer (1000 max)."""
    engine = _require_connection(ctx)
    engine.start_monitor()
    return f"MIDI monitor started on {engine.port_info}"


@mcp.tool()
async def stop_midi_monitor(ctx: Context) -> str:
    """Stop logging incoming MIDI messages."""
    engine = _require_connection(ctx)
    engine.stop_monitor()
    return "MIDI monitor stopped"


@mcp.tool()
async def get_midi_log(
    ctx: Context, count: int = 50, type_filter: str = ""
) -> str:
    """Get recent MIDI messages from the monitor log.

    Args:
        count: Number of messages to return (default 50, max 200).
        type_filter: Filter by message type substring (e.g. "note", "cc", "sysex").
    """
    engine = _require_connection(ctx)
    count = min(count, 200)
    filt = type_filter if type_filter else None
    msgs = engine.get_log(count=count, type_filter=filt)

    if not msgs:
        status = "monitoring" if engine.is_monitoring else "not monitoring"
        return f"No messages in log ({status})"

    lines = [f"=== MIDI Log ({len(msgs)} messages) ==="]
    for m in msgs:
        t = time.strftime("%H:%M:%S", time.localtime(m.timestamp))
        ms = int((m.timestamp % 1) * 1000)
        lines.append(f"  [{t}.{ms:03d}] {m.description}")

    return "\n".join(lines)


# ===================================================================
# 9. SYSEX (3)
# ===================================================================


@mcp.tool()
async def send_sysex(ctx: Context, data: list[int]) -> str:
    """Send a raw SysEx message. Auto-frames with F0/F7 if needed.

    Args:
        data: List of byte values, e.g. [0xF0, 0x00, 0x21, 0x27, 0x2F, 0x22, 0xF7].
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.send_sysex(data))
    return f"Sent SysEx ({len(data)} bytes)"


@mcp.tool()
async def receive_sysex(ctx: Context, timeout: float = 5.0) -> str:
    """Listen for a single incoming SysEx message with timeout.

    Args:
        timeout: Seconds to wait (default 5).
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, lambda: engine.wait_for_sysex(timeout)
    )
    if result is None:
        return f"No SysEx received within {timeout}s"
    hex_str = " ".join(f"{b:02X}" for b in result)
    return f"Received SysEx ({len(result)} bytes): {hex_str}"


@mcp.tool()
async def send_raw(ctx: Context, data: list[int]) -> str:
    """Send raw MIDI bytes directly — no framing, no validation.

    Args:
        data: Raw MIDI bytes, e.g. [0x90, 60, 100] for Note On C4.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: engine.send_raw(data))
    hex_str = " ".join(f"{b:02X}" for b in data)
    return f"Sent raw MIDI ({len(data)} bytes): {hex_str}"


# ===================================================================
# 10. SAFETY (2)
# ===================================================================


@mcp.tool()
async def all_notes_off(ctx: Context, channel: int = 0) -> str:
    """Send All Notes Off (CC#123) to silence stuck notes.

    Args:
        channel: MIDI channel 1-16, or 0 for all channels.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()

    if channel == 0:
        for ch in range(1, 17):
            await loop.run_in_executor(
                None, lambda c=ch: engine.all_notes_off(c)
            )
        return "All Notes Off sent on channels 1-16"
    else:
        await loop.run_in_executor(
            None, lambda: engine.all_notes_off(channel)
        )
        return f"All Notes Off sent on ch {channel}"


@mcp.tool()
async def midi_panic(ctx: Context) -> str:
    """Emergency MIDI panic — silence everything immediately.

    Sends All Notes Off (CC#123), Reset All Controllers (CC#121),
    and centers pitch bend on all 16 channels, then sends MIDI Stop.
    """
    engine = _require_connection(ctx)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, engine.panic)
    return "MIDI PANIC: All Notes Off + Reset Controllers + Stop on all 16 channels"


# ===================================================================
# 11. STATUS (1)
# ===================================================================


@mcp.tool()
async def query_status(ctx: Context) -> str:
    """Show full FH-2 MCP server status: connection, monitor, config/preset names, firmware."""
    engine = _engine(ctx)
    config = _config(ctx)

    lines = ["=== FH-2 MCP Status ==="]
    lines.append(f"  Connected: {engine.connected}")
    if engine.connected:
        lines.append(f"  Output: {engine._out_port_name}")
        lines.append(f"  Input:  {engine._in_port_name}")
    lines.append(f"  Monitor: {'running' if engine.is_monitoring else 'stopped'}")
    lines.append(f"  Log messages: {engine.log_count}")
    lines.append(f"  MIDI channel: {config.midi_channel}")
    lines.append(f"  Firmware: {engine._firmware_version or '(not queried)'}")
    lines.append(f"  Config name: {engine._config_name or '(not queried)'}")
    lines.append(f"  Preset name: {engine._preset_name or '(not queried)'}")
    lines.append(f"  Config cached: {engine._config_cache is not None}")
    lines.append(f"  Preset cached: {engine._preset_cache is not None}")
    return "\n".join(lines)


# ===================================================================
# Entry point
# ===================================================================


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
