"""Missing host sensors must not kill collection or fabricate idle readings."""
from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci import collect_perf_telemetry as telemetry


class HostSensorsTest(unittest.TestCase):
    def test_missing_and_denied_host_files_are_unknown(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertIsNone(telemetry._proc_cpu(root))
            self.assertIsNone(telemetry._disk_bytes(root, root / "missing-sys-block"))
            self.assertTrue(all(value is None for value in telemetry._memory(root).values()))
            with patch.object(Path, "iterdir", side_effect=PermissionError("sysfs denied")):
                self.assertIsNone(telemetry._disk_bytes(root, root))
            with patch.object(Path, "read_text", side_effect=PermissionError("procfs denied")):
                self.assertIsNone(telemetry._proc_cpu(root))
                self.assertIsNone(telemetry._disk_bytes(root, root))
                self.assertEqual(telemetry._memory(root), {
                    "memtotal_kib": None, "memavailable_kib": None,
                    "swaptotal_kib": None, "swapfree_kib": None,
                })

    def test_cpu_requires_valid_host_ticks_and_counts_guest_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for invalid in ("", "cpu 1 2\n", "intr 1 2 3 4\n", "cpu 1 2 x 4\n", "cpu 1 2 -3 4\n"):
                (root / "stat").write_text(invalid)
                self.assertIsNone(telemetry._proc_cpu(root))
            (root / "stat").write_text("cpu 10 2 3 40 5 6 7 8 9 1\n")
            self.assertEqual(telemetry._proc_cpu(root), (81, 45))

    def test_memory_keeps_valid_zero_but_not_missing_or_malformed_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "meminfo").write_text("MemTotal: 123 kB\nMemAvailable: nope\nSwapTotal: 0 kB\nSwapFree: -1 kB\n")
            self.assertEqual(telemetry._memory(root), {
                "memtotal_kib": 123, "memavailable_kib": None,
                "swaptotal_kib": 0, "swapfree_kib": None,
            })
            (root / "meminfo").write_text("MemTotal: 123 MB\n")
            self.assertTrue(all(value is None for value in telemetry._memory(root).values()))

    def test_disk_requires_a_matching_device_and_preserves_sector_units(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocks = root / "block"
            blocks.mkdir()
            (root / "diskstats").write_text("8 0 sda 0 0 10 0 0 0 20 0 0 0 0\n")
            self.assertIsNone(telemetry._disk_bytes(root, blocks))
            (blocks / "sda").mkdir()
            self.assertEqual(telemetry._disk_bytes(root, blocks), (5120, 10240, (("8", "0", "sda"),)))
            (root / "diskstats").write_text("8 0 sda 0\n")
            self.assertIsNone(telemetry._disk_bytes(root, blocks))
            (root / "diskstats").write_text("8 0 sda 0 0 -1 0 0 0 20 0 0 0 0\n")
            self.assertIsNone(telemetry._disk_bytes(root, blocks))

    def test_loadavg_missing_denied_or_nonfinite_is_unknown(self):
        for error in (OSError("unavailable"), PermissionError("denied"), AttributeError("unsupported")):
            with patch.object(telemetry.os, "getloadavg", side_effect=error, create=True):
                self.assertIsNone(telemetry._loadavg())
        for invalid in ((float("nan"), 1, 2), (-1, 0, 0), (), None):
            with patch.object(telemetry.os, "getloadavg", return_value=invalid, create=True):
                self.assertIsNone(telemetry._loadavg())
        with patch.object(telemetry.os, "getloadavg", return_value=(0, 0, 0), create=True):
            self.assertEqual(telemetry._loadavg(), (0, 0, 0))


class HostDeltasTest(unittest.TestCase):
    def test_missing_sensors_reset_independently_and_recovery_reprimes(self):
        collector = telemetry.HostDeltas()
        self.assertIsNone(collector.sample((100, 40), (100, 200, ("sda",)), 0)["host_cpu_percent"])
        second = collector.sample((200, 90), (200, 400, ("sda",)), 2)
        self.assertEqual(second["host_cpu_percent"], 50)
        self.assertEqual(second["disk_read_bytes_per_second"], 50)
        self.assertEqual(second["disk_write_bytes_per_second"], 100)
        missing = collector.sample(None, (300, 600, ("sda",)), 4)
        self.assertIsNone(missing["host_cpu_percent"])
        self.assertEqual(missing["disk_read_bytes_per_second"], 50)
        recovering = collector.sample((400, 190), None, 6)
        self.assertIsNone(recovering["host_cpu_percent"])
        self.assertIsNone(recovering["disk_read_bytes_per_second"])
        recovering = collector.sample((500, 240), (500, 1000, ("sda",)), 8)
        self.assertEqual(recovering["host_cpu_percent"], 50)
        self.assertIsNone(recovering["disk_read_bytes_per_second"])
        idle = collector.sample((600, 340), (500, 1000, ("sda",)), 10)
        self.assertEqual(idle["host_cpu_percent"], 0)
        self.assertEqual(idle["disk_read_bytes_per_second"], 0)

    def test_resets_invalid_cpu_intervals_and_device_changes_are_unknown(self):
        collector = telemetry.HostDeltas()
        collector.sample((100, 40), (100, 200, ("sda",)), 0)
        reset = collector.sample((10, 4), (10, 20, ("sda",)), 1)
        self.assertIsNone(reset["host_cpu_percent"])
        self.assertIsNone(reset["disk_read_bytes_per_second"])
        invalid = collector.sample((20, 30), (20, 40, ("sdb",)), 2)
        self.assertIsNone(invalid["host_cpu_percent"])
        self.assertIsNone(invalid["disk_write_bytes_per_second"])
        unchanged = collector.sample((20, 30), (20, 40, ("sdb",)), 3)
        self.assertIsNone(unchanged["host_cpu_percent"])
        self.assertEqual(unchanged["disk_write_bytes_per_second"], 0)
        self.assertIsNone(collector.sample((30, 30), (30, 50, ("sdb",)), 3)["host_cpu_percent"])


class HostSamplerTest(unittest.TestCase):
    def run_sampler(self, cpu_readings):
        sample_count = len(cpu_readings) - 1
        clock = [0]

        def sleep(_seconds):
            clock[0] += 1
            if clock[0] >= sample_count:
                telemetry.STOP = True

        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            output = Path(temporary) / "host.jsonl"
            stack.enter_context(patch("sys.argv", ["sampler", "--output", str(output), "--interval", "1"]))
            stack.enter_context(patch.object(telemetry, "STOP", False))
            stack.enter_context(patch.object(telemetry.signal, "signal"))
            stack.enter_context(patch.object(telemetry.time, "monotonic", side_effect=lambda: clock[0]))
            stack.enter_context(patch.object(telemetry.time, "sleep", side_effect=sleep))
            stack.enter_context(patch.object(telemetry, "gpu_sources", return_value=[]))
            stack.enter_context(patch.object(telemetry, "_proc_cpu", side_effect=cpu_readings))
            stack.enter_context(patch.object(telemetry, "_disk_bytes", return_value=None))
            stack.enter_context(patch.object(telemetry, "_memory", return_value={"memavailable_kib": None}))
            stack.enter_context(patch.object(telemetry.os, "getloadavg", side_effect=OSError("unavailable"), create=True))
            stack.enter_context(patch.object(telemetry, "_linker_processes", return_value=[]))
            stack.enter_context(redirect_stdout(io.StringIO()))
            telemetry.main()
            return [json.loads(line) for line in output.read_text().splitlines()]

    def test_sampler_continues_with_missing_counters_and_averages_only_valid_cpu(self):
        rows = self.run_sampler([(100, 40), (200, 90), (300, 140), None, (400, 190), (500, 190)])
        samples, summary = rows[:-1], rows[-1]
        self.assertEqual([row["host_cpu_percent"] for row in samples], [None, 50, None, None, 100])
        self.assertTrue(all(row["loadavg"] is None for row in samples))
        self.assertTrue(all(row["disk_read_bytes_per_second"] is None for row in samples))
        self.assertEqual(summary["samples"], 5)
        self.assertEqual(summary["host_cpu_samples"], 2)
        self.assertEqual(summary["average_host_cpu_percent"], 75)

    def test_entirely_unavailable_cpu_is_not_an_idle_host(self):
        rows = self.run_sampler([None, None, None])
        self.assertEqual(rows[-1]["samples"], 2)
        self.assertEqual(rows[-1]["host_cpu_samples"], 0)
        self.assertIsNone(rows[-1]["average_host_cpu_percent"])


if __name__ == "__main__":
    unittest.main()
