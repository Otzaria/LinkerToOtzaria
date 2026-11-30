#!/usr/bin/env python3
"""Low-overhead host/GPU telemetry for long self-hosted linker runs."""
from __future__ import annotations

import argparse
import json
import math
import os
import signal
import subprocess
import time
from pathlib import Path


STOP = False


def _stop(_signum, _frame):
    global STOP
    STOP = True


def _proc_cpu(proc_root=Path("/proc")):
    """Cumulative host ticks, or None when the host counter is unavailable."""
    try:
        fields = (proc_root / "stat").read_text(encoding="ascii").splitlines()[0].split()
        if len(fields) < 5 or fields[0] != "cpu":
            return None
        # guest/guest_nice are already included in user/nice. Count them once.
        values = [int(value) for value in fields[1:9]]
        if any(value < 0 for value in values):
            return None
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        return sum(values), idle
    except (OSError, ValueError, IndexError):
        return None


def _memory(proc_root=Path("/proc")):
    keys = {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}
    result = {key.lower() + "_kib": None for key in keys}
    try:
        lines = (proc_root / "meminfo").read_text(encoding="ascii").splitlines()
    except (OSError, ValueError):
        return result
    for line in lines:
        key, _, value = line.partition(":")
        if key not in keys:
            continue
        try:
            fields = value.split()
            number = int(fields[0])
            result[key.lower() + "_kib"] = (
                number if number >= 0 and fields[1:] == ["kB"] else None
            )
        except (ValueError, IndexError):
            result[key.lower() + "_kib"] = None
    return result


def _disk_bytes(proc_root=Path("/proc"), sys_block=Path("/sys/block")):
    """Whole-device bytes and inventory; absent sensors are not an idle disk."""
    try:
        devices = {path.name for path in sys_block.iterdir()}
        read_sectors = 0
        written_sectors = 0
        inventory = []
        for line in (proc_root / "diskstats").read_text(encoding="ascii").splitlines():
            fields = line.split()
            if len(fields) < 3 or fields[2] not in devices:
                continue
            if len(fields) < 14:
                return None
            read, written = int(fields[5]), int(fields[9])
            if read < 0 or written < 0:
                return None
            read_sectors += read
            written_sectors += written
            inventory.append(tuple(fields[:3]))
        if not inventory:
            return None
        return read_sectors * 512, written_sectors * 512, tuple(sorted(inventory))
    except (OSError, ValueError):
        return None


def _loadavg():
    try:
        values = os.getloadavg()
        if len(values) == 3 and all(math.isfinite(value) and value >= 0 for value in values):
            return values
    except (OSError, AttributeError, NotImplementedError, TypeError, ValueError):
        pass
    return None


class HostDeltas:
    """Independent counter baselines; a missing sample breaks that sensor's span.

    The first reading after a gap/reset primes the baseline. It cannot describe
    the latest interval. A changed block-device inventory likewise starts anew.
    """

    def __init__(self):
        self.cpu = self.disk = self.monotonic = None

    def sample(self, cpu, disk, monotonic):
        elapsed = monotonic - self.monotonic if self.monotonic is not None else None
        result = {
            "interval_seconds": elapsed if elapsed is not None and elapsed > 0 else None,
            "host_cpu_percent": None,
            "disk_read_bytes_per_second": None,
            "disk_write_bytes_per_second": None,
        }
        if elapsed is not None and elapsed > 0:
            if cpu is not None and self.cpu is not None:
                total, idle = cpu[0] - self.cpu[0], cpu[1] - self.cpu[1]
                if total > 0 and 0 <= idle <= total:
                    result["host_cpu_percent"] = 100.0 * (total - idle) / total
            if disk is not None and self.disk is not None and disk[2] == self.disk[2]:
                read, written = disk[0] - self.disk[0], disk[1] - self.disk[1]
                if read >= 0 and written >= 0:
                    result["disk_read_bytes_per_second"] = read / elapsed
                    result["disk_write_bytes_per_second"] = written / elapsed
        self.cpu, self.disk, self.monotonic = cpu, disk, monotonic
        return result


def _process_io(pid):
    try:
        values = {}
        for line in Path(f"/proc/{pid}/io").read_text(encoding="ascii").splitlines():
            key, raw = line.split(":", 1)
            if key in {"read_bytes", "write_bytes"}:
                values[key] = int(raw)
        return values
    except (OSError, ValueError):
        return {}


