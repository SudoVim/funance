from django.test import SimpleTestCase

from funance.reporting import UnknownReport, applications, report_for
from funds.portfolio.version_summary import portfolio_version_report


class ReportingCatalogTests(SimpleTestCase):
    def test_portfolio_version_is_registered(self):
        self.assertEqual(
            "funds.portfolio.version_summary:portfolio_version_report",
            applications()["portfolio_version"],
        )
        self.assertIs(report_for("portfolio_version"), portfolio_version_report)

    def test_unknown_application_names_the_registered_ones(self):
        with self.assertRaises(UnknownReport) as raised:
            report_for("missing")
        self.assertIn("portfolio_version", str(raised.exception))
