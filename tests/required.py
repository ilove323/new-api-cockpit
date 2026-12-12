"""CI: a required suite must actually run and have no skips or expected failures.

Without arguments run the ordinary database matrix; the explicitly opt-in
fixtures are selected by name in their own jobs. Plain unittest discovery
continues to support partial local environments.
"""

from pathlib import Path
import sys
import unittest


SEPARATE = (
    "test_source_grants_database.",
    "test_runtime_image.",
    "test_account_mcp_sdk.",
    "test_image_receipts.ReceiptRedisIntegration.",
    "test_scope_reporting.SourceSchemaContractTest.",
)


def core_tests(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from core_tests(test)
        elif not test.id().startswith(SEPARATE):
            yield test


def main(names):
    if not __debug__:
        raise SystemExit("Run regression checks without -O")
    loader = unittest.defaultTestLoader
    if names:
        suite = loader.loadTestsFromNames(names)
    else:
        all_tests = loader.discover(str(Path(__file__).resolve().parent))
        suite = unittest.TestSuite(core_tests(all_tests))
    result = unittest.TextTestRunner(verbosity=2 if names else 1).run(suite)
    if result.skipped:
        for test, reason in result.skipped:
            print(f"Required test skipped: {test}: {reason}", file=sys.stderr)
    if (
        not result.testsRun
        or not result.wasSuccessful()
        or result.skipped
        or result.expectedFailures
    ):
        raise SystemExit("Required checks incomplete")


if __name__ == "__main__":
    main(sys.argv[1:])
