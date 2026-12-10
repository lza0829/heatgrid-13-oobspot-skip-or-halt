# -*- coding: utf-8 -*-
"""13-oob 越界听边的确定性裁定测试（stdlib unittest，亦被 pytest 收集）。

全部走 build/normal/heat_solve（非 ASan），秒级完成；ASan 访存巡检由
scripts/run_asan_matrix.sh 与 ``python -m harness.oob --verify`` 负责。
可直接运行：``python3 -m unittest discover -s tests -v``
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import oob  # noqa: E402


def assert_within_tol(testcase: unittest.TestCase, err: float | None, tol: float = 1e-8) -> None:
    """csv_max_abs_diff 合法值可以是 0.0，不能用 ``err or 1e9`` 这类真值判断。"""
    testcase.assertIsNotNone(err, msg="reference 场差异未计算（形状/读取失败）")
    testcase.assertLessEqual(err, tol)


class PolicyResolutionTests(unittest.TestCase):
    def test_slug_and_chinese_axes_normalize(self):
        self.assertEqual(oob.normalize_policy("oob_skip"), oob.SKIP)
        self.assertEqual(oob.normalize_policy("OOB-SKIP"), oob.SKIP)
        self.assertEqual(oob.normalize_policy(" 越界：仍交场 "), oob.SKIP)
        self.assertEqual(oob.normalize_policy("axis 越界：仍交场"), oob.SKIP)
        self.assertEqual(oob.normalize_policy("oob_halt"), oob.HALT)
        self.assertEqual(oob.normalize_policy("整场拒"), oob.HALT)
        self.assertEqual(oob.normalize_policy("拒交"), oob.HALT)

    def test_unknown_token_raises(self):
        with self.assertRaises(ValueError):
            oob.normalize_policy("nonsense-edge")

    def test_selector_file_env_precedence(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in ("HEATGRID_OOB_POLICY", "HEATGRID_POLICY",
                         "OOB_POLICY", "HEATGRID_LISTEN_EDGE", "HEATGRID_POLICY_FILE"):
                os.environ.pop(name, None)
            selector = ROOT / "tests" / "_tmp_active.txt"
            try:
                selector.write_text("axis 整场拒\n", encoding="utf-8")
                os.environ["HEATGRID_POLICY_FILE"] = str(selector)
                self.assertEqual(oob.resolve_policy(None), oob.HALT)
                # 显式参数优先级最高
                self.assertEqual(oob.resolve_policy("oob_skip"), oob.SKIP)
            finally:
                selector.unlink(missing_ok=True)


class SkipEdgeMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = oob.run_oob_matrix(oob.SKIP)

    def test_matrix_conforms_and_isolation(self):
        self.assertTrue(self.matrix["ok"], msg=self.matrix["summary"])
        self.assertTrue(self.matrix["isolation_ok"])

    def test_one_legal_one_oob_delivers_and_drops_only_oob(self):
        c = self.matrix["cases"]["oob_one_legal"]
        self.assertTrue(c["terminal"])
        self.assertTrue(c["conformance_ok"])
        self.assertEqual(c["counted_coords"], [(8, 8)])
        self.assertEqual(c["dropped_coords"], [(16, 5)])
        assert_within_tol(self, c["csv_max_abs_diff"])
        self.assertFalse(c["rejected"])

    def test_both_oob_emits_cold_equivalent_terminal(self):
        c = self.matrix["cases"]["oob_both"]
        self.assertTrue(c["terminal"])
        self.assertTrue(c["conformance_ok"])
        self.assertEqual(c["counted_coords"], [])
        self.assertEqual(set(c["dropped_coords"]), {(-1, 7), (7, 16)})
        # reference.csv 正是无热斑推进终场
        assert_within_tol(self, c["csv_max_abs_diff"])

    def test_slot_isolation(self):
        iso = self.matrix["isolation"]
        self.assertTrue(iso["ok"], msg=str(iso))
        self.assertLessEqual(iso["slot_a_vs_own_ref_maxerr"], 1e-8)
        self.assertLessEqual(iso["slot_b_vs_own_ref_maxerr"], 1e-8)
        self.assertGreater(iso["slot_a_vs_slot_b_field_maxdiff"], 1e-6)


class HaltEdgeMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = oob.run_oob_matrix(oob.HALT)

    def test_both_oob_fixtures_have_no_legal_terminal(self):
        self.assertTrue(self.matrix["manifest_ok"])
        self.assertTrue(self.matrix["slice_ok"])
        self.assertEqual(
            self.matrix["slice_terminal"],
            {"oob_one_legal": False, "oob_both": False},
        )
        for name in oob.OOB_FIXTURES:
            c = self.matrix["cases"][name]
            self.assertFalse(c["terminal"])
            self.assertFalse(c["out_csv"] and Path(c["out_csv"]).is_file())
            self.assertTrue(c["rejected"])
            self.assertEqual(c["counted_coords"], [])
            self.assertTrue(c["manifest"] and c["manifest"].get("status") == "rejected_oob_halt")
            self.assertNotEqual(c["returncode"], 0)

    def test_all_legal_slots_still_deliver_under_halt(self):
        # halt 只在出现越界时拒交；坐标全合法的邻槽照常交场且对参考。
        for name in oob.SLOT_FIXTURES:
            c = self.matrix["slots"][name]
            self.assertTrue(c["terminal"], msg=name)
            self.assertTrue(c["conformance_ok"], msg=name)
            assert_within_tol(self, c["csv_max_abs_diff"])


class FlipToggleTests(unittest.TestCase):
    def test_flipping_edge_toggles_terminal_existence(self):
        skip = oob.run_oob_matrix(oob.SKIP)
        halt = oob.run_oob_matrix(oob.HALT)
        self.assertEqual(
            skip["slice_terminal"],
            {"oob_one_legal": True, "oob_both": True},
        )
        self.assertEqual(
            halt["slice_terminal"],
            {"oob_one_legal": False, "oob_both": False},
        )


class LegalControlTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / "data" / "fixtures" / "reference.csv").is_file(),
                         "root reference.csv missing")
    def test_root_baseline_green(self):
        r = oob.run_oob_case(oob.FIX, oob.SKIP, out_name="test_control_root")
        self.assertTrue(r["conformance_ok"], msg=r["summary"])
        self.assertTrue(r["terminal"])
        assert_within_tol(self, r["csv_max_abs_diff"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
