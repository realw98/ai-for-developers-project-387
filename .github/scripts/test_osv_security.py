import json
import tempfile
import unittest
from pathlib import Path

from osv_security import (
    extract_findings,
    finding_key,
    issue_marker,
    parse_agent_decision,
    result_status,
    validate_decisions,
)


def report_with_findings():
    return {
        "results": [
            {
                "source": {"path": "pnpm-lock.yaml", "type": "lockfile"},
                "packages": [
                    {
                        "package": {
                            "name": "sample-package",
                            "version": "1.2.3",
                            "ecosystem": "npm",
                        },
                        "vulnerabilities": [
                            {
                                "id": "GHSA-abcd-efgh-ijkl",
                                "aliases": ["CVE-2025-1234"],
                                "summary": "Sample vulnerability",
                                "references": [{"url": "https://osv.dev/GHSA-abcd-efgh-ijkl"}],
                            },
                            {
                                "id": "CVE-2025-1234",
                                "aliases": ["GHSA-abcd-efgh-ijkl"],
                            },
                        ],
                        "groups": [{"ids": ["CVE-2025-1234", "GHSA-abcd-efgh-ijkl"]}],
                    }
                ],
            }
        ]
    }


class ScanResultTests(unittest.TestCase):
    def test_exit_code_one_with_vulnerability_is_findings(self):
        with tempfile.TemporaryDirectory() as directory:
            report_file = Path(directory) / "report.json"
            report_file.write_text(json.dumps(report_with_findings()), encoding="utf-8")

            self.assertEqual(result_status(report_file, 1)[0], "findings")

    def test_zero_with_empty_results_is_clean(self):
        with tempfile.TemporaryDirectory() as directory:
            report_file = Path(directory) / "report.json"
            report_file.write_text('{"results":[]}', encoding="utf-8")

            self.assertEqual(result_status(report_file, 0)[0], "clean")

    def test_no_packages_has_its_own_status(self):
        with tempfile.TemporaryDirectory() as directory:
            report_file = Path(directory) / "report.json"
            report_file.write_text("", encoding="utf-8")

            self.assertEqual(result_status(report_file, 128)[0], "no-packages")

    def test_scanner_errors_are_not_findings(self):
        with tempfile.TemporaryDirectory() as directory:
            report_file = Path(directory) / "report.json"
            report_file.write_text("", encoding="utf-8")

            self.assertEqual(result_status(report_file, 129)[0], "scanner-error")

    def test_invalid_results_structure_is_a_scanner_error(self):
        with tempfile.TemporaryDirectory() as directory:
            report_file = Path(directory) / "report.json"
            report_file.write_text('{"results":[{"packages":null}]}', encoding="utf-8")

            self.assertEqual(result_status(report_file, 0)[0], "scanner-error")

    def test_report_and_exit_code_must_agree(self):
        with tempfile.TemporaryDirectory() as directory:
            report_file = Path(directory) / "report.json"
            report_file.write_text(json.dumps(report_with_findings()), encoding="utf-8")

            self.assertEqual(result_status(report_file, 0)[0], "scanner-error")


class FindingTests(unittest.TestCase):
    def test_alias_group_becomes_one_stable_finding(self):
        findings = extract_findings(report_with_findings())

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["id"], "GHSA-abcd-efgh-ijkl")
        self.assertEqual(findings[0]["versions"], ["1.2.3"])
        self.assertEqual(findings[0]["summaries"], ["Sample vulnerability"])
        self.assertEqual(
            findings[0]["key"],
            finding_key("npm", "sample-package", "GHSA-abcd-efgh-ijkl"),
        )

    def test_issue_marker_is_stable_and_machine_readable(self):
        key = finding_key("npm", "sample-package", "GHSA-abcd-efgh-ijkl")

        self.assertEqual(
            issue_marker(key),
            "<!-- osv-finding:%5B%22npm%22%2C%22sample-package%22%2C%22GHSA-abcd-efgh-ijkl%22%5D -->",
        )


class AgentDecisionTests(unittest.TestCase):
    def test_parses_json_from_markdown_fence(self):
        response = '```json\n{"findings":[]}\n```'

        self.assertEqual(parse_agent_decision(response), {"findings": []})

    def test_rejects_issue_number_not_in_existing_issue_set(self):
        finding = {
            "key": finding_key("npm", "sample-package", "GHSA-abcd-efgh-ijkl")
        }
        decision = {
            "findings": [
                {
                    "key": finding["key"],
                    "decision": "existing",
                    "issue_number": 999,
                }
            ]
        }

        with self.assertRaises(ValueError):
            validate_decisions(decision, [finding], [{"number": 123}])

    def test_rejects_incomplete_decision_list(self):
        finding = {
            "key": finding_key("npm", "sample-package", "GHSA-abcd-efgh-ijkl")
        }

        with self.assertRaises(ValueError):
            validate_decisions({"findings": []}, [finding], [])


if __name__ == "__main__":
    unittest.main()
