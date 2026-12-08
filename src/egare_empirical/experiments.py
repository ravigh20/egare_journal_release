"""Bounded paired command execution with explicit metric and provenance records.

The local tests verify the harness only. A real study must supply independently
validated workloads/oracles, fresh baseline/candidate deployments, approved
experimental scope and live-state verification. Negative outcomes remain data.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import random
import signal
import subprocess
import tempfile
import time
from typing import Any, Mapping, Sequence


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _number(value: Any, field: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be finite numeric")
    if positive and value <= 0:
        raise ValueError(f"{field} must be positive")
    return float(value)


def _argv(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)) or not value or any(
            not isinstance(x, str) or not x or "\x00" in x for x in value):
        raise ValueError("command must be a nonempty argument array")
    if Path(value[0]).name.lower() in {"sh", "bash", "dash", "zsh", "ksh", "fish", "cmd", "cmd.exe", "powershell", "pwsh"}:
        raise ValueError("shell launchers are prohibited; use direct executable arguments")
    if any(x in {"|", "||", "&", "&&", ";", ">", ">>", "<", "2>", "2>&1"} for x in value):
        raise ValueError("shell operators are prohibited")
    return list(value)


def _metric_specs(metrics: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    if not isinstance(metrics, (list, tuple)) or not metrics:
        raise ValueError("expected_metrics must be a nonempty list")
    result = {}
    for metric in metrics:
        if not isinstance(metric, Mapping):
            raise ValueError("metric specifications must be objects")
        name, unit = metric.get("name"), metric.get("unit")
        if not isinstance(name, str) or not name or not isinstance(unit, str) or not unit:
            raise ValueError("each metric needs a nonempty name and unit")
        if name in result:
            raise ValueError("duplicate expected metric")
        result[name] = unit
    return result


def paired_schedule(repetitions: int, seed: int = 0) -> list[dict[str, Any]]:
    """Seeded AB/BA order; the counts differ by at most one."""
    if isinstance(repetitions, bool) or not isinstance(repetitions, int) or not 1 <= repetitions <= 10000:
        raise ValueError("repetitions must be an integer in [1,10000]")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    orders = [("baseline", "candidate") if i % 2 == 0 else ("candidate", "baseline")
              for i in range(repetitions)]
    random.Random(seed).shuffle(orders)
    return [{"replicate": i, "order": list(order)} for i, order in enumerate(orders)]


def _stop(proc: subprocess.Popen[Any]) -> None:
    # On POSIX, a parent can exit while a descendant keeps running. Kill the
    # isolated process group even when the direct parent has already exited.
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        elif proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=0.3)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except ProcessLookupError:
            pass
        proc.wait(timeout=2)
    finally:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def run_command(argv: Sequence[str], *, timeout_seconds: float = 30,
                cwd: str | Path | None = None,
                expected_metrics: Sequence[Mapping[str, Any]],
                max_output_bytes: int = 1048576) -> dict[str, Any]:
    """Execute a direct command producing JSON {metrics:{name:{value,unit}}}.

    Values can be negative or zero. Exit success plus a validated metric record
    determines protocol validity, not whether the intervention was beneficial.
    Failures return archived invalid records. No arbitrary environment is added.
    """
    args = _argv(argv)
    timeout = _number(timeout_seconds, "timeout_seconds", positive=True)
    if timeout > 3600:
        raise ValueError("timeout_seconds is capped at one hour")
    if isinstance(max_output_bytes, bool) or not isinstance(max_output_bytes, int) or not 1 <= max_output_bytes <= 10485760:
        raise ValueError("max_output_bytes must be an integer in [1,10485760]")
    expected = _metric_specs(expected_metrics)
    if cwd is not None and not Path(cwd).is_dir():
        raise ValueError("cwd must be an existing directory")
    start = time.monotonic()
    exclusion = None
    stdout_bytes = stderr_bytes = b""
    returncode = None
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=err, shell=False, start_new_session=(os.name == "posix"))
        except OSError as exc:
            exclusion = "INFRASTRUCTURE_EXECUTION_FAILURE"
            stderr_bytes = str(exc).encode("utf-8")
        else:
            try:
                while proc.poll() is None:
                    if time.monotonic() - start > timeout:
                        exclusion = "PROTOCOL_TIMEOUT"
                        _stop(proc)
                        break
                    if os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > max_output_bytes:
                        exclusion = "PROTOCOL_OUTPUT_LIMIT"
                        _stop(proc)
                        break
                    time.sleep(0.01)
                returncode = proc.wait(timeout=2)
                _stop(proc)  # stop detached descendants before reading output
                out.seek(0)
                err.seek(0)
                stdout_bytes = out.read(max_output_bytes + 1)
                stderr_bytes = err.read(max_output_bytes + 1)
                if len(stdout_bytes) + len(stderr_bytes) > max_output_bytes:
                    exclusion = "PROTOCOL_OUTPUT_LIMIT"
                    stdout_bytes = stdout_bytes[:max_output_bytes]
                    stderr_bytes = stderr_bytes[:max(0, max_output_bytes - len(stdout_bytes))]
            finally:
                _stop(proc)
    metrics = {}
    if exclusion is None and returncode != 0:
        exclusion = "PROTOCOL_NONZERO_EXIT"
    if exclusion is None:
        try:
            parsed = json.loads(stdout_bytes.decode("utf-8"),
                                parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)),
                                object_pairs_hook=_unique_keys)
            values = parsed["metrics"]
            if not isinstance(values, dict) or set(values) != set(expected):
                raise ValueError("metric names differ from specification")
            for name, unit in expected.items():
                entry = values[name]
                if not isinstance(entry, dict) or set(entry) != {"value", "unit"} or entry["unit"] != unit:
                    raise ValueError("metric units or structure differ from specification")
                metrics[name] = {"value": _number(entry["value"], name), "unit": unit}
        except (UnicodeError, ValueError, TypeError, KeyError):
            exclusion = "PROTOCOL_INVALID_METRIC_RECORD"
            metrics = {}
    raw = {"argv_sha256": hashlib.sha256(_canonical(args)).hexdigest(),
           "stdout": stdout_bytes.decode("utf-8", errors="replace"),
           "stderr": stderr_bytes.decode("utf-8", errors="replace"), "returncode": returncode}
    return {"valid": exclusion is None, "exclusion_reason": exclusion,
            "metrics": metrics, "elapsed_seconds": time.monotonic() - start,
            "raw": raw, "raw_sha256": hashlib.sha256(_canonical(raw)).hexdigest()}


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def run_paired_experiment(spec: Mapping[str, Any], output_dir: str | Path, *,
                          execute: bool = False) -> dict[str, Any]:
    """Run a declared paired protocol; defaults to producing a reviewable plan.

    Required spec: experiment_id, metrics, commands {baseline,candidate},
    repetitions, seed, timeout_seconds, deployment_verified, data_origin,
    lab_only. Optional before_each and cleanup commands must emit the same
    metric JSON envelope as the workload. before_each receives no interpolation.
    It can implement isolated setup/reset. Cleanup always executes after work.
    A workload reports application failure as valid metrics with exit code zero;
    exit nonzero is reserved for a broken measurement protocol.
    """
    if not isinstance(spec, Mapping):
        raise ValueError("spec must be an object")
    experiment_id = spec.get("experiment_id")
    if not isinstance(experiment_id, str) or not experiment_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in experiment_id):
        raise ValueError("experiment_id must be a nonempty safe identifier")
    if spec.get("lab_only") is not True:
        raise ValueError("lab_only=true is required")
    if spec.get("deployment_verified") is not True:
        raise ValueError("independent deployment verification must precede experiment admission")
    if spec.get("data_origin") not in {"synthetic", "measured"}:
        raise ValueError("data_origin must be synthetic or measured")
    metrics = spec.get("metrics")
    _metric_specs(metrics)
    commands = spec.get("commands")
    if not isinstance(commands, Mapping) or set(commands) != {"baseline", "candidate"}:
        raise ValueError("commands must contain exactly baseline and candidate")
    parsed_commands = {key: _argv(value) for key, value in commands.items()}
    schedule = paired_schedule(spec.get("repetitions", 1), spec.get("seed", 0))
    timeout = _number(spec.get("timeout_seconds", 30), "timeout_seconds", positive=True)
    if timeout > 3600:
        raise ValueError("timeout capped at one hour")
    before_each, cleanup = spec.get("before_each"), spec.get("cleanup")
    for command in (before_each, cleanup):
        if command is not None:
            _argv(command)
    if "abort_on_invalid" in spec and type(spec["abort_on_invalid"]) is not bool:
        raise ValueError("abort_on_invalid must be Boolean")
    plan = {"schema_version": "1.0", "experiment_id": experiment_id, "schedule": schedule,
            "spec_sha256": hashlib.sha256(_canonical(dict(spec))).hexdigest(),
            "executed": False, "data_origin": spec["data_origin"],
            "interpretation": "harness output; scientific validity depends on the independent workload and oracle"}
    if not execute:
        return plan
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    destination = output / experiment_id
    destination.mkdir(exist_ok=False)  # never overwrite an existing experiment
    _write_json(destination / "spec.json", dict(spec))
    _write_json(destination / "plan.json", plan)
    runs = []
    pairs = []
    cleanup_result = None
    aborted = False
    try:
        for block in schedule:
            pair = {"replicate": block["replicate"], "order": block["order"], "arms": {}}
            for arm in block["order"]:
                if before_each is not None:
                    setup = run_command(before_each, timeout_seconds=timeout, expected_metrics=metrics)
                    _write_json(destination / f"replicate_{block['replicate']:04d}_{arm}_setup.json", setup)
                    if not setup["valid"]:
                        aborted = True
                        pair["setup_failure"] = setup
                        break
                result = run_command(parsed_commands[arm], timeout_seconds=timeout,
                                     expected_metrics=metrics, cwd=spec.get("cwd"))
                result.update({"replicate": block["replicate"], "arm": arm,
                               "run_id": f"{experiment_id}-{block['replicate']:04d}-{arm}"})
                runs.append(result)
                pair["arms"][arm] = result
                _write_json(destination / f"replicate_{block['replicate']:04d}_{arm}.json", result)
                if not result["valid"] and spec.get("abort_on_invalid", True):
                    aborted = True
                    break
            pair["valid"] = set(pair["arms"]) == {"baseline", "candidate"} and all(x["valid"] for x in pair["arms"].values())
            pairs.append(pair)
            if aborted:
                break
    finally:
        if cleanup is not None:
            cleanup_result = run_command(cleanup, timeout_seconds=timeout, expected_metrics=metrics)
            _write_json(destination / "cleanup.json", cleanup_result)
    result = {**plan, "executed": True, "aborted": aborted, "n_pairs": len(pairs),
              "n_valid_pairs": sum(p["valid"] for p in pairs), "pairs": pairs,
              "cleanup": cleanup_result,
              "cleanup_required": cleanup is None or not cleanup_result["valid"],
              "artifact_directory": str(destination.resolve())}
    _write_json(destination / "summary.json", result)
    return result
