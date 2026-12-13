"""Command-line entry point for the Bluetooth voice gateway."""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import numpy as np
import sounddevice as sd

from .audio import (
    AudioPlayer,
    AudioRecorder,
    CallbackOutput,
    QueuedInputStream,
    list_audio_devices,
    recording_from_wav,
    resolve_device,
)
from .config import AppConfig, load_config
from .errors import AudioDeviceError, DshVoiceError, NoTranscriptError
from .orchestrator import VoiceAssistant
from .presence import discover_neighbors

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsh-voice",
        description="Bluetooth voice gateway for DeepSeek Harness",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.toml (default: DSH_VOICE_CONFIG or ./config.toml)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show debug logging",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("devices", help="List audio endpoints")
    subcommands.add_parser(
        "presence-discover",
        help="List IPv4 neighbor MAC addresses for phone identification",
    )
    doctor = subcommands.add_parser("doctor", help="Validate local dependencies")
    doctor.add_argument(
        "--audio", action="store_true", help="Open and test audio endpoints"
    )
    once = subcommands.add_parser("once", help="Capture and process one utterance")
    once.add_argument("--wav", type=Path, help="Process an existing mono PCM16 WAV")
    subcommands.add_parser("run", help="Run the continuous voice loop")
    record = subcommands.add_parser(
        "record-test", help="Record a fixed diagnostic clip"
    )
    record.add_argument("--seconds", type=float, default=2.0)
    record.add_argument("--no-playback", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "devices":
        return _devices()
    if args.command == "presence-discover":
        return _presence_discover()

    try:
        config = load_config(args.config)
    except DshVoiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _configure_logging(config, verbose=args.verbose)

    try:
        if args.command == "doctor":
            return _doctor(config, audio=args.audio)
        if args.command == "record-test":
            return _record_test(config, args.seconds, play=not args.no_playback)
    except DshVoiceError as exc:
        logger.error("%s", exc)
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        logger.exception("Unexpected CLI failure")
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        assistant = VoiceAssistant(config)
        try:
            if args.command == "once":
                if args.wav:
                    assistant.handle_recording(recording_from_wav(args.wav))
                else:
                    assistant.run_once()
                return 0
            if args.command == "run":
                print("Continuous voice mode. Press Ctrl+C to stop.")
                audio_failures = 0
                while True:
                    try:
                        assistant.run_once()
                        audio_failures = 0
                    except NoTranscriptError:
                        print(
                            "No speech was recognized; listening again.",
                            file=sys.stderr,
                        )
                        logger.info("Ignoring one empty ASR result")
                    except AudioDeviceError as exc:
                        # The headset can reconnect at any time; keep retrying but
                        # do not flood the log with one line every three seconds.
                        audio_failures += 1
                        if audio_failures == 1 or audio_failures % 20 == 0:
                            print(
                                "audio unavailable "
                                f"(attempt {audio_failures}, every 3s): {exc}",
                                file=sys.stderr,
                            )
                        time.sleep(3)
                    except DshVoiceError as exc:
                        logger.warning("Voice turn failed; retrying: %s", exc)
                        print(
                            f"voice turn failed, retrying in 3s: {exc}",
                            file=sys.stderr,
                        )
                        time.sleep(3)
            return 2
        finally:
            assistant.close()
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except DshVoiceError as exc:
        logger.exception("Voice loop failed")
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        logger.exception("Voice loop failed")
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _devices() -> int:
    for device in list_audio_devices():
        directions: list[str] = []
        if device.max_input_channels:
            directions.append(f"in:{device.max_input_channels}")
        if device.max_output_channels:
            directions.append(f"out:{device.max_output_channels}")
        print(
            f"{device.index:>3}  {'/'.join(directions):<10} "
            f"{device.default_sample_rate:>7.0f} Hz  {device.name}"
        )
    return 0


def _presence_discover() -> int:
    try:
        neighbors = discover_neighbors()
    except DshVoiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not neighbors:
        print("No IPv4 neighbors found. Connect the phone to Wi-Fi and try again.")
        return 0
    print(f"{'MAC':<18} {'IP':<16} {'STATE':<12} INTERFACE")
    for neighbor in neighbors:
        print(
            f"{neighbor.mac:<18} {neighbor.ip:<16} "
            f"{neighbor.state:<12} {neighbor.interface or ''}"
        )
    print(
        "\nSet DSH_PHONE_MAC, or use DSH_PHONE_IP when the phone keeps a "
        "randomized Wi-Fi MAC."
    )
    return 0


def _doctor(config: AppConfig, *, audio: bool) -> int:
    failures = 0
    print(f"Config data: {config.storage.data_dir}")
    print(f"DSH home:    {config.dsh.home}")
    if config.deepseek.api_key:
        print("DeepSeek key: configured")
    else:
        print("DeepSeek key: MISSING (set DEEPSEEK_API_KEY)")
        failures += 1
    if config.doubao_tts.usable:
        print(
            "TTS provider: Doubao Seed TTS 2.0 "
            f"({config.doubao_tts.resource_id}, {config.doubao_tts.voice})"
        )
    elif config.doubao_tts.enabled:
        print("TTS provider: DeepSeek fallback (DOUBAO_API_KEY is empty)")
    else:
        print("TTS provider: DeepSeek")
    if config.speech_input.provider == "sensevoice":
        print(
            "ASR provider:  SenseVoice "
            f"({config.speech_input.model_name}, {config.speech_input.device})"
        )
        print(f"ASR endpoint:  {config.speech_input.service_url}")
        print(
            "ASR fallback:  "
            f"{'DeepSeek' if config.speech_input.fallback_to_deepseek else 'disabled'}"
        )
    else:
        print("ASR provider:  DeepSeek")
    if config.dsh.bin and config.dsh.bin.is_file():
        print(f"DSH launcher: {config.dsh.bin}")
    else:
        print("DSH launcher: MISSING (set DSH_BIN)")
        failures += 1
    for patch in config.dsh.patches:
        if patch.is_file():
            print(f"DSH patch:    {patch}")
        else:
            print(f"DSH patch:    MISSING: {patch}")
            failures += 1
    try:
        import deepseek_harness  # noqa: F401

        print("DSH Python SDK: available")
    except ImportError:
        print("DSH Python SDK: MISSING (install deepseek-harness-sdk from source)")
        failures += 1
    memory_launcher = (
        config.dsh.bin.parent / "mcp-server-memory.cmd"
        if config.dsh.bin is not None
        else None
    )
    if memory_launcher is not None and memory_launcher.is_file():
        print(f"MCP memory:   {memory_launcher}")
    else:
        print("MCP memory:   MISSING (install @modelcontextprotocol/server-memory)")
        failures += 1
    if config.presence.phone_mac:
        print(f"Phone MAC:    {config.presence.phone_mac}")
    elif config.presence.phone_ip:
        print(f"Phone IP:     {config.presence.phone_ip} (MAC-independent)")
    else:
        print(
            "Phone ID:     MISSING (set DSH_PHONE_MAC or DSH_PHONE_IP after "
            "presence-discover)"
        )
        failures += 1
    print(f"Presence DB:  {config.presence.database_path}")
    presence_package = (
        config.dsh.home
        / "profiles"
        / config.dsh.profile
        / "node_modules"
        / "@dsh-voice"
        / "dsh-presence"
        / "package.json"
    )
    if presence_package.is_file():
        print(f"Presence plug: {presence_package.parent}")
    else:
        print(
            "Presence plug: MISSING (install plugins/dsh-presence into the DSH profile)"
        )
        failures += 1
    memory_sync_package = (
        config.dsh.home
        / "profiles"
        / config.dsh.profile
        / "node_modules"
        / "@dsh-voice"
        / "dsh-memory-sync"
        / "package.json"
    )
    if memory_sync_package.is_file():
        print(f"Memory sync:  {memory_sync_package.parent}")
    else:
        print(
            "Memory sync:  MISSING "
            "(install plugins/dsh-memory-sync into the DSH profile)"
        )
        failures += 1
    if config.agent_brain.enabled:
        agent_brain_package = (
            config.dsh.home
            / "profiles"
            / config.dsh.profile
            / "node_modules"
            / "@dsh-voice"
            / "dsh-agent-brain"
            / "package.json"
        )
        if agent_brain_package.is_file():
            print(f"Agent brain:  {agent_brain_package.parent}")
        else:
            print(
                "Agent brain:  MISSING "
                "(install plugins/dsh-agent-brain into the DSH profile)"
            )
            failures += 1
        print(f"Memory dir:   {config.agent_brain.data_dir}")
        print(
            "Self-evolve:  "
            f"{'enabled' if config.agent_brain.evolution_enabled else 'disabled'}; "
            f"idle={config.agent_brain.evolution_idle_minutes:g}m; "
            f"min_turns={config.agent_brain.evolution_min_turns}"
        )
    else:
        print("Agent brain:  disabled by config")
    print(
        "Turn detect:  "
        f"{'enabled' if config.turn_detection.enabled else 'disabled'}; "
        f"{config.turn_detection.service_url}"
    )
    if config.memory_cloud.enabled:
        print(f"Memory cloud: {config.memory_cloud.url}")
        print(f"Memory ns:    {config.memory_cloud.namespace}")
        print(f"Memory dev:   {config.memory_cloud.device_id}")
    else:
        print("Memory cloud: not configured (local-only memory)")

    try:
        input_device = resolve_device(
            config.audio.input_name,
            "input",
            config.audio.input_sample_rate,
        )
        output_device = resolve_device(
            config.audio.output_name or config.audio.input_name,
            "output",
            config.audio.output_sample_rate,
        )
        print(
            f"Input:  {input_device.index} {input_device.name} @ {input_device.sample_rate} Hz"
        )
        print(
            f"Output: {output_device.index} {output_device.name} @ {output_device.sample_rate} Hz"
        )
    except DshVoiceError as exc:
        print(f"Audio endpoints: ERROR: {exc}")
        return 1

    if os.name == "nt":
        active = _windows_audio_endpoint_active(config.audio.input_name)
        if active is False:
            print(
                "Bluetooth state: remembered but disconnected. "
                "Power on and connect the headset before an audio smoke test."
            )
            if audio:
                return 1

    if audio:
        try:
            with QueuedInputStream(
                device=input_device.index,
                samplerate=input_device.sample_rate,
                blocksize=max(1, int(input_device.sample_rate * 0.1)),
            ) as stream:
                block, overflowed = stream.read()
                level = float(
                    np.sqrt(np.mean((block.astype(np.float32) / 32768.0) ** 2))
                )
            print(f"Audio input smoke: level={level:.5f}, overflow={bool(overflowed)}")
            AudioPlayer(config.audio).play_tone()
            print("Audio output smoke: tone played")
        except (AudioDeviceError, sd.PortAudioError) as exc:
            print(f"Audio smoke: ERROR: {exc}")
            failures += 1
    return 1 if failures else 0


def _record_test(config: AppConfig, seconds: float, *, play: bool) -> int:
    if seconds <= 0 or seconds > 20:
        raise DshVoiceError("--seconds must be between 0 and 20.")
    recorder = AudioRecorder(config.audio)
    frames = max(1, int(recorder.device.sample_rate * config.audio.block_ms / 1000))
    total = max(1, int(seconds * 1000 / config.audio.block_ms))
    blocks: list[np.ndarray] = []
    print(f"Recording {seconds:.1f}s from {recorder.device.name}...")
    with QueuedInputStream(
        device=recorder.device.index,
        samplerate=recorder.device.sample_rate,
        blocksize=frames,
    ) as stream:
        for _ in range(total):
            block, _overflowed = stream.read()
            blocks.append(block)
    samples = np.concatenate(blocks)
    level = float(np.sqrt(np.mean((samples.astype(np.float32) / 32768.0) ** 2)))
    print(
        f"Captured {len(samples) / recorder.device.sample_rate:.2f}s, RMS={level:.5f}"
    )
    if play:
        player = AudioPlayer(config.audio)
        playback = np.interp(
            np.linspace(
                0,
                len(samples) - 1,
                int(
                    len(samples)
                    * player.device.sample_rate
                    / recorder.device.sample_rate
                ),
            ),
            np.arange(len(samples)),
            samples,
        ).astype(np.int16)
        with CallbackOutput(
            device=player.device.index,
            samplerate=player.device.sample_rate,
            blocksize=max(
                1, int(player.device.sample_rate * config.audio.block_ms / 1000)
            ),
        ) as stream:
            stream.write(playback)
        print("Played the recording back through the headset.")
    return 0


def _windows_audio_endpoint_active(device_name: str) -> bool | None:
    if os.name != "nt":
        return None
    escaped = device_name.replace("'", "''")
    script = (
        "$d=Get-PnpDevice -Class AudioEndpoint -PresentOnly -ErrorAction SilentlyContinue | "
        f"Where-Object {{ $_.FriendlyName -like '*{escaped}*' }}; "
        "if ($d) { 'yes' } else { 'no' }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return "yes" in result.stdout.strip().casefold()


def _configure_logging(config: AppConfig, *, verbose: bool) -> None:
    log_dir = config.storage.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    level = logging.DEBUG if verbose else logging.INFO
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root.addHandler(console)
    file_handler = RotatingFileHandler(
        log_dir / "dsh-voice.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    logging.getLogger("deepseek_harness.runtime").setLevel(logging.INFO)


if __name__ == "__main__":
    raise SystemExit(main())
