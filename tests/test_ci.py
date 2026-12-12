"""Exercise CI failure policy without skipping anything in the outer suite."""

import io
import unittest
from unittest.mock import patch

import run_ci


class CIResultTests(unittest.TestCase):
    def test_skip_and_missing_integration_each_fail_ci(self):
        def required():
            pass

        def skipped():
            raise unittest.SkipTest("missing dependency")

        runner = unittest.TextTestRunner(stream=io.StringIO(), resultclass=run_ci.CIResult)
        case = unittest.FunctionTestCase(required)
        with patch.object(run_ci, "REQUIRED", {case.id()}):
            self.assertTrue(runner.run(case).wasSuccessful())
            self.assertFalse(runner.run(unittest.TestSuite()).wasSuccessful())
            suite = unittest.TestSuite([case, unittest.FunctionTestCase(skipped)])
            self.assertFalse(runner.run(suite).wasSuccessful())
