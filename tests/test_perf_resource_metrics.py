"""Real process-counter semantics and WSL host fallback sensor parsing."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci import collect_perf_telemetry as telemetry


class ProcessMetricsTest(unittest.TestCase):
    def test_cpu_deltas_never_charge_prior_lifetime_or_reused_pid(self):
        collector = telemetry.ProcessDeltas()
        def sample(cpu, birth=10, time=0):
            return collector.sample([dict(pid=123, process_start_ticks=birth, process_cpu_seconds=cpu)], time)[0]
        self.assertNotIn("cpu_seconds_delta", sample(40, time=1))
        second = sample(44, time=3)
        self.assertEqual(second["cpu_seconds_delta"], 4)
        self.assertEqual(second["cpu_interval_percent"], 200)
        self.assertNotIn("cpu_seconds_delta", sample(1, birth=99, time=4))
        self.assertNotIn("cpu_seconds_delta", sample(.5, birth=99, time=5))
        collector.sample([], 6)
        self.assertNotIn("cpu_seconds_delta", sample(10, birth=99, time=7))

    def test_proc_own_cpu_excludes_child_cpu_and_reports_private_pss(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "17"
            folder.mkdir()
            # Original fields 14/15 = own utime/stime; 16/17 child counters must
            # not be counted again when both parent and child are sampled.
            tail = ["S"] + ["0"] * 49
            tail[11:15] = ["200", "50", "9999", "8888"]
            tail[19] = "12345"
            (folder / "stat").write_text("17 (name with ) parentheses) " + " ".join(tail))
            (folder / "smaps_rollup").write_text("Pss: 900 kB\nPrivate_Clean: 50 kB\nPrivate_Dirty: 600 kB\nPrivate_Hugetlb: 10 kB\n")
            values = telemetry._process_resources(17, root, clock_ticks=100)
            self.assertEqual(values["process_cpu_seconds"], 2.5)
            self.assertEqual(values["process_start_ticks"], 12345)
            self.assertEqual(values["pss_kib"], 900)
            self.assertEqual(values["private_kib"], 660)
            self.assertEqual(telemetry._process_resources(18, root, clock_ticks=100), {})

    def test_nonfinite_sensor_values_are_not_measurements(self):
        for value in (float("nan"), float("inf"), "NaN", "Infinity", "-inf %", True, None):
            self.assertIsNone(telemetry._as_number(value))


class WindowsGpuTest(unittest.TestCase):
    def test_pdh_sums_same_engine_across_processes_not_different_engines(self):
        rows = [dict(Kind="engine", InstanceName=f"pid_{pid}_luid_0x00000000_0x12345678_phys_0_eng_0_engtype_Compute", CookedValue=value)
                for pid, value in ((10, 35), (11, 45))]
        rows.extend([dict(Kind="engine", InstanceName="pid_10_luid_0x00000000_0x12345678_phys_0_eng_1_engtype_Copy", CookedValue=25),
                     dict(Kind="engine", InstanceName="pid_20_luid_0x00000000_0x87654321_phys_0_eng_0_engtype_Compute", CookedValue=20),
                     dict(Kind="memory", InstanceName="luid_0x00000000_0x12345678_phys_0", CookedValue=3 * 1024 ** 2),
                     dict(Kind="memory", InstanceName="luid_0x00000000_0x87654321_phys_0", CookedValue=99 * 1024 ** 2)])
        with patch.dict("os.environ", {}, clear=True):
            value = telemetry.parse_windows_gpu(json.dumps(rows))
        self.assertEqual(value["util_pct"], 80)
        self.assertEqual(value["mem_used_mb"], 3)
        self.assertEqual(value["source"], "windows-pdh")
        self.assertEqual(value["utilization_basis"], "busiest_engine_sum_all_windows_processes")
        self.assertNotIn("mem_total_mb", value)

    def test_memory_without_utilization_is_not_idle_gpu(self):
        self.assertIsNone(telemetry.parse_windows_gpu(json.dumps([
            dict(Kind="memory", InstanceName="luid_0x0_0x1_phys_0", CookedValue=1024)])))
        self.assertIsNone(telemetry.parse_windows_gpu("counter unavailable"))

    def test_windows_fallback_is_only_probed_on_wsl(self):
        with tempfile.TemporaryDirectory() as temporary:
            names = [entry[0] for entry in telemetry.gpu_sources(run=lambda *_args, **_kw: (0, "", ""), sysfs_root=Path(temporary), wsl=False)]
            self.assertNotIn("windows-pdh", names)
            names = [entry[0] for entry in telemetry.gpu_sources(run=lambda *_args, **_kw: (0, "", ""), sysfs_root=Path(temporary), wsl=True)]
            self.assertEqual(names[-1], "windows-pdh")


if __name__ == "__main__":
    unittest.main()
