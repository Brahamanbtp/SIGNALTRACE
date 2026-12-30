"""Metadata extraction via FFprobe and ExifTool (always flagged untrusted)."""

import json
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from signaltrace.core.schemas import Observation, Trust
from signaltrace.core.time import utc_now

CommandRunner = Callable[[list[str]], tuple[int, str, str]]


def _default_runner(cmd: list[str]) -> tuple[int, str, str]:
    """Execute a subprocess safely without shell interpolation."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


@dataclass(frozen=True)
class ExtractedMetadata:
    """Extracted untrusted observations and raw tool status notes."""

    observations: list[Observation]
    tool_errors: list[str]


def _make_obs(
    *,
    media_sha256: str,
    name: str,
    value: Any,
    source: Literal["exif", "ffprobe"],
) -> Observation:
    return Observation(
        id=str(uuid.uuid4()),
        media_sha256=media_sha256,
        name=name,
        value=value,
        source=source,
        trust=Trust.untrusted,
        created_at=utc_now(),
    )


def extract_metadata(
    file_path: Path,
    *,
    media_sha256: str = "",
    runner: CommandRunner | None = None,
) -> ExtractedMetadata:
    """Run ffprobe and exiftool on file_path and return untrusted Observations."""
    exec_fn = runner or _default_runner
    observations: list[Observation] = []
    tool_errors: list[str] = []

    # 1. FFprobe
    rc_ff, out_ff, err_ff = exec_fn(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ]
    )
    if rc_ff == 0 and out_ff.strip():
        try:
            data = json.loads(out_ff)
            fmt = data.get("format", {})
            if isinstance(fmt, dict):
                for key, val in fmt.items():
                    observations.append(
                        _make_obs(
                            media_sha256=media_sha256,
                            name=f"ffprobe.{key}",
                            value=val,
                            source="ffprobe",
                        )
                    )
            streams = data.get("streams", [])
            if isinstance(streams, list):
                for idx, stream in enumerate(streams):
                    if isinstance(stream, dict):
                        for key, val in stream.items():
                            observations.append(
                                _make_obs(
                                    media_sha256=media_sha256,
                                    name=f"ffprobe.stream.{idx}.{key}",
                                    value=val,
                                    source="ffprobe",
                                )
                            )
        except json.JSONDecodeError as exc:
            msg = f"ffprobe_json_error: {exc}"
            tool_errors.append(msg)
            observations.append(
                _make_obs(
                    media_sha256=media_sha256,
                    name="ffprobe.error",
                    value=msg,
                    source="ffprobe",
                )
            )
    else:
        msg = f"ffprobe_unavailable_or_failed(rc={rc_ff}): {err_ff.strip()}"
        tool_errors.append(msg)
        observations.append(
            _make_obs(
                media_sha256=media_sha256,
                name="ffprobe.status",
                value=msg,
                source="ffprobe",
            )
        )

    # 2. ExifTool
    rc_ex, out_ex, err_ex = exec_fn(["exiftool", "-json", str(file_path)])
    if rc_ex == 0 and out_ex.strip():
        try:
            ex_list = json.loads(out_ex)
            if isinstance(ex_list, list) and ex_list and isinstance(ex_list[0], dict):
                for key, val in ex_list[0].items():
                    if key == "SourceFile":
                        continue
                    observations.append(
                        _make_obs(
                            media_sha256=media_sha256,
                            name=f"exif.{key}",
                            value=val,
                            source="exif",
                        )
                    )
        except json.JSONDecodeError as exc:
            msg = f"exiftool_json_error: {exc}"
            tool_errors.append(msg)
            observations.append(
                _make_obs(
                    media_sha256=media_sha256,
                    name="exif.error",
                    value=msg,
                    source="exif",
                )
            )
    else:
        msg = f"exiftool_unavailable_or_failed(rc={rc_ex}): {err_ex.strip()}"
        tool_errors.append(msg)
        observations.append(
            _make_obs(
                media_sha256=media_sha256,
                name="exif.status",
                value=msg,
                source="exif",
            )
        )

    return ExtractedMetadata(observations=observations, tool_errors=tool_errors)
