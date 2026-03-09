"""Configuration for FH-2 MCP server."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass
class FH2Config:
    """Configuration loaded from environment / .env file."""

    output_port: str = ""
    input_port: str = ""
    midi_channel: int = 1  # 1-16
    auto_connect: bool = False

    @classmethod
    def from_env(cls, env_path: str | None = None) -> FH2Config:
        load_dotenv(env_path)
        return cls(
            output_port=os.getenv("FH2_OUTPUT_PORT", ""),
            input_port=os.getenv("FH2_INPUT_PORT", ""),
            midi_channel=int(os.getenv("FH2_MIDI_CHANNEL", "1")),
            auto_connect=os.getenv("FH2_AUTO_CONNECT", "false").lower()
            in ("true", "1", "yes"),
        )
