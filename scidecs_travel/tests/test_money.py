# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestMoney(TravelCommon):

    def deadlines(self, booking, *kinds):
        self.env.flush_all()
        self.env.invalidate_all()
        rows = self.env["travel.deadline"].with_user(self.consultant).search([("booking_id", "=", booking.id)])
        return {(row.kind, row.date, row.amount) for row in rows if not kinds or row.kind in kinds}

    def test_payment_plan(self):
        """T24"""
        booking = self.booking(self.service("hotel", 500, 1000))
        self.assertEqual([(line.date, line.amount) for line in booking.instalment_ids], [(self.today, 300), (self.day(30), 700)])
        booking.service_ids.price_unit = 2000
        self.assertEqual(booking.instalment_ids.mapped("amount"), [600, 1400])
        near = self.booking(self.service("hotel", 500, 1000), date_from=self.day(20), date_to=self.day(22))
        self.assertEqual([(line.date, line.amount) for line in near.instalment_ids], [(self.today, 1000)])
        with self.assertRaises(ValidationError):
            near.instalment_ids = [(0, 0, {"name": "Second rest", "kind": "rest", "date": self.day(5)})]
        near.instalment_ids = [(0, 0, {"name": "Fixed", "kind": "fixed", "value": 250, "date": self.day(5)})]
        self.assertEqual(sorted(near.instalment_ids.mapped("amount")), [250, 750])

    def test_pay_before_the_invoice(self):
        """T25: money first, invoice later."""
        booking = self.booking(self.service("hotel", 500, 1000))
        wizard = self.pay(booking)
        self.assertEqual(wizard.amount, 300)
        self.assertEqual((booking.amount_paid, booking.balance), (300, 700))
        self.assertEqual(booking.instalment_ids.mapped("left"), [0, 700])
        self.assertEqual(self.deadlines(booking, "customer"), {("customer", self.day(30), 700)})
        invoice = self.env["account.move"].browse(booking.action_invoice()["res_id"])
        self.assertEqual((invoice.state, invoice.amount_total, invoice.partner_id), ("draft", 1000, self.customer))
        self.assertFalse(booking.to_invoice)
        with self.assertRaises(UserError):
            booking.action_invoice()
        invoice.action_post()
        self.env.invalidate_all()
        self.assertEqual((booking.amount_paid, invoice.amount_residual), (300, 700))
        self.pay(booking)
        self.assertEqual((booking.balance, invoice.amount_residual, booking.instalment_ids.mapped("left")), (0, 0, [0, 0]))

    def test_paid_on_the_invoice(self):
        """Payments that accounting registers on the invoice count too."""
        booking = self.booking(self.service("hotel", 500, 1000))
        invoice = booking.sudo()._make_invoice()
        invoice.action_post()
        self.env["account.payment.register"].with_context(active_model="account.move", active_ids=invoice.ids).create({"amount": 400, "journal_id": self.bank.id})._create_payments()
        self.env.invalidate_all()
        self.assertEqual((booking.amount_paid, booking.balance), (400, 600))

    def test_change_after_the_invoice(self):
        """T26: only the difference is invoiced."""
        booking = self.booking(self.service("hotel", 500, 1000))
        booking._make_invoice().action_post()
        booking.service_ids = [(0, 0, self.service("other", 20, 60, name="Extra luggage"))]
        self.assertTrue(booking.to_invoice)
        second = booking._make_invoice()
        self.assertEqual((second.move_type, second.amount_total, second.invoice_line_ids.name.split(",")[0]), ("out_invoice", 60, "Extra luggage"))
        second.action_post()
        booking.service_ids[0].price_unit = 900
        credit = booking._make_invoice()
        self.assertEqual((credit.move_type, credit.amount_total), ("out_refund", 100))
        credit.action_post()
        self.env.invalidate_all()
        self.assertEqual((booking.amount_total, booking.balance, booking.to_invoice), (960, 960, False))
        with self.assertRaises(UserError):
            booking.service_ids[0].unlink()

    def test_taxes_of_the_user(self):
        """T27: no tax comes with the app; the ones chosen for a kind are used on both sides."""
        self.assertFalse(self.env["travel.service.type"].search([]).sale_tax_ids)
        sale = self.env["account.tax"].create({"name": "S10", "amount": 10, "type_tax_use": "sale", "company_id": self.company.id})
        buy = self.env["account.tax"].create({"name": "P20", "amount": 20, "type_tax_use": "purchase", "company_id": self.company.id})
        self.type["hotel"].write({"sale_tax_ids": [(6, 0, sale.ids)], "purchase_tax_ids": [(6, 0, buy.ids)]})
        booking = self.booking(self.service("hotel", 100, 200, nights=2), self.service("flight", 50, 80))
        self.assertEqual((booking.amount_untaxed, booking.amount_tax, booking.amount_total), (480, 40, 520))
        self.assertEqual(booking.profit, 480 - 250)
        invoice = booking._make_invoice()
        self.assertEqual((invoice.amount_untaxed, invoice.amount_total), (480, 520))
        bills = self.post_bills(booking.service_ids)
        self.assertEqual(sorted(bills.mapped("amount_total")), [50, 240])
        self.assertEqual(booking.own_cost, 250)  # tax that can be claimed back is no cost

    def test_supplier_dates(self):
        """T19, T20: what the hotel wants and until when, less what was paid."""
        booking = self.booking(self.service("hotel", 100, 150, nights=10, deposit=200, deposit_by=self.day(3), balance_by=self.day(46), confirm_by=self.day(1), cancel_policy="until", free_until=self.day(40)))
        self.assertEqual(self.deadlines(booking, "confirm", "deposit", "balance", "free"),
                         {("confirm", self.day(1), 1000), ("deposit", self.day(3), 200), ("balance", self.day(46), 800), ("free", self.day(40), 1000)})
        booking.service_ids.action_confirm()
        self.assertFalse(self.deadlines(booking, "confirm"))
        bill = self.post_bills(booking.service_ids)
        self.assertEqual(bill.invoice_date_due, self.day(3))
        self.env["account.payment.register"].with_context(active_model="account.move", active_ids=bill.ids).create({"amount": 200, "journal_id": self.bank.id})._create_payments()
        self.assertEqual(self.deadlines(booking, "deposit", "balance"), {("balance", self.day(46), 800)})
        self.assertEqual(booking.service_ids.supplier_paid, 200)
        self.env["account.payment.register"].with_context(active_model="account.move", active_ids=bill.ids).create({"journal_id": self.bank.id})._create_payments()
        self.assertFalse(self.deadlines(booking, "deposit", "balance"))

    def test_one_bill_per_supplier(self):
        """T21, T22: three services, one bill; the posted bill is the cost."""
        booking = self.booking(self.service("hotel", 100, 150), self.service("transfer", 20, 30), self.service("activity", 30, 50), self.service("flight", 200, 220))
        bills = self.post_bills(booking.service_ids, 1.5)
        self.assertEqual(sorted((bill.partner_id.name, len(bill.invoice_line_ids), bill.amount_total) for bill in bills), [("Test Air", 1, 300), ("Test Hotel", 3, 225)])
        self.assertEqual((booking.own_cost, booking.profit), (525, 450 - 525))
        self.assertIn("makes a loss", booking.warnings)
        self.assertEqual((booking.bill_count, booking.to_bill), (2, False))
        with self.assertRaises(UserError):
            booking.action_bills()

    def test_draft_bill_is_no_cost_yet(self):
        booking = self.booking(self.service("hotel", 100, 150))
        booking.action_bills()
        self.assertEqual(booking.own_cost, 100)
        booking.service_ids.invoice_line_ids.sudo().move_id.button_cancel()
        self.assertTrue(booking.to_bill)

    def test_suppliers_want_money_before_the_customer_pays(self):
        """Our one thing: both sides of the booking, by date."""
        booking = self.booking(self.service("hotel", 800, 1000, balance_by=self.day(10)))
        self.assertIn("the suppliers want", booking.warnings)
        self.assertIn("300", booking.warnings)
        booking.instalment_ids[1].date = self.day(10)
        self.assertNotIn("the suppliers want", booking.warnings or "")
        booking.instalment_ids[1].date = self.day(11)
        self.assertIn("the suppliers want", booking.warnings)
        self.pay(booking, 800)
        self.assertNotIn("the suppliers want", booking.warnings or "")

    def test_free_cancellation_ends_before_the_customer_has_paid(self):
        booking = self.booking(self.service("hotel", 500, 1000, cancel_policy="until", free_until=self.day(20)))
        self.assertIn("free of charge until", booking.warnings)
        self.pay(booking, 1000)
        self.assertNotIn("free of charge until", booking.warnings or "")

    def test_payment_checks(self):
        booking = self.booking(self.service("hotel", 500, 1000))
        for amount in (0, -5):
            with self.assertRaises(UserError):
                self.pay(booking, amount)
        with self.assertRaises(UserError):
            self.env["travel.payment"].with_user(self.consultant).create({"booking_id": booking.id, "journal_id": self.company_data["default_journal_sale"].id, "amount": 5}).action_pay()
        self.pay(booking, 1200)  # too much: the rest goes back
        self.assertEqual(booking.balance, -200)
        with self.assertRaises(UserError):
            self.pay(booking, 300)
        self.pay(booking)
        self.assertEqual((booking.balance, booking.amount_paid), (0, 1000))
        with self.assertRaises(UserError):
            booking.partner_id = self.hotel

    def test_deleting(self):
        booking = self.booking(self.service(), confirm=False).sudo()
        self.pay(booking, 10)
        with self.assertRaises(UserError):
            booking.unlink()
        self.booking(self.service(), confirm=False).sudo().unlink()
        with self.assertRaises(UserError):
            self.booking(self.service()).sudo().unlink()

    def test_empty_database(self):
        """Nothing is entered yet: lists, reports and the nightly job still work."""
        self.env["travel.booking"]._cron_daily()
        self.assertFalse(self.env["travel.deadline"].search([]) & self.env["travel.deadline"].search([("booking_id", "!=", False)]))

    def test_every_night(self):
        over = self.booking(self.service(), date_from=self.day(-5), date_to=self.day(-1))
        near = self.booking(self.service("hotel", 10, 20, confirm_by=self.day(1)))
        far = self.booking(self.service("hotel", 10, 20, confirm_by=self.day(20)), terms_id=self.env.ref("scidecs_travel.terms_group").id)
        far.instalment_ids.date = self.day(30)
        tour = self.departure(date_from=self.day(-9))
        self.env["travel.booking"]._cron_daily()
        self.env["travel.booking"]._cron_daily()
        self.assertEqual((over.state, near.state, tour.state), ("done", "confirmed", "done"))
        self.assertEqual((len(near.activity_ids), len(far.activity_ids)), (1, 0))
        self.assertEqual(near.activity_ids.user_id, self.consultant)

    def test_report_in_company_currency(self):
        other = self.env["res.currency"].with_context(active_test=False).search([("id", "!=", self.company.currency_id.id)], limit=1)
        other.active = True
        self.env["res.currency.rate"].create({"currency_id": other.id, "name": self.day(-400), "rate": 2, "company_id": self.company.id})
        self.env["res.currency.rate"].search([("currency_id", "=", other.id), ("name", ">", self.day(-400))]).unlink()
        booking = self.booking(self.service("hotel", 50, 200, rate=2, markup=0), currency_id=other.id)
        self.assertEqual((booking.amount_total, booking.own_cost, booking.profit), (200, 100, 100))
        self.assertEqual((booking.sales_company, booking.profit_company), (100, 50))
