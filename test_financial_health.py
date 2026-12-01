"""Fictional offline regressions for the deterministic health monitor."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

import financial_health as health
from desk_verifier import Verifier, load_verifier_sources


class FinancialHealthTests(unittest.TestCase):
    def setUp(self):
        self.company = {"ticker": "FIC", "cik": "0000000123", "name": "Fictional Industries"}
        self.history = [
            {"accessionNumber": "0000000123-25-000001", "form": "10-K", "filingDate": "2026-02-01"},
            {"accessionNumber": "0000000123-24-000001", "form": "10-K", "filingDate": "2025-02-01"},
            {"accessionNumber": "0000000123-25-000002", "form": "10-Q", "filingDate": "2026-01-15"},
            {"accessionNumber": "0000000123-24-000002", "form": "10-Q", "filingDate": "2025-01-15"},
        ]
        self.facts = {
            "company": self.company, "currency": "USD",
            "current_period": {"start": "2025-01-01", "end": "2025-12-31"},
            "prior_period": {"start": "2024-01-01", "end": "2024-12-31"},
            "concepts": {
                "revenue": {"label": "Revenue", "current": self._fact("Revenues", 100, "10-K", "0000000123-25-000001", "2025-01-01", "2025-12-31"),
                            "prior": self._fact("Revenues", 80, "10-K", "0000000123-24-000001", "2024-01-01", "2024-12-31")},
                "operating_income": {"label": "Operating income", "current": self._fact("OperatingIncomeLoss", 25, "10-K", "0000000123-25-000001", "2025-01-01", "2025-12-31"),
                                     "prior": self._fact("OperatingIncomeLoss", 20, "10-K", "0000000123-24-000001", "2024-01-01", "2024-12-31")},
            },
        }
        self.raw = {"cik": 123, "entityName": "Fictional Industries", "facts": {"us-gaap": {}}}
        for name, value, period, accession, form in (
            ("AssetsCurrent", 200, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("LiabilitiesCurrent", 100, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("CashAndCashEquivalentsAtCarryingValue", 30, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("AccountsReceivableNetCurrent", 20, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("LongTermDebtNoncurrent", 20, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("LongTermDebtCurrent", 5, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("StockholdersEquity", 100, "2025-12-31", "0000000123-25-000002", "10-Q"),
            ("AssetsCurrent", 160, "2024-12-31", "0000000123-24-000002", "10-Q"),
            ("LiabilitiesCurrent", 100, "2024-12-31", "0000000123-24-000002", "10-Q"),
            ("CashAndCashEquivalentsAtCarryingValue", 25, "2024-12-31", "0000000123-24-000002", "10-Q"),
            ("AccountsReceivableNetCurrent", 15, "2024-12-31", "0000000123-24-000002", "10-Q"),
            ("LongTermDebtNoncurrent", 18, "2024-12-31", "0000000123-24-000002", "10-Q"),
            ("LongTermDebtCurrent", 2, "2024-12-31", "0000000123-24-000002", "10-Q"),
            ("StockholdersEquity", 90, "2024-12-31", "0000000123-24-000002", "10-Q"),
        ):
            self._add(name, value, period, accession, form)
        self._add("Revenues", 100, "2025-12-31", "0000000123-25-000001", "10-K", "2025-01-01")
        self._add("Revenues", 80, "2024-12-31", "0000000123-24-000001", "10-K", "2024-01-01")
        self._add("OperatingIncomeLoss", 25, "2025-12-31", "0000000123-25-000001", "10-K", "2025-01-01")
        self._add("OperatingIncomeLoss", 20, "2024-12-31", "0000000123-24-000001", "10-K", "2024-01-01")
        self._add("InterestExpenseNonoperating", 5, "2025-12-31", "0000000123-25-000001", "10-K", "2025-01-01")
        self._add("InterestExpenseNonoperating", 4, "2024-12-31", "0000000123-24-000001", "10-K", "2024-01-01")

    def _fact(self, tag, val, form, accn, start, end):
        return {"tag": "us-gaap:" + tag, "val": val, "unit": "USD", "form": form,
                "accn": accn, "start": start, "end": end, "filing_url": "https://example.invalid/" + accn}

    def _add(self, name, value, end, accession, form, start=None, *, unit="USD", filed=None):
        units = self.raw["facts"]["us-gaap"].setdefault(name, {"units": {}})["units"]
        rows = units.setdefault(unit, [])
        row = {"val": value, "end": end, "accn": accession, "form": form,
               "filed": filed or next(x["filingDate"] for x in self.history if x["accessionNumber"] == accession)}
        if start:
            row["start"] = start
        rows.append(row)

    def calculate(self, *, submissions=None):
        return health.calculate(self.raw, self.facts, self.history,
                                {"sic": "3571"} if submissions is None else submissions, self.company)

    def test_formulas_and_yoy_use_exact_periods(self):
        result = self.calculate()
        metrics = result["metrics"]
        self.assertEqual(metrics["current_ratio"]["current"]["value"], 2)
        self.assertEqual(metrics["quick_ratio"]["current"]["value"], .5)
        self.assertEqual(metrics["operating_margin"]["current"]["value"], .25)
        self.assertEqual(metrics["total_debt_equity"]["current"]["value"], .25)
        self.assertEqual(metrics["interest_coverage"]["current"]["value"], 5)
        self.assertEqual(metrics["current_ratio"]["current"]["period"], {"end": "2025-12-31"})
        self.assertEqual(metrics["operating_margin"]["current"]["period"], {"start": "2025-01-01", "end": "2025-12-31"})
        self.assertEqual(metrics["current_ratio"]["previous"]["period"], {"end": "2024-12-31"})
        self.assertEqual(metrics["current_ratio"]["current"]["direction"], "increased")

    def test_every_input_has_accession_form_period_unit_tag_and_source_value(self):
        scorecard = self.calculate()
        for row in scorecard["metrics"].values():
            for period in (row["current"], row["previous"]):
                if period:
                    for fact in period["inputs"].values():
                        if fact:
                            for field in ("accn", "form", "end", "unit", "currency", "tag", "source_value", "filing_url"):
                                self.assertIn(field, fact)

    def test_missing_required_input_is_na_with_reason(self):
        self.raw["facts"]["us-gaap"].pop("LongTermDebtCurrent")
        result = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(result["value"])
        self.assertIn("current_debt", result["reason"])

    def test_zero_liabilities_and_zero_interest_are_na(self):
        self.raw["facts"]["us-gaap"]["LiabilitiesCurrent"]["units"]["USD"][0]["val"] = 0
        self.raw["facts"]["us-gaap"]["InterestExpenseNonoperating"]["units"]["USD"][0]["val"] = 0
        metrics = self.calculate()["metrics"]
        self.assertIn("denominator is zero", metrics["current_ratio"]["current"]["reason"])
        self.assertIn("denominator is zero", metrics["interest_coverage"]["current"]["reason"])

    def test_zero_equity_is_na(self):
        self.raw["facts"]["us-gaap"]["StockholdersEquity"]["units"]["USD"][0]["val"] = 0
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("denominator is zero", row["reason"])

    def test_negative_equity_is_not_presented_as_a_leverage_ratio(self):
        self.raw["facts"]["us-gaap"]["StockholdersEquity"]["units"]["USD"][0]["val"] = -10
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("negative", row["reason"])

    def test_latest_amendment_supersedes_original_as_distinct_accession(self):
        accession = "0000000123-26-000003"
        self.history.append({"accessionNumber": accession, "form": "10-K/A", "filingDate": "2026-03-01"})
        self._add("Revenues", 110, "2025-12-31", accession, "10-K/A", "2025-01-01", filed="2026-03-01")
        self.facts["concepts"]["revenue"]["current"] = self._fact("Revenues", 110, "10-K/A", accession, "2025-01-01", "2025-12-31")
        result = self.calculate()
        fact = result["metrics"]["operating_margin"]["current"]["inputs"]["revenue"]
        self.assertEqual(fact["accn"], accession)
        self.assertEqual(fact["form"], "10-K/A")

    def test_conflicting_latest_accessions_are_rejected(self):
        accession = "0000000123-25-000009"
        self.history.append({"accessionNumber": accession, "form": "10-Q", "filingDate": "2026-01-15"})
        self._add("AssetsCurrent", 201, "2025-12-31", accession, "10-Q", filed="2026-01-15")
        row = self.calculate()["metrics"]["current_ratio"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("conflicting", row["reason"])

    def test_conflicting_debt_definitions_are_rejected(self):
        self._add("LongTermDebt", 30, "2025-12-31", "0000000123-25-000002", "10-Q")
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("does not reconcile", row["reason"])

    def test_broad_total_reconciles_but_is_not_added_to_components(self):
        self._add("LongTermDebt", 25, "2025-12-31", "0000000123-25-000002", "10-Q")
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertEqual(row["value"], .25)
        self.assertEqual(row["inputs"]["reported_total"]["tag"], "us-gaap:LongTermDebt")
        self.assertEqual(row["inputs"]["reported_total"]["val"], 25)

    def test_incompatible_component_accession_is_rejected(self):
        accession = "0000000123-26-000003"
        self.history.append({"accessionNumber": accession, "form": "10-Q", "filingDate": "2026-02-01"})
        self._add("LongTermDebtCurrent", 5, "2025-12-31", accession, "10-Q", filed="2026-02-01")
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("noncurrent_debt", row["reason"])

    def test_incompatible_component_date_and_unit_are_rejected(self):
        row = self.raw["facts"]["us-gaap"]["LongTermDebtCurrent"]["units"]["USD"][0]
        row["end"] = "2025-12-30"
        result = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(result["value"])
        self.assertIn("current_debt", result["reason"])
        row["end"] = "2025-12-31"
        self.raw["facts"]["us-gaap"]["LongTermDebtCurrent"]["units"].pop("USD")
        self._add("LongTermDebtCurrent", 5, "2025-12-31", "0000000123-25-000002", "10-Q", unit="EUR")
        result = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(result["value"])
        self.assertIn("current_debt", result["reason"])

    def test_convertible_debt_carrying_values_are_supported(self):
        facts = self.raw["facts"]["us-gaap"]
        facts.pop("LongTermDebtNoncurrent")
        facts.pop("LongTermDebtCurrent")
        self._add("ConvertibleDebtNoncurrent", 20, "2025-12-31", "0000000123-25-000002", "10-Q")
        self._add("ConvertibleDebtCurrent", 5, "2025-12-31", "0000000123-25-000002", "10-Q")
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertEqual(row["value"], .25)
        self.assertEqual(row["inputs"]["noncurrent_debt"]["tag"], "us-gaap:ConvertibleDebtNoncurrent")
        self.assertEqual(row["inputs"]["current_debt"]["tag"], "us-gaap:ConvertibleDebtCurrent")

    def test_overlapping_component_aliases_are_not_summed(self):
        self._add("ConvertibleDebtNoncurrent", 20, "2025-12-31", "0000000123-25-000002", "10-Q")
        row = self.calculate()["metrics"]["total_debt_equity"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("overlapping noncurrent", row["reason"])

    def test_exact_interest_expense_tag_and_annual_period_alignment(self):
        self._add("InterestExpenseNonoperating", 999, "2025-12-31",
                  "0000000123-25-000001", "10-K", "2024-12-31")
        row = self.calculate()["metrics"]["interest_coverage"]["current"]
        self.assertEqual(row["value"], 5)
        self.assertEqual(row["inputs"]["interest_expense"]["tag"],
                         "us-gaap:InterestExpenseNonoperating")
        self.assertEqual(row["inputs"]["interest_expense"]["start"], "2025-01-01")

    def test_interest_expense_zero_is_not_substituted(self):
        raw = self.raw["facts"]["us-gaap"]["InterestExpenseNonoperating"]["units"]["USD"][0]
        raw["val"] = 0
        row = self.calculate()["metrics"]["interest_coverage"]["current"]
        self.assertIsNone(row["value"])
        self.assertIn("denominator is zero", row["reason"])

    def test_financial_sector_has_explicit_comparability_exclusions(self):
        result = self.calculate(submissions={"sic": "6021"})
        for metric in result["metrics"].values():
            self.assertIsNone(metric["current"]["value"])
            self.assertIn("financial-sector", metric["current"]["reason"])

    def test_unknown_sector_classification_fails_closed(self):
        result = self.calculate(submissions={})
        self.assertFalse(result["sector_classification_available"])
        for metric in result["metrics"].values():
            self.assertIsNone(metric["current"]["value"])
            self.assertIn("SIC is unavailable", metric["current"]["reason"])

    def test_issuer_mismatch_fails_closed(self):
        raw = copy.deepcopy(self.raw)
        raw["cik"] = 999
        with self.assertRaisesRegex(ValueError, "issuer identity"):
            health.calculate(raw, self.facts, self.history, {"sic": "3571"}, self.company)

    def test_incompatible_currency_and_annual_period_do_not_mix(self):
        self.raw["facts"]["us-gaap"]["AccountsReceivableNetCurrent"]["units"].pop("USD")
        self._add("AccountsReceivableNetCurrent", 20, "2025-12-31", "0000000123-25-000002", "10-Q", unit="EUR")
        # A non-matching Step 4 revenue row is not accepted for the annual ratio.
        self.facts["concepts"]["revenue"]["current"]["start"] = "2024-12-01"
        scorecard = self.calculate()
        self.assertIsNone(scorecard["metrics"]["quick_ratio"]["current"]["value"])
        self.assertIsNone(scorecard["metrics"]["operating_margin"]["current"]["value"])

    def test_tampered_scorecard_input_is_rejected(self):
        expected = self.calculate()
        tampered = copy.deepcopy(expected)
        tampered["metrics"]["current_ratio"]["current"]["inputs"]["current_assets"]["val"] = 999
        with self.assertRaisesRegex(ValueError, "differs"):
            health.validate_scorecard(tampered, self.raw, self.facts, self.history, {"sic": "3571"}, self.company)

    def test_render_has_required_columns_provenance_and_no_composite_score(self):
        report = health.render_section(self.calculate())
        for column in ("Metric", "Current", "Previous", "Direction", "Interpretation",
                       "### Detailed evidence", "Current period:", "accession"):
            self.assertIn(column, report)
        self.assertIn("us-gaap:AssetsCurrent", report)
        self.assertIn("0000000123-25-000002", report)
        self.assertIn("Previous comparable period:", report)
        self.assertIn("us-gaap:AssetsCurrent = 160", report)
        self.assertNotIn("distress probability", report.lower())

    def test_presentation_cleanup_preserves_values_and_evidence(self):
        scorecard = self.calculate()
        before = copy.deepcopy(scorecard)
        report = health.render_section(scorecard)

        interpretation_lines = [line for line in report.splitlines()
                                if line.startswith("Interpretation:")]
        self.assertTrue(interpretation_lines)
        self.assertTrue(all(".." not in line for line in interpretation_lines))

        summary = next(line for line in report.splitlines()
                       if line.startswith("| Current Ratio |"))
        self.assertIn("| increased |", summary)
        self.assertNotIn("Direction:", report.split("### Detailed evidence", 1)[1].split("#### Quick Ratio", 1)[0]
                         .split("Previous comparable period:", 1)[1])
        for section in report.split("#### ")[1:]:
            if "Previous comparable period:" in section:
                previous_details = section.split("Previous comparable period:", 1)[1]
                self.assertNotIn("Direction:", previous_details)

        self.assertEqual(scorecard, before)
        self.assertEqual(scorecard["metrics"]["total_debt_equity"]["current"]["inputs"]["noncurrent_debt"],
                         before["metrics"]["total_debt_equity"]["current"]["inputs"]["noncurrent_debt"])
        self.assertIn("accession 0000000123-25-000002", report)
        self.assertIn("us-gaap:LongTermDebtNoncurrent = 20", report)

    def test_multiplier_rendering_is_valid_unicode_and_utf8(self):
        scorecard = self.calculate()
        original_formulas = dict(health.FORMULAS)
        original_value = scorecard["metrics"]["current_ratio"]["current"]["value"]
        report = health.render_report_record(scorecard)
        self.assertIn("2\u00D7", report)
        self.assertNotIn("\uFFFD", report)
        self.assertEqual(scorecard["metrics"]["current_ratio"]["current"]["value"], original_value)
        self.assertEqual(health.FORMULAS, original_formulas)
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "scorecard.md"
            with path.open("w", encoding="utf-8", newline="") as stream:
                stream.write(report)
            data = path.read_bytes()
            self.assertIn(b"2\xc3\x97", data)
            self.assertNotIn(b"\xef\xbf\xbd", data)
            self.assertEqual(data.decode("utf-8"), report)

    def _saved_run(self, folder):
        scorecard = self.calculate()
        (folder / "companyfacts.json").write_text(json.dumps(self.raw), encoding="utf-8")
        (folder / "facts.json").write_text(json.dumps(self.facts), encoding="utf-8")
        (folder / "financial_health.json").write_text(json.dumps(scorecard), encoding="utf-8")
        (folder / "filing_history.json").write_text(json.dumps(self.history), encoding="utf-8")
        (folder / "submissions.json").write_text(json.dumps({"sic": "3571"}), encoding="utf-8")
        (folder / "10-K.txt").write_text("Fictional filing source.\n", encoding="utf-8")
        payload = {"id": "financial_health", "record": {"kind": "financial_health", "scorecard": scorecard},
                   "source": {"file": "financial_health.json"}}
        compiled = ("Filings read: 10-K.txt (10-K 0000000123-25-000001)\n\n# FIC Equity Research\n\n"
                    + health.render_report_record(scorecard) + "\n")
        (folder / "compiled_report.md").write_text(compiled, encoding="utf-8")
        return payload

    def test_saved_report_loader_and_verifier_check_the_exact_scorecard(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            payload = self._saved_run(folder)
            sources = load_verifier_sources(folder)
            verifier = Verifier(object())
            _, checks = verifier.check_record(payload, health.render_section(sources["financial_health"]), sources)
            self.assertEqual(len(checks), 5)
            self.assertTrue(all(row["mark"] == "correct" for row in checks))
            self.assertTrue(all(row["financial_health"] for row in checks))

    def test_changed_scorecard_report_is_rejected_before_verification(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self._saved_run(folder)
            report = (folder / "compiled_report.md").read_text(encoding="utf-8")
            (folder / "compiled_report.md").write_text(report.replace("2\u00D7", "9\u00D7", 1), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Compiled financial health section"):
                load_verifier_sources(folder)

    def test_tampered_summary_direction_is_rejected_before_verification(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self._saved_run(folder)
            report = (folder / "compiled_report.md").read_text(encoding="utf-8")
            (folder / "compiled_report.md").write_text(
                report.replace("| increased |", "| decreased |", 1), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Compiled financial health section"):
                load_verifier_sources(folder)

    def test_changed_saved_companyfacts_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self._saved_run(folder)
            raw = json.loads((folder / "companyfacts.json").read_text(encoding="utf-8"))
            raw["facts"]["us-gaap"]["AssetsCurrent"]["units"]["USD"][0]["val"] = 999
            (folder / "companyfacts.json").write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "differ from SEC Company Facts"):
                load_verifier_sources(folder)


if __name__ == "__main__":
    unittest.main()
