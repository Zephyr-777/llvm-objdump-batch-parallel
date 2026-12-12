import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from benchmark import chunks, equal_bytes, inventory, timed_report, verify_headers


class ExperimentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="objdump test ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scratch = self.root / "scratch"
        self.logs = self.root / "logs"
        self.scratch.mkdir()
        self.logs.mkdir()
        self.binary = self.root / "fake objdump"
        self.binary.write_text(
            '#!/usr/bin/env python3\n'
            'import sys, time\n'
            'for name in sys.argv[4:]:\n'
            '    if "slow" in name: time.sleep(0.08)\n'
            '    if "bad" in name:\n'
            '        print("bad file", file=sys.stderr); sys.exit(4)\n'
            '    print(f"{name}:\\tfile format TEST")\n',
            encoding="utf-8",
        )
        self.binary.chmod(0o700)

    def run_report(self, case, files, timeout=5):
        output = self.root / f"{case}.txt"
        result = timed_report(self.binary, self.root, files, case, timeout,
                              self.scratch, output, self.logs)
        return output, result

    def test_chunks_include_last_incomplete_batch(self):
        self.assertEqual(chunks(list(range(9)), 8), [list(range(8)), [8]])
        self.assertEqual(chunks([], 8), [])

    def test_equivalence_with_out_of_order_workers_and_spaces(self):
        files = ["./lib/01 slow.o"] + [f"./lib/{i:02d}.o" for i in range(2, 10)]
        oracle, _ = self.run_report("direct", files)
        for case, expected_launches in (("baseline", 9), ("parallel", 9), ("batch", 2), ("combined", 2)):
            with self.subTest(case=case):
                output, result = self.run_report(case, files)
                verify_headers(output, files)
                self.assertTrue(equal_bytes(output, oracle))
                self.assertEqual(result["launches"], expected_launches)

    def test_bad_file_logs_stderr_and_fails(self):
        with self.assertRaisesRegex(RuntimeError, "exit 4"):
            self.run_report("combined", ["./lib/bad.o"])
        self.assertIn("bad file", (self.logs / "0000.stderr").read_text())

    def test_timeout_is_not_a_success(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_report("direct", ["./lib/slow.o"], timeout=0.01)

    def test_inventory_rejects_empty_and_keeps_path(self):
        with self.assertRaisesRegex(ValueError, "no object files"):
            inventory(self.root, "lib")
        lib = self.root / "lib"
        lib.mkdir()
        (lib / "with space.o").write_bytes(b"payload")
        entry, = inventory(self.root, "lib")
        self.assertEqual(entry["path"], "./lib/with space.o")
        self.assertEqual(entry["bytes"], 7)
        self.assertEqual(len(entry["sha256"]), 64)

    def test_header_rejects_duplicate_or_wrong_order(self):
        files = ["./lib/a.o", "./lib/b.o"]
        output = self.root / "bad-order.txt"
        output.write_bytes(os.fsencode("./lib/b.o:\tfile format TEST\n./lib/a.o:\tfile format TEST\n"))
        with self.assertRaisesRegex(ValueError, "out of order"):
            verify_headers(output, files)


if __name__ == "__main__":
    unittest.main()
