from __future__ import annotations

import subprocess
import sys
import unittest


TEST_TIMEOUT_SECONDS = 30


def main() -> int:
    suite = unittest.defaultTestLoader.discover(".", pattern="test*.py")
    test_ids: list[str] = []

    def collect(current: unittest.TestSuite | unittest.TestCase) -> None:
        if isinstance(current, unittest.TestSuite):
            for child in current:
                collect(child)
        else:
            test_ids.append(current.id())

    collect(suite)
    if not test_ids:
        print("No tests discovered.")
        return 1

    failures = 0
    for test_id in test_ids:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "unittest", test_id],
                check=False,
                capture_output=True,
                text=True,
                timeout=TEST_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            print(f"TIMEOUT ({TEST_TIMEOUT_SECONDS}s): {test_id}")
            failures += 1
            continue
        if result.returncode:
            print(f"FAIL: {test_id}")
            # Show failure diagnostics without echoing captured application output.
            print("The test process exited unsuccessfully; inspect the test locally for details.")
            failures += 1
        else:
            print(f"PASS: {test_id}")

    print(f"Ran {len(test_ids)} tests; failures/timeouts: {failures}.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