def _process_resources(pid, proc_root=Path("/proc"), clock_ticks=None):
    """Own CPU counters (not children), bound to PID birth to avoid PID reuse.

    smaps_rollup is optional/permission dependent; missing is never reported as zero.
    The CPU delta between samples is a lower bound: short-lived unsampled children
    are deliberately not invented. Batch process_time counters complement it.
    """
    values = {}
    try:
        fields = (proc_root / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        ticks = clock_ticks or os.sysconf("SC_CLK_TCK")
        values.update(process_start_ticks=int(fields[19]),
                      process_cpu_seconds=(int(fields[11]) + int(fields[12])) / ticks)
    except (OSError, ValueError, IndexError):
        pass
    try:
        fields = {}
        for line in (proc_root / str(pid) / "smaps_rollup").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in {"Pss", "Private_Clean", "Private_Dirty", "Private_Hugetlb"}:
                fields[key] = int(value.split()[0])
        if "Pss" in fields:
            values["pss_kib"] = fields["Pss"]
        if "Private_Clean" in fields and "Private_Dirty" in fields:
            values["private_kib"] = sum(v for k, v in fields.items() if k.startswith("Private_"))
    except (OSError, ValueError, IndexError):
        pass
    return values


class ProcessDeltas:
    def __init__(self):
        self.previous = {}

    def sample(self, rows, monotonic):
        current = {}
        for row in rows:
            if not {"pid", "process_start_ticks", "process_cpu_seconds"} <= row.keys():
                continue
            key = (row["pid"], row["process_start_ticks"])
            current[key] = (monotonic, row["process_cpu_seconds"])
            old = self.previous.get(key)
            if old and monotonic > old[0] and row["process_cpu_seconds"] >= old[1]:
                delta = row["process_cpu_seconds"] - old[1]
                row["cpu_seconds_delta"] = delta
                row["cpu_interval_percent"] = 100 * delta / (monotonic - old[0])
        self.previous = current
        return rows


def _linker_processes():
    output = subprocess.check_output(
        ["ps", "-eo", "pid=,ppid=,pcpu=,rss=,comm=,args="],
        text=True,
        timeout=5,
    )
    names = ("link_books.py", "precompute_ner.py", "gunicorn", "mongod")
    rows = []
    for line in output.splitlines():
        if not any(name in line for name in names):
            continue
        parts = line.strip().split(None, 5)
        if len(parts) != 6:
            continue
        rows.append({
            "pid": int(parts[0]),
            "ppid": int(parts[1]),
            "cpu_percent": float(parts[2]),
            "cpu_percent_basis": "ps_lifetime_average_not_interval",
            "rss_kib": int(parts[3]),
            "command": parts[4],
            "args": parts[5][:300],
            **_process_io(int(parts[0])),
            **_process_resources(int(parts[0])),
        })
    return rows


# ── GPU telemetry ────────────────────────────────────────────────────────────
# Every sample of every audited cycle carried {"gpu":{"raw":""}} — 20/20 in run
# 34021656701 and 606/606 in 34016397157 (re-parsed from the stored artifacts; every
# other retained linker-perf run is 100% too) — so "was the card busy during NER?"
# could not be answered from telemetry at all.  Cause: `rocm-smi --json` exits 0 with an EMPTY
# stdout when the amdgpu kernel driver is absent (it prints `ERROR:root:Driver not
# initialized (amdgpu not found in modules)` on stderr), and the old probe fed that
# empty string to json.loads and stored the decode fallback, once per sample, forever.
# Reproduced verbatim on a ROCm-7.2 WSL2 userspace: rocm-smi exits 0 with an EMPTY
# stdout (the reason only on stderr), amd-smi exits 255 printing just its version
# banner, and /sys/class/drm holds no card* at all, because the GPU reaches a WSL2 VM
# through /dev/dxg instead of the amdgpu DRM driver.
#
# So: probe the known sources ONCE, in order, keep the first that returns a real
# number, and record that number in every sample.  If none answers, say so exactly
# ONCE — with the tool's own first stderr line — and omit the key from every later
# sample.  A source that answered at start-up and later stops is reported the same
# way: one line, then silence.  Never a hundred empty strings again.
GPU_PROBE_TIMEOUT_SECONDS = 8
SYSFS_DRM_ROOT = Path("/sys/class/drm")


def _number(value):
    """Integers stay integers; everything else keeps one decimal."""
    number = float(value)
    return int(number) if number.is_integer() else round(number, 1)


def _as_number(value):
    """Numeric value of a JSON/sysfs field, or None.  Tools quote their numbers and
    sometimes append the unit ("37", "37 %", "1234 MB"), so strip a trailing unit."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip().rstrip("%").strip()
        text = text.split()[0] if text.split() else ""
        try:
            number = float(text)
            return number if math.isfinite(number) else None
        except ValueError:
            return None
    return None


def _pick(fields, keys):
    for key in keys:
        if key in fields:
            number = _as_number(fields[key])
            if number is not None:
                return number
    return None


def _walk_number(payload, names):
    """First numeric value stored under any of ``names``, at any depth.  amd-smi wraps
    each metric in {"value": …, "unit": …} and nests it a few levels deep, so this is
    fed ONE device's entry at a time — over a whole multi-GPU payload it would answer
    for whichever device came first."""
    queue = [payload]
    while queue:
        node = queue.pop(0)
        if isinstance(node, dict):
            for key, value in node.items():
                if key in names:
                    number = _as_number(
                        value.get("value") if isinstance(value, dict) else value
                    )
                    if number is not None:
                        return number
                if isinstance(value, (dict, list)):
                    queue.append(value)
        elif isinstance(node, list):
            queue.extend(node)
    return None


def _first_line(text):
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:200]
    return ""


def _run_tool(command, timeout=GPU_PROBE_TIMEOUT_SECONDS):
    """Run one probe.  A missing binary is an ordinary outcome here, not an error:
    it comes back as a returncode and a reason like any other failed probe."""
    try:
        result = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return 127, "", f"{command[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{command[0]} timed out after {timeout}s"
    except (OSError, subprocess.SubprocessError) as error:
        return 127, "", f"{command[0]}: {type(error).__name__}: {error}"
    return result.returncode, result.stdout, result.stderr


def parse_rocm_smi(stdout):
    """rocm-smi --json → {"card0": {"GPU use (%)": "37", "VRAM Total Memory (B)": …}}."""
    try:
        payload = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    best = None
    for device, fields in sorted(payload.items()):
        if not isinstance(fields, dict):
            continue
        util = _pick(fields, ("GPU use (%)", "GPU Utilization (%)", "GPU use (%) "))
        if util is None:
            continue
        reading = {"source": "rocm-smi", "device": device, "util_pct": _number(util)}
        used = _pick(fields, ("VRAM Total Used Memory (B)",))
        total = _pick(fields, ("VRAM Total Memory (B)",))
        if used is not None:
            reading["mem_used_mb"] = _number(used / (1024 * 1024))
        if total is not None:
            reading["mem_total_mb"] = _number(total / (1024 * 1024))
        if best is None or reading["util_pct"] > best["util_pct"]:
            best = reading
    return best


def _amd_smi_device(entry, index, indexed):
    """The device name amd-smi states, else its position — never a guess."""
    if isinstance(entry, dict):
        gpu = entry.get("gpu")
        if type(gpu) is int:
            return f"gpu{gpu}"
        if isinstance(gpu, str) and gpu.strip():
            return gpu.strip()[:64]
    return f"gpu{index}" if indexed else None


def _amd_smi_entry(entry, index, indexed):
    util = _walk_number(entry, {"gfx_activity", "gfx_usage", "gpu_activity"})
    if util is None:
        return None
    reading = {"source": "amd-smi", "util_pct": _number(util)}
    device = _amd_smi_device(entry, index, indexed)
    if device is not None:
        reading["device"] = device
    used = _walk_number(entry, {"used_vram", "vram_used"})
    total = _walk_number(entry, {"total_vram", "vram_total"})
    if used is not None:
        reading["mem_used_mb"] = _number(used)
    if total is not None:
        reading["mem_total_mb"] = _number(total)
    return reading


def parse_amd_smi(stdout):
    """amd-smi metric --json → a per-GPU list or ``{"gpu_data": [...]}`` object.

    Per device, busiest wins — the same rule parse_rocm_smi, read_sysfs_gpu and
    parse_nvidia_smi apply.  Reading the whole payload at once answered for whichever
    device the walk reached first, so a run saturating gpu1 beside an idle gpu0 was
    recorded as 0% for its whole NER stage.  A payload that is not a list is treated
    as one device, which is what the walk already did for it.  Recent amd-smi
    releases wrap the same entries in ``gpu_data``; unwrap that list before choosing
    the busiest entry rather than walking the enclosing object as one fake device.
    """
    try:
        payload = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(payload, dict) and isinstance(payload.get("gpu_data"), list):
        entries = payload["gpu_data"]
        indexed = True
    else:
        entries = payload if isinstance(payload, list) else [payload]
        indexed = isinstance(payload, list)
    best = None
    for index, entry in enumerate(entries):
        if not isinstance(entry, (dict, list)):
            continue
        reading = _amd_smi_entry(entry, index, indexed)
        if reading is None:
            continue
        if best is None or reading["util_pct"] > best["util_pct"]:
            best = reading
    return best


def _sysfs_number(path):
    try:
        return _as_number(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None


def read_sysfs_gpu(root=SYSFS_DRM_ROOT):
    """The driver's own counter: /sys/class/drm/card*/device/gpu_busy_percent."""
    best = None
    try:
        busy_files = sorted(Path(root).glob("card*/device/gpu_busy_percent"))
    except OSError:
        return None
    for busy in busy_files:
        util = _sysfs_number(busy)
        if util is None:
            continue
        reading = {
            "source": "sysfs",
            "device": busy.parent.parent.name,
            "util_pct": _number(util),
        }
        used = _sysfs_number(busy.parent / "mem_info_vram_used")
        total = _sysfs_number(busy.parent / "mem_info_vram_total")
        if used is not None:
            reading["mem_used_mb"] = _number(used / (1024 * 1024))
        if total is not None:
            reading["mem_total_mb"] = _number(total / (1024 * 1024))
        if best is None or reading["util_pct"] > best["util_pct"]:
            best = reading
    return best


def parse_nvidia_smi(stdout):
    """--query-gpu=utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits."""
    best = None
    for index, line in enumerate((stdout or "").splitlines()):
        parts = [part.strip() for part in line.split(",")]
        if not parts or not parts[0]:
            continue
        util = _as_number(parts[0])
        if util is None:
            continue
        reading = {
            "source": "nvidia-smi",
            "device": f"gpu{index}",
            "util_pct": _number(util),
        }
        used = _as_number(parts[1]) if len(parts) > 1 else None
        total = _as_number(parts[2]) if len(parts) > 2 else None
        if used is not None:
            reading["mem_used_mb"] = _number(used)
        if total is not None:
            reading["mem_total_mb"] = _number(total)
        if best is None or reading["util_pct"] > best["util_pct"]:
            best = reading
    return best


def parse_windows_gpu(stdout):
    """WSL host PDH counters, labelled as busiest physical engine, not kernel time.

    Sum processes on each physical engine, then choose the busiest engine on the
    selected adapter. Taking max process utilization understates shared engines;
    summing *different* engines overstates utilization. Memory belongs to the same
    adapter. Windows-wide activity can include other applications, explicitly.
    """
    import re
    try:
        payload = json.loads(stdout.lstrip("\ufeff"))
    except (TypeError, ValueError):
        return None
    rows = payload if isinstance(payload, list) else [payload]
    engines, memory = {}, {}
    selected = os.environ.get("LINKER_WSL_GPU_DEVICE", "")
    for row in rows:
        if not isinstance(row, dict):
            continue
        instance = str(row.get("InstanceName", "")).lower()
        match = re.search(r"(luid_[^_]+_[^_]+_phys_\d+)", instance)
        value = _as_number(row.get("CookedValue"))
        if not match or value is None or value < 0:
            continue
        device = match.group(1)
        if selected and device != selected.lower():
            continue
        engine = re.search(r"_eng_(\d+)_", instance)
        if engine and str(row.get("Kind", "")) == "engine":
            key = (device, engine.group(1))
            engines[key] = engines.get(key, 0.0) + value
        elif row.get("Kind") == "memory":
            memory[device] = value
    if not engines:
        return None
    (device, engine), util = max(engines.items(), key=lambda pair: pair[1])
    result = {"source": "windows-pdh", "device": device, "engine": engine,
              "util_pct": _number(min(util, 100.0)),
              "utilization_basis": "busiest_engine_sum_all_windows_processes"}
    if device in memory:
        result["mem_used_mb"] = _number(memory[device] / (1024 * 1024))
    return result


def gpu_sources(run=_run_tool, sysfs_root=SYSFS_DRM_ROOT, wsl=None):
    """The probe order: the AMD tools this host is built around, then the driver's own
    sysfs counter, then nvidia-smi for a GPU runner that is not AMD at all."""
    def command_source(name, argv, parse):
        def read():
            code, out, err = run(argv)
            reading = parse(out)
            if reading is not None:
                return reading, None
            reason = _first_line(err)
            if not reason:
                reason = (
                    f"exited {code} with no output" if code
                    else "exited 0 but reported no GPU reading"
                )
            return None, f"{name}: {reason}"
        return name, read

    def sysfs_read():
        reading = read_sysfs_gpu(sysfs_root)
        if reading is not None:
            return reading, None
        return None, f"sysfs: no {sysfs_root}/card*/device/gpu_busy_percent"

    sources = [
        command_source(
            "rocm-smi",
            ["rocm-smi", "--showuse", "--showmeminfo", "vram", "--json"],
            parse_rocm_smi,
        ),
        command_source("amd-smi", ["amd-smi", "metric", "--json"], parse_amd_smi),
        ("sysfs", sysfs_read),
        command_source(
            "nvidia-smi",
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            parse_nvidia_smi,
        ),
    ]
    if wsl is None:
        wsl = Path("/dev/dxg").exists()
    if wsl:
        # Built-in Windows counters work when ROCm-for-WSL has no DRM/sysfs driver.
        # The command is fixed; no shell or input interpolation is involved.
        script = (
            "$ErrorActionPreference='Stop'; $r=@(); "
            "foreach($s in (Get-Counter '\\GPU Engine(*)\\Utilization Percentage').CounterSamples) "
            "{$r += @{Kind='engine';InstanceName=$s.InstanceName;CookedValue=$s.CookedValue}}; "
            "try {foreach($s in (Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage').CounterSamples) "
            "{$r += @{Kind='memory';InstanceName=$s.InstanceName;CookedValue=$s.CookedValue}}} catch {}; "
            "ConvertTo-Json -InputObject $r -Compress"
        )
        sources.append(command_source("windows-pdh", ["powershell.exe", "-NoProfile",
                               "-NonInteractive", "-Command", script], parse_windows_gpu))
    return sources


class GpuTelemetry:
    """One resolved GPU source, or one honest statement that there is none."""

    def __init__(self, sources):
        self._sources = list(sources)
        self._name = None
        self._read = None
        self._pending = None

    @property
    def source(self):
        return self._name

    def start(self):
        """Probe every source in order.  Returns the single line for the step log."""
        reasons = []
        for name, read in self._sources:
            reading, reason = read()
            if reading is not None:
                self._name, self._read = name, read
                device = reading.get("device")
                return (
                    f"gpu telemetry: source={name}"
                    + (f" device={device}" if device else "")
                    + f" util={reading['util_pct']}%"
                )
            reasons.append((name, reason))
        reason = next(
            (text for _, text in reasons if text), "no source reported a GPU"
        )
        self._pending = {
            "available": False,
            "reason": reason,
            "probed": [name for name, _ in reasons],
        }
        return f"gpu telemetry: unavailable ({reason})"

    def sample(self):
        """The sample's ``gpu`` value, or None to omit the key entirely."""
        if self._pending is not None:
            record, self._pending = self._pending, None
            return record
        if self._read is None:
            return None
        reading, reason = self._read()
        if reading is not None:
            return reading
        name, self._name, self._read = self._name, None, None
        return {
            "available": False,
            "source": name,
            "reason": reason or f"{name}: stopped reporting",
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval < 1:
        parser.error("--interval must be at least one second")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    gpu = GpuTelemetry(gpu_sources())
    # One line in the step log, so the GPU question is answerable from the log alone —
    # either which source is being recorded, or why no reading exists this run.
    print(gpu.start(), flush=True)
    host_deltas = HostDeltas()
    host_deltas.sample(_proc_cpu(), _disk_bytes(), time.monotonic())
    samples = 0
    cpu_samples = 0
    cpu_sum = 0.0
    process_deltas = ProcessDeltas()
    with output.open("a", encoding="utf-8") as stream:
        while not STOP:
            started = time.monotonic()
            current = _proc_cpu()
            current_disk = _disk_bytes()
            now = time.monotonic()
            host = host_deltas.sample(current, current_disk, now)
            try:
                processes = process_deltas.sample(_linker_processes(), now)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                process_deltas.sample([], now)
                processes = [{"error": f"{type(error).__name__}: {error}"}]
            record = {
                "type": "sample",
                "unix": time.time(),
                "logical_cpu_count": os.cpu_count(),
                "run_id": os.environ.get("GITHUB_RUN_ID"),
                "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
                "linker_commit": os.environ.get("GITHUB_SHA"),
                "loadavg": _loadavg(),
                **host,
                **_memory(),
                "processes": processes,
            }
            gpu_record = gpu.sample()
            if gpu_record is not None:
                record["gpu"] = gpu_record
            stream.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            samples += 1
            if host["host_cpu_percent"] is not None:
                cpu_sum += host["host_cpu_percent"]
                cpu_samples += 1
            STOP_WAIT = args.interval - (time.monotonic() - started)
            if STOP_WAIT > 0:
                time.sleep(STOP_WAIT)
        stream.write(json.dumps({
            "type": "summary",
            "unix": time.time(),
            "samples": samples,
            "host_cpu_samples": cpu_samples,
            "average_host_cpu_percent": cpu_sum / cpu_samples if cpu_samples else None,
            "gpu_source": gpu.source,
        }, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
