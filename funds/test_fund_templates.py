import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from accounts.models import Account
from funds.fund_templates import (
    advance_fund_template_dca,
    apply_filter_rules,
    compute_template_target_shares,
    distribute_integer_shares,
    sync_auto_fund_template_targets,
    sync_fund_template_targets,
)
from funds.funds import create_new_version
from funds.models import (
    Fund,
    FundHoldingsSnapshot,
    FundHoldingsSnapshotHolding,
    FundTemplate,
    FundVersion,
    FundVersionAllocation,
)
from funds.portfolio.models import Portfolio, PortfolioVersion
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.models import Ticker


class DistributeIntegerSharesTests(TestCase):
    def test_largest_remainder_sums_to_pool(self):
        weights = {
            "AAPL": Decimal("0.5333"),
            "MSFT": Decimal("0.4667"),
        }
        shares = distribute_integer_shares(weights, 1000)
        self.assertEqual(1000, sum(shares.values()))
        self.assertEqual(533, shares["AAPL"])
        self.assertEqual(467, shares["MSFT"])


class FilterRulesTests(TestCase):
    def test_sector_filter_excludes_empty_sector(self):
        raw = {"AAPL": Decimal("1")}
        with self.assertRaises(ValueError):
            apply_filter_rules(
                raw,
                {"sectors": ["Technology"]},
                {"AAPL": ""},
            )

    def test_min_weight_and_renormalize(self):
        raw = {
            "AAPL": Decimal("0.40"),
            "MSFT": Decimal("0.35"),
            "NVDA": Decimal("0.25"),
        }
        result = apply_filter_rules(
            raw,
            {"min_weight": "0.30"},
            {"AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology"},
        )
        self.assertEqual({"AAPL", "MSFT"}, set(result.keys()))
        self.assertAlmostEqual(float(sum(result.values())), 1.0, places=8)


class FundTemplateSyncTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="template-user",
            first_name="T",
            last_name="U",
            email="template@example.com",
        )
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.source_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Source",
        )
        self.derived_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Derived",
        )
        self.portfolio_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
        )
        self.source_version = FundVersion.objects.create(
            fund=self.source_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        self.derived_version = FundVersion.objects.create(
            fund=self.derived_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
            template_shift_percentage=20,
        )
        self.source_fund.active_version = self.source_version
        self.source_fund.save(update_fields=["active_version"])
        self.derived_fund.active_version = self.derived_version
        self.derived_fund.save(update_fields=["active_version"])
        self.aapl = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.msft = Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        self.nvda = Ticker.objects.create(symbol="NVDA", current_price=Decimal("10"))
        FundVersionAllocation.objects.create(
            version=self.source_version,
            ticker=self.aapl,
            shares=400,
        )
        FundVersionAllocation.objects.create(
            version=self.source_version,
            ticker=self.msft,
            shares=350,
        )
        FundVersionAllocation.objects.create(
            version=self.source_version,
            ticker=self.nvda,
            shares=250,
        )
        FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=self.aapl,
            shares=400,
        )
        FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=self.msft,
            shares=350,
        )
        self.template = FundTemplate.objects.create(
            owner=self.account,
            name="Tech large",
            derived_fund=self.derived_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
            weight_basis=FundTemplate.WeightBasis.ALLOCATION,
            filter_rules={"min_weight": "0.30"},
            template_shift_percentage=20,
        )

    def test_sync_targets_without_changing_planning_shares(self):
        planning_before = {
            row.ticker.symbol: row.shares
            for row in self.derived_version.allocations.all()
        }
        sync_fund_template_targets(self.template)
        self.derived_version.refresh_from_db()
        planning_after = {
            row.ticker.symbol: row.shares
            for row in self.derived_version.allocations.all()
        }
        self.assertEqual(planning_before, planning_after)
        targets = {
            row.ticker.symbol: row.target_shares
            for row in self.derived_version.allocations.all()
        }
        self.assertEqual(1000, sum(targets.values()))
        self.assertNotIn("NVDA", targets)

    def test_dca_glide_moves_toward_targets_without_exceeding_pool(self):
        sync_fund_template_targets(self.template)
        before = {
            row.pk: (row.shares, row.target_shares)
            for row in self.derived_version.allocations.all()
        }
        advance_fund_template_dca(self.derived_version)
        rows = list(self.derived_version.allocations.all())
        total_shares = sum(row.shares for row in rows)
        self.assertLessEqual(total_shares, self.derived_version.shares)
        moved = False
        for row in rows:
            start_shares, target = before[row.pk]
            if target == start_shares:
                continue
            gap_before = abs(target - start_shares)
            gap_after = abs(target - row.shares)
            self.assertLessEqual(gap_after, gap_before)
            if gap_after < gap_before:
                moved = True
        self.assertTrue(moved)

    def test_create_new_version_copies_target_shares_and_template_shift(self):
        sync_fund_template_targets(self.template)
        new_version = create_new_version(self.derived_version)
        self.assertEqual(20, new_version.template_shift_percentage)
        old_targets = {
            a.ticker.symbol: a.target_shares
            for a in self.derived_version.allocations.all()
        }
        new_targets = {
            a.ticker.symbol: a.target_shares for a in new_version.allocations.all()
        }
        self.assertEqual(old_targets, new_targets)

    def test_cash_sleeve_invests_fraction_of_pool(self):
        self.template.renormalize_mode = FundTemplate.RenormalizeMode.CASH_SLEEVE
        self.template.target_invested_percent = 50
        self.template.save(
            update_fields=["renormalize_mode", "target_invested_percent"]
        )
        sync_fund_template_targets(self.template)
        total_targets = sum(
            row.target_shares for row in self.derived_version.allocations.all()
        )
        self.assertEqual(500, total_targets)

    def test_brokerage_weight_basis_uses_position_value(self):
        holding = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Broker",
            number="1",
        )
        HoldingAccountPosition.objects.create(
            holding_account=holding,
            ticker=self.aapl,
            ticker_symbol="AAPL",
            quantity=Decimal("1"),
            cost_basis=Decimal("100"),
        )
        HoldingAccountPosition.objects.create(
            holding_account=holding,
            ticker=self.msft,
            ticker_symbol="MSFT",
            quantity=Decimal("9"),
            cost_basis=Decimal("900"),
        )
        self.template.weight_basis = FundTemplate.WeightBasis.BROKERAGE
        self.template.filter_rules = {}
        self.template.save(update_fields=["weight_basis", "filter_rules"])
        targets = compute_template_target_shares(self.template, self.derived_version)
        self.assertEqual(1000, sum(targets.values()))
        self.assertEqual(100, targets["AAPL"])
        self.assertEqual(900, targets["MSFT"])

    def test_dca_trim_keeps_planning_shares_within_pool(self):
        """
        ``_trim_excess_proposed`` can always lower non-negative proposed rows to
        zero, so the post-trim ``ValueError`` path is defensive only when
        proposed shares stay non-negative.
        """
        self.derived_version.shares = 100
        self.derived_version.template_shift_percentage = 100
        self.derived_version.save(update_fields=["shares", "template_shift_percentage"])
        FundVersionAllocation.objects.filter(version=self.derived_version).delete()
        FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=self.aapl,
            shares=40,
            target_shares=80,
        )
        FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=self.msft,
            shares=40,
            target_shares=80,
        )
        advance_fund_template_dca(self.derived_version)
        total = sum(row.shares for row in self.derived_version.allocations.all())
        self.assertLessEqual(total, self.derived_version.shares)


class FundTemplateAutoSyncTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="auto-sync-user",
            first_name="A",
            last_name="S",
            email="auto-sync@example.com",
        )
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.source_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Source",
        )
        self.derived_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Derived",
        )
        self.portfolio_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
        )
        self.source_version = FundVersion.objects.create(
            fund=self.source_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        self.derived_version = FundVersion.objects.create(
            fund=self.derived_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        self.source_fund.active_version = self.source_version
        self.source_fund.save(update_fields=["active_version"])
        self.derived_fund.active_version = self.derived_version
        self.derived_fund.save(update_fields=["active_version"])
        self.aapl = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        FundVersionAllocation.objects.create(
            version=self.source_version,
            ticker=self.aapl,
            shares=1000,
        )
        FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=self.aapl,
            shares=400,
        )
        self.auto_template = FundTemplate.objects.create(
            owner=self.account,
            name="Auto",
            derived_fund=self.derived_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
            auto_sync_targets=True,
        )
        self.skipped_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Manual only",
        )
        skipped_version = FundVersion.objects.create(
            fund=self.skipped_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        self.skipped_fund.active_version = skipped_version
        self.skipped_fund.save(update_fields=["active_version"])
        FundVersionAllocation.objects.create(
            version=skipped_version,
            ticker=self.aapl,
            shares=100,
            target_shares=0,
        )
        self.manual_template = FundTemplate.objects.create(
            owner=self.account,
            name="Manual",
            derived_fund=self.skipped_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
            auto_sync_targets=False,
        )

    def test_auto_sync_updates_only_enabled_templates(self):
        self.assertIsNone(self.auto_template.last_targets_synced_at)
        synced = sync_auto_fund_template_targets()
        self.assertEqual(1, synced)
        self.auto_template.refresh_from_db()
        self.manual_template.refresh_from_db()
        self.assertIsNotNone(self.auto_template.last_targets_synced_at)
        self.assertIsNone(self.manual_template.last_targets_synced_at)
        self.derived_version.refresh_from_db()
        self.skipped_fund.refresh_from_db()
        skipped_version = self.skipped_fund.active_version
        self.assertIsNotNone(skipped_version)
        self.assertEqual(
            1000,
            self.derived_version.allocations.get(ticker=self.aapl).target_shares,
        )
        self.assertEqual(
            0,
            skipped_version.allocations.get(ticker=self.aapl).target_shares,
        )

    def test_auto_sync_continues_after_one_template_fails(self):
        broken_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Broken derived",
        )
        broken_version = FundVersion.objects.create(
            fund=broken_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        broken_fund.active_version = broken_version
        broken_fund.save(update_fields=["active_version"])
        broken_template = FundTemplate.objects.create(
            owner=self.account,
            name="Broken",
            derived_fund=broken_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
            auto_sync_targets=True,
        )
        empty_source = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Empty source",
        )
        empty_version = FundVersion.objects.create(
            fund=empty_source,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        empty_source.active_version = empty_version
        empty_source.save(update_fields=["active_version"])
        broken_template.source_fund = empty_source
        broken_template.save(update_fields=["source_fund"])

        synced = sync_auto_fund_template_targets()
        self.assertEqual(1, synced)
        broken_template.refresh_from_db()
        self.auto_template.refresh_from_db()
        self.assertIsNone(broken_template.last_targets_synced_at)
        self.assertIsNotNone(self.auto_template.last_targets_synced_at)

    def test_auto_sync_continues_after_unexpected_exception(self):
        broken_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Except derived",
        )
        broken_version = FundVersion.objects.create(
            fund=broken_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        broken_fund.active_version = broken_version
        broken_fund.save(update_fields=["active_version"])
        broken_template = FundTemplate.objects.create(
            owner=self.account,
            name="Except",
            derived_fund=broken_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
            auto_sync_targets=True,
        )
        broken_pk = broken_template.pk
        real_sync = sync_fund_template_targets

        def sync_side_effect(template: FundTemplate):
            if template.pk == broken_pk:
                raise RuntimeError("simulated failure")
            return real_sync(template)

        with patch(
            "funds.fund_templates.sync_fund_template_targets",
            side_effect=sync_side_effect,
        ):
            synced = sync_auto_fund_template_targets()
        self.assertEqual(1, synced)
        broken_template.refresh_from_db()
        self.auto_template.refresh_from_db()
        self.assertIsNone(broken_template.last_targets_synced_at)
        self.assertIsNotNone(self.auto_template.last_targets_synced_at)


class ExternalSnapshotTemplateTests(TestCase):
    def test_external_snapshot_weights(self):
        account = Account.objects.create(
            username="snap",
            first_name="S",
            last_name="N",
            email="snap@example.com",
        )
        portfolio = Portfolio.objects.create(owner=account, name="P")
        derived = Fund.objects.create(owner=account, portfolio=portfolio, name="D")
        version = FundVersion.objects.create(
            fund=derived,
            active=True,
            shares=500,
        )
        derived.active_version = version
        derived.save(update_fields=["active_version"])
        aapl = Ticker.objects.create(symbol="AAPL")
        msft = Ticker.objects.create(symbol="MSFT")
        snapshot = FundHoldingsSnapshot.objects.create(
            owner=account,
            name="QQQ",
            as_of_date=datetime.date(2026, 1, 1),
        )
        FundHoldingsSnapshotHolding.objects.create(
            snapshot=snapshot,
            ticker=aapl,
            weight=Decimal("0.6"),
        )
        FundHoldingsSnapshotHolding.objects.create(
            snapshot=snapshot,
            ticker=msft,
            weight=Decimal("0.4"),
        )
        template = FundTemplate.objects.create(
            owner=account,
            name="From snapshot",
            derived_fund=derived,
            source_type=FundTemplate.SourceType.EXTERNAL_SNAPSHOT,
            holdings_snapshot=snapshot,
        )
        targets = compute_template_target_shares(template, version)
        self.assertEqual(500, sum(targets.values()))
        self.assertEqual(300, targets["AAPL"])
        self.assertEqual(200, targets["MSFT"])
