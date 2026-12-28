"""Safe, read-only subprocess adapter for the installed Kite CLI."""

import json
import os
import re
import shutil
import subprocess
import time
from threading import Event
from datetime import datetime
from typing import Any


_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


def _decode_json_output(stdout: str) -> Any:
    """Decode one JSON payload, tolerating BOM, ANSI color, and CLI chatter around it."""
    text = _ANSI_ESCAPE.sub("", stdout).lstrip("\ufeff")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        candidates = []
        for index, character in enumerate(text):
            if character not in "[{":
                continue
            try:
                payload, end = decoder.raw_decode(text, index)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, (dict, list)):
                candidates.append((end - index, payload))
        if candidates:
            return max(candidates, key=lambda item: item[0])[1]
        raise KiteCLIError("Kite CLI returned invalid JSON. Check the CLI output and connection.")


class KiteCLIError(RuntimeError):
    """A Kite CLI invocation failed or returned an unexpected response."""


class KiteCLI:
    """Read-only Kite CLI wrapper. This module intentionally has no order methods."""

    def __init__(self, timeout: int = 20, executable: str | None = None):
        self.timeout = timeout
        self.executable = executable or os.environ.get("KITE_CLI_PATH") or shutil.which("kite")

    def _run_json(self, args: list[str], timeout: int | None = None,
                  stop_event: Event | None = None) -> Any:
        if not self.executable:
            raise KiteCLIError("Could not find `kite` on PATH. Check `kite doctor` in this PowerShell session.")
        cmd = [self.executable, *args, "--json"]
        try:
            if stop_event is None:
                result = subprocess.run(
                    cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=timeout or self.timeout, check=False, shell=False,
                )
            else:
                process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, encoding="utf-8", errors="replace", shell=False)
                started = time.monotonic()
                while True:
                    if stop_event.is_set():
                        process.terminate()
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                        process.communicate()
                        raise KiteCLIError("Kite stream stopped by user.")
                    try:
                        stdout, stderr = process.communicate(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() - started > (timeout or self.timeout):
                            process.kill()
                            process.communicate()
                            raise KiteCLIError(
                                f"Kite command timed out after {timeout or self.timeout} seconds."
                            )
                result = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
        except subprocess.TimeoutExpired as exc:
            raise KiteCLIError(f"Kite command timed out after {exc.timeout} seconds.") from exc
        except OSError as exc:
            raise KiteCLIError(f"Could not start the Kite CLI: {exc}") from exc

        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise KiteCLIError(detail or f"Kite CLI exited with code {result.returncode}")
        payload = _decode_json_output(result.stdout)
        if isinstance(payload, dict) and payload.get("ok") is False:
            message = payload.get("error", {}).get("message", "Kite CLI reported an error")
            raise KiteCLIError(str(message))
        return payload

    def ltp(self, instruments: list[str]) -> dict:
        if not instruments:
            return {}
        payload = self._run_json(["market", "ltp", *instruments])
        return payload if isinstance(payload, dict) else {}

    def quote(self, instruments: list[str]) -> dict:
        if not instruments:
            return {}
        payload = self._run_json(["market", "quote", *instruments])
        return payload if isinstance(payload, dict) else {}

    def option_chain(self, underlying: str = "NIFTY", strikes: int = 5,
                     expiry: str | None = None) -> dict:
        args = ["options", "chain", underlying, "--strikes", str(strikes)]
        if expiry:
            args.extend(["--expiry", expiry])
        payload = self._run_json(args)
        if not isinstance(payload, dict):
            raise KiteCLIError("Kite option-chain response was not a JSON object.")
        return payload

    def resolve(self, symbol: str, exchange: str | None = None) -> list[dict]:
        args = ["market", "resolve", symbol]
        if exchange:
            args.extend(["--exchange", exchange])
        payload = self._run_json(args)
        return payload.get("matches", []) if isinstance(payload, dict) else []

    def historical_candles(self, instrument_token: int, interval: str,
                           start: datetime, end: datetime) -> list[dict]:
        args = ["historical", "candles", "--instrument-token", str(instrument_token),
                "--interval", interval, "--from", start.strftime("%Y-%m-%d %H:%M:%S"),
                "--to", end.strftime("%Y-%m-%d %H:%M:%S")]
        payload = self._run_json(args, timeout=max(self.timeout, 60))
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            return payload.get("candles", payload.get("data", []))
        raise KiteCLIError("Kite historical response did not contain a candle list.")

    def stream_window(self, instruments: list[str], mode: str = "quote",
                      limit: int = 100, timeout_seconds: int = 8,
                      stop_event: Event | None = None) -> list[dict]:
        """Collect one bounded CLI stream window; caller owns retry/reconnect policy."""
        if not instruments:
            return []
        args = ["stream", "ticks", *instruments, "--mode", mode,
                "--limit", str(limit), "--timeout-seconds", str(timeout_seconds)]
        payload = self._run_json(args, timeout=timeout_seconds + self.timeout + 2,
                                 stop_event=stop_event)
        if isinstance(payload, dict):
            rows = payload.get("ticks", [])
            return rows if isinstance(rows, list) else []
        if isinstance(payload, list):
            return payload
        raise KiteCLIError("Kite stream response did not contain a tick list.")
