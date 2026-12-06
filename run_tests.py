"""Temporary test runner. Delete after use."""
import sys, os, unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

OUTFILE = os.path.join(ROOT, "test_results.txt")
loader = unittest.TestLoader()
suite = loader.discover(start_dir=os.path.join(ROOT, "tests"), top_level_dir=ROOT)

with open(OUTFILE, "w", encoding="utf-8") as fh:
    runner = unittest.TextTestRunner(stream=fh, verbosity=2)
    result = runner.run(suite)

print(f"Ran {result.testsRun} | Failures {len(result.failures)} | Errors {len(result.errors)} | OK {result.wasSuccessful()}")
sys.exit(0 if result.wasSuccessful() else 1)
