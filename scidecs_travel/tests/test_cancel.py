# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestCancel(TravelCommon):

    def _trip(self, days=20, **vals):
        """A hotel that can still be cancelled, and a flight that nobody gives back."""
        return self.booking(self.service("hotel", 700, 1000, cancel_policy="until", free_until=self.day(5)), self.service("flight", 180, 200, basis="person"),
                            date_from=self.day(days), date_to=self.day(days + 4), **vals)

    def test_rules_by_date(self):
        for days, percent in ((100, 10), (45, 10), (44, 30), (30, 30), (29, 50), (15, 50), (14, 75), (7, 75), (6, 100), (0, 100), (-3, 100)):
            self.assertEqual(self.terms._percent(days), percent, days)
        text = self.terms._rule_text()
        self.assertEqual((len(text), text[0], text[1]), (5, "45 days or more before departure: 10%", "30 to 44 days before departure: 30%") if text[1].startswith("30") else
                         (5, "45 days or more before departure: 10%", "44 to 30 days before departure: 30%"))
        self.assertEqual(self.env["travel.terms"].create({"name": "None"})._percent(1), 0)

    def test_both_sides(self):
        """T28, T29: 20 days before, the hotel is still free for us, the flight is lost."""
        booking = self._trip()
        wizard = self.cancel(booking, reason="Ill")
        self.assertEqual((wizard.days, wizard.percent), (20, 50))
        self.assertEqual([(line.price, line.charge, line.supplier_charge) for line in wizard.line_ids], [(1000, 500, 0), (400, 400, 360)])
        self.assertEqual((wizard.charge, wizard.supplier, wizard.result, wizard.settle), (900, 360, 540, 900))
        wizard.action_cancel()
        self.assertEqual((booking.state, booking.amount_total, booking.own_cost, booking.profit, booking.cancel_reason), ("cancelled", 900, 360, 540, "Ill"))
        self.assertEqual([(line.kind, line.amount) for line in booking.instalment_ids], [("rest", 900)])
        with self.assertRaises(UserError):
            booking.service_ids[0].price_unit = 5
        with self.assertRaises(UserError):
            booking.adults = 1
        with self.assertRaises(UserError):
            booking.action_cancel()

    def test_invoiced_and_paid(self):
        """T30: credit note for the difference, then the refund."""
        booking = self._trip()
        invoice = booking._make_invoice()
        invoice.action_post()
        self.pay(booking, 1400)
        self.cancel(booking).action_cancel()
        self.env.invalidate_all()
        self.assertEqual((booking.amount_total, booking.balance, booking.to_invoice), (900, -500, True))
        credit = booking._make_invoice()
        self.assertEqual((credit.move_type, credit.amount_total), ("out_refund", 500))
        credit.action_post()
        self.env.invalidate_all()
        self.assertEqual(booking.balance, -500)
        wizard = self.pay(booking)
        self.assertEqual((wizard.amount, booking.balance, booking.amount_paid), (500, 0, 900))
        lines = self.env["account.move.line"].search([("partner_id", "=", self.customer.id), ("account_id.account_type", "=", "asset_receivable"), ("parent_state", "=", "posted")])
        self.assertAlmostEqual(sum(lines.mapped("balance")), 0)

    def test_not_invoiced_yet(self):
        booking = self._trip()
        self.cancel(booking).action_cancel()
        invoice = booking._make_invoice()
        self.assertEqual((invoice.move_type, invoice.amount_total), ("out_invoice", 900))
        self.assertIn("Cancellation charge", invoice.invoice_line_ids[0].name)

    def test_supplier_gives_money_back(self):
        booking = self._trip()
        self.post_bills(booking.service_ids)
        self.assertEqual(booking.own_cost, 1060)
        self.cancel(booking).action_cancel()
        self.assertEqual(booking.own_cost, 1060)  # until the credit note is here
        refund = self.post_bills(booking.service_ids)
        self.assertEqual((refund.move_type, refund.amount_total), ("in_refund", 700))
        self.assertEqual((booking.own_cost, booking.profit), (360, 540))

    def test_one_traveller_cancels(self):
        """T31: the price per person goes down, the charge of that person stays."""
        booking = self._trip(adults=3)
        self.assertEqual(booking.amount_total, 1600)
        people = [self.person(booking, self.traveller(name)) for name in ("Ana", "Ben", "Cleo")]
        wizard = self.cancel(booking, who="some", passenger_ids=[(6, 0, people[1].ids)])
        self.assertEqual((wizard.adults, len(wizard.line_ids), wizard.line_ids.charge, wizard.line_ids.supplier_charge), (1, 1, 200, 180))
        self.assertEqual(wizard.settle, 1600)
        wizard.action_cancel()
        self.assertEqual((booking.state, booking.adults, people[1].state), ("confirmed", 2, "cancelled"))
        self.assertEqual((booking.amount_total, booking.own_cost), (1000 + 400 + 200, 700 + 360 + 180))
        self.assertNotIn("entered by name", booking.warnings or "")
        # and later the others
        rest = self.cancel(booking)
        self.assertEqual(rest.settle, 500 + 400 + 200)
        rest.action_cancel()
        self.assertEqual(booking.amount_total, 1100)

    def test_part_of_a_group(self):
        tour = self.departure()
        booking = self.booking(departure_id=tour.id, adults=2, children=1)
        wizard = self.cancel(booking, who="some", adults=1)
        wizard.action_cancel()
        self.assertEqual((tour.people, booking.amount_total), (2, 500 + 300 + 50))  # 60 days before: 10 percent
        for vals in ({"adults": 0}, {"adults": 9}, {"adults": 1, "children": 1}, {"adults": -1}):
            with self.assertRaises(UserError):
                self.cancel(booking, who="some", **vals).action_cancel()
        self.cancel(booking).action_cancel()
        self.assertEqual((tour.people, tour.seats_left), (0, 20))

    def test_who_may_waive(self):
        """T32"""
        booking = self._trip()
        wizard = self.cancel(booking)
        wizard.line_ids[0].charge = 100
        with self.assertRaises(AccessError):
            wizard.action_cancel()
        wizard.line_ids[0].write({"charge": 100, "rule_charge": 100})  # what the screen sends is not trusted
        with self.assertRaises(AccessError):
            wizard.action_cancel()
        for vals in ({"by_agency": True}, {"date": self.day(-10)}):
            with self.assertRaises(AccessError):
                self.cancel(booking, **vals).action_cancel()
        with self.assertRaises(UserError):
            self.cancel(booking, user=self.manager, date=self.day(2)).action_cancel()
        generous = self.cancel(booking, user=self.manager)
        generous.line_ids[0].charge = 5000
        with self.assertRaises(UserError):
            generous.action_cancel()
        generous.line_ids[0].charge = 0
        generous.action_cancel()
        self.assertEqual(booking.amount_total, 400)

    def test_by_the_agency(self):
        booking = self._trip()
        wizard = self.cancel(booking, user=self.manager, by_agency=True)
        self.assertEqual((wizard.charge, wizard.supplier), (0, 360))
        wizard.action_cancel()
        self.assertEqual((booking.amount_total, booking.profit), (0, -360))

    def test_removed_line(self):
        wizard = self.cancel(self._trip())
        wizard.line_ids[0].unlink()
        with self.assertRaises(UserError):
            wizard.action_cancel()

    def test_open_again(self):
        booking = self._trip()
        self.cancel(booking).action_cancel()
        with self.assertRaises(AccessError):
            booking.with_user(self.consultant).action_reopen()
        booking.with_user(self.manager).action_reopen()
        self.assertEqual((booking.state, booking.amount_total, booking.service_ids.mapped("state")), ("draft", 1400, ["planned", "planned"]))
        booking.action_confirm()
