import io
import json
import unittest
from contextlib import redirect_stdout

from gpucost.cli import main
import os
import tempfile

from gpucost.core import GPU_PRICES, Replica, fleet_utilization, monthly_bill, parse_hourly, parse_utilization, what_if

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples", "average-day.csv")


class CostTests(unittest.TestCase):
    # Rows from the worked example in LavaMoon #1 (Llama 3.3 70B FP8 on 2x H100, $4.50/GPU-hr)
    def test_lavamoon_issue1_rows(self):
        cases = [
            (4200, 1.00, 0.60),
            (1800, 0.80, 1.74),
            (1800, 0.40, 3.47),
            (1800, 0.25, 5.56),
            (900, 1.00, 2.78),
        ]
        for tps, util, expected in cases:
            with self.subTest(tps=tps, util=util):
                cost = Replica(4.50, 2, tps, util).cost_per_million()
                self.assertAlmostEqual(cost, expected, places=2)

    def test_price_lever_from_issue1(self):
        self.assertAlmostEqual(Replica(2.50, 2, 1800, 0.40).cost_per_million(), 1.93, places=2)

    def test_parse_utilization(self):
        self.assertEqual(parse_utilization("0.6"), 0.6)
        self.assertEqual(parse_utilization("60"), 0.6)
        self.assertEqual(parse_utilization("60%"), 0.6)
        self.assertEqual(parse_utilization("1"), 1.0)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            Replica(4.5, 0, 1000, 0.5)
        with self.assertRaises(ValueError):
            Replica(4.5, 1, 0, 0.5)
        with self.assertRaises(ValueError):
            Replica(4.5, 1, 1000, 1.5)
        with self.assertRaises(ValueError):
            Replica(-1, 1, 1000, 0.5)

    def test_what_if_issue1(self):
        # Issue 1: from the 40% row, utilization to 80% beats price to $2.50
        rows = what_if(Replica(4.5, 2, 1800, 0.4), price=2.50, utilization=0.8)
        self.assertEqual([r[0] for r in rows], ["utilization", "price"])
        self.assertAlmostEqual(rows[0][1], 1.74, places=2)
        self.assertAlmostEqual(rows[1][1], 1.93, places=2)

    def test_what_if_only_given_levers(self):
        self.assertEqual(what_if(Replica(4.5, 2, 1800, 0.4)), [])
        rows = what_if(Replica(4.5, 2, 1800, 0.4), tps=3600)
        self.assertEqual(rows[0][0], "throughput")
        self.assertAlmostEqual(rows[0][2], 50.0)

    def test_monthly_bill(self):
        r = Replica(4.50, 2, 1800, 0.8)
        self.assertAlmostEqual(monthly_bill(r, 1e9), r.cost_per_million() * 1000)


class UtilizationTests(unittest.TestCase):
    # The sample from LavaMoon #2 and the Weekly Utilization sheet: 9 paid, 8 serving, mean 4,600 tok/s.
    def rows(self):
        with open(EXAMPLE, encoding="utf-8") as fh:
            return parse_hourly(fh.read(), None, None)

    def test_example_file(self):
        rows = self.rows()
        self.assertEqual(len(rows), 24)
        self.assertAlmostEqual(sum(r[0] for r in rows) / 24, 4600)
        self.assertEqual(max(r[0] for r in rows), 11500)

    def test_lavamoon_issue2_numbers(self):
        u = fleet_utilization(self.rows() * 7, 1800, 4.50, 2)
        self.assertEqual(u.hours, 168)
        self.assertAlmostEqual(u.allocation, 8 / 9)
        self.assertAlmostEqual(u.serving, 0.3194, places=4)
        self.assertAlmostEqual(u.fleet, 0.2840, places=4)
        self.assertAlmostEqual(u.gpu_cost, 13608)
        self.assertAlmostEqual(u.cost_per_million, 4.89, places=2)

    def test_fleet_matches_cost_formula(self):
        # Cost per 1M from the hourly data equals the four-number formula at fleet utilization.
        u = fleet_utilization(self.rows(), 1800, 4.50, 2)
        self.assertAlmostEqual(u.cost_per_million, Replica(4.50, 2, 1800, u.fleet).cost_per_million())

    def test_parse_hourly_defaults_and_errors(self):
        self.assertEqual(parse_hourly("1000\n\n2000 # note\n", 3, 2), [(1000, 3, 2), (2000, 3, 2)])
        with self.assertRaises(ValueError):
            parse_hourly("1000\n", None, None)
        with self.assertRaises(ValueError):
            parse_hourly("1000,2,2\nabc\n", None, None)
        with self.assertRaises(ValueError):
            fleet_utilization([], 1800, 4.5, 2)

    def test_gpu_prices(self):
        self.assertEqual(GPU_PRICES["H100"], 4.50)
        self.assertEqual(set(GPU_PRICES), {"H100", "H200", "B200", "A100", "L40S"})


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(list(args))
        return code, buf.getvalue()

    def test_text_output(self):
        code, out = self.run_cli("--price", "4.5", "--gpus", "2", "--tps", "1800", "--util", "80%")
        self.assertEqual(code, 0)
        self.assertIn("$1.74", out)

    def test_text_output_ranks_levers(self):
        code, out = self.run_cli("--price", "4.5", "--gpus", "2", "--tps", "1800", "--util", "40%",
                                 "--target-price", "2.5")
        self.assertEqual(code, 0)
        self.assertLess(out.index("utilization ->"), out.index("price ->"))

    def test_json_output(self):
        code, out = self.run_cli("--price", "4.5", "--gpus", "2", "--tps", "1800",
                                 "--util", "0.4", "--monthly-tokens", "1e9", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertAlmostEqual(data["cost_per_1m_output_tokens"], 3.4722, places=3)
        self.assertAlmostEqual(data["monthly_bill"], 3472.22, places=1)

    def test_bad_util_exit_code(self):
        import contextlib
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = self.run_cli("--price", "4.5", "--tps", "1800", "--util", "150%")
        # 150% parses to 1.5, which is rejected
        self.assertEqual(code, 2)

    def test_gpu_preset(self):
        code, out = self.run_cli("--gpu", "h100", "--gpus", "2", "--tps", "1800", "--util", "80%")
        self.assertEqual(code, 0)
        self.assertIn("$1.74", out)

    def test_price_or_gpu_required(self):
        import contextlib
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli("--tps", "1800")

    def test_hourly_mode(self):
        code, out = self.run_cli("--price", "4.5", "--gpus", "2", "--tps", "1800", "--hourly", EXAMPLE, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertAlmostEqual(data["fleet_utilization"], 0.284, places=3)
        self.assertAlmostEqual(data["cost_per_1m_output_tokens"], 4.8913, places=3)

    def test_hourly_mode_with_flags(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("1800\n900\n")
        try:
            code, out = self.run_cli("--price", "4.5", "--tps", "1800", "--hourly", fh.name, "--paid", "2", "--serving", "1")
        finally:
            os.unlink(fh.name)
        self.assertEqual(code, 0)
        self.assertIn("Fleet utilization: 37.5%", out)


if __name__ == "__main__":
    unittest.main()
