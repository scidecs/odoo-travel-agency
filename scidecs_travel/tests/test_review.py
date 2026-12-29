# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from ..models import compat
from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestReview(TravelCommon):
    """Situations found by a second reader."""

    def _reverse(self, bill, factor=1.0):
        wizard = self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=bill.ids).create({"journal_id": bill.journal_id.id, "date": self.today})
        credit = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        for line in credit.invoice_line_ids:
            line.price_unit *= factor
        credit.invoice_date = self.today
        credit.action_post()
        self.env.invalidate_all()
        return credit

    # ------------------------------------------------------------------ cancelling
    def test_draft_costs_nothing(self):
        booking = self.booking(self.service("hotel", 700, 1000), self.service("flight", 100, 200), confirm=False, date_from=self.day(20), date_to=self.day(22))
        wizard = self.cancel(booking)
        self.assertEqual((wizard.percent, wizard.charge, wizard.supplier), (0, 0, 0))
        wizard.action_cancel()
        self.assertEqual((booking.state, booking.amount_total, booking.own_cost, booking.profit, booking.to_invoice, booking.to_bill), ("cancelled", 0, 0, 0, False, False))

    def test_draft_on_a_cancelled_departure(self):
        tour = self.departure()
        booking = self.booking(self.service("hotel", 50, 80), confirm=False, departure_id=tour.id)
        tour.with_user(self.manager).action_cancel()
        self.assertEqual((booking.state, booking.own_cost), ("cancelled", 0))

    def test_charges_are_for_managers(self):
        """T32: no way round the conditions."""
        booking = self.booking(self.service("flight", 180, 200, basis="person"), adults=3)
        with self.assertRaises(UserError):
            booking.adults = 2
        with self.assertRaises(AccessError):
            booking.terms_id = self.env.ref("scidecs_travel.terms_group")
        self.cancel(booking, who="some", adults=1).action_cancel()
        charge = booking.service_ids.filtered("is_charge")
        self.assertEqual(charge.price_unit, 200)
        with self.assertRaises(AccessError):
            charge.price_unit = 0
        with self.assertRaises(AccessError):
            charge.unlink()
        booking.adults = 4  # more people are no problem
        charge.with_user(self.manager).price_unit = 50
        self.assertEqual(booking.amount_total, 850)

    def test_reopened_without_those_who_left(self):
        booking = self.booking(self.service("flight", 180, 200, basis="person"), adults=3)
        people = [self.person(booking, self.traveller(name)) for name in ("Ana", "Ben", "Cleo")]
        self.cancel(booking, who="some", passenger_ids=[(6, 0, people[1].ids)]).action_cancel()
        self.cancel(booking).action_cancel()
        booking.with_user(self.manager).action_reopen()
        self.assertEqual([person.state for person in people], ["active", "cancelled", "active"])

    def test_papers_say_what_is_never_refunded(self):
        booking = self.booking(self.service("flight", 180, 200, name="Night flight"), self.service("hotel", 10, 20, name="Harbour hotel"))
        html = self.env["ir.actions.report"].with_user(self.consultant)._render_qweb_html("scidecs_travel.report_confirmation", booking.ids)[0].decode()
        self.assertIn("Never refunded", html)
        self.assertEqual(booking.service_ids._never_refunded(), ["Night flight"])

    # ------------------------------------------------------------------ supplier bills
    def test_refund_button_after_cancelling(self):
        booking = self.booking(self.service("hotel", 700, 1000, cancel_policy="free"))
        self.post_bills(booking.service_ids)
        self.assertFalse(booking.to_bill)
        self.cancel(booking).action_cancel()
        self.assertTrue(booking.to_bill)
        self.assertEqual(self.post_bills(booking.service_ids).move_type, "in_refund")
        self.assertEqual((booking.to_bill, booking.own_cost), (False, 0))

    def test_reversed_bill(self):
        booking = self.booking(self.service("hotel", 700, 1000, balance_by=self.day(9)))
        self._reverse(self.post_bills(booking.service_ids))
        self.assertEqual((booking.own_cost, booking.to_bill, booking.service_ids.billed, booking.service_ids.balance_left), (700, True, False, 700))
        self.post_bills(booking.service_ids, 0.9)
        self.assertEqual((booking.own_cost, booking.to_bill, booking.service_ids.billed), (630, False, True))

    def test_price_allowance_is_no_return(self):
        """The supplier gives 10 percent back: the service is still billed."""
        booking = self.booking(self.service("hotel", 700, 1000))
        self._reverse(self.post_bills(booking.service_ids), 0.1)
        self.assertEqual((booking.own_cost, booking.to_bill), (630, False))

    def test_more_people_after_the_bill(self):
        booking = self.booking(self.service("flight", 180, 200, basis="person"), adults=2)
        self.post_bills(booking.service_ids)
        booking.adults = 3
        self.assertEqual((booking.amount_total, booking.own_cost, booking.to_bill), (600, 540, True))
        bill = self.post_bills(booking.service_ids)
        self.assertEqual((bill.move_type, bill.amount_total, booking.own_cost, booking.to_bill), ("in_invoice", 180, 540, False))

    def test_one_leaves_after_the_bill(self):
        booking = self.booking(self.service("flight", 180, 200, basis="person", cancel_policy="until", free_until=self.day(-1), late_percent=50), adults=3)
        self.post_bills(booking.service_ids)
        self.cancel(booking, who="some", adults=1).action_cancel()
        self.assertEqual((booking.own_cost, booking.to_bill), (540, True))  # until the refund is here
        refund = self.post_bills(booking.service_ids)
        self.assertEqual((refund.move_type, refund.amount_total), ("in_refund", 90))
        self.assertEqual((booking.own_cost, booking.to_bill), (450, False))
        wizard = self.cancel(booking)
        self.assertEqual(wizard.supplier, 180 + 90)

    def test_group_cost_after_the_bill(self):
        tour = self.departure(services=[self.service("hotel", 100, basis="person")])
        self.booking(departure_id=tour.id, adults=2)
        self.post_bills(tour.service_ids)
        self.booking(departure_id=tour.id, adults=3)
        self.assertEqual(tour.cost, 500)

    # ------------------------------------------------------------------ dates and numbers
    def test_deposit_does_not_block(self):
        tour = self.departure(services=[self.service("hotel", 100, basis="person")])
        tour.service_ids.write({"deposit": 500, "deposit_by": self.day(3)})
        booking = self.booking(self.service("flight", 100, 150, basis="person", deposit=250, deposit_by=self.day(3)), adults=3)
        self.cancel(booking, who="some", adults=1).action_cancel()
        self.assertEqual(booking.service_ids.filtered(lambda service: not service.is_charge).deposit_left, 200)
        for deposit in (-1, 5000):
            with self.assertRaises(ValidationError):
                self.booking(self.service("hotel", 100, 150, deposit=deposit))

    def test_deposit_without_a_day(self):
        service = self.booking(self.service("hotel", 1000, 1500, deposit=200, balance_by=self.day(46))).service_ids
        self.assertEqual((service.deposit_left, service.balance_left), (0, 1000))

    def test_agreed_price_stays(self):
        booking = self.booking(self.service("hotel", 100, 133), confirm=False)
        booking.service_ids.cost_unit = 100
        booking.service_ids.price_unit = 133
        booking.action_confirm()
        booking.service_ids.cost_unit = 110
        self.assertEqual((booking.amount_total, booking.profit), (133, 23))

    def test_other_departure(self):
        first, second = self.departure(), self.departure(date_from=self.day(120), price_adult=900)
        booking = self.booking(departure_id=first.id)
        self.assertEqual(booking.amount_total, 1000)
        booking.departure_id = second
        self.assertEqual((booking.amount_total, booking.date_from, first.people, second.people), (1800, self.day(120), 0, 2))
        self.assertEqual(booking.instalment_ids.filtered(lambda line: line.kind == "rest").date, self.day(30 + 60))

    def test_package_changes_next_year(self):
        tour = self.departure()
        before = tour.date_to
        tour.package_id.days = 9
        self.assertEqual(tour.date_to, before)
        other = self.env["res.currency"].with_context(active_test=False).search([("id", "!=", tour.currency_id.id)], limit=1)
        with self.assertRaises(UserError):
            tour.package_id.currency_id = other

    def test_plan_moves_with_the_trip(self):
        booking = self.booking(self.service("hotel", 500, 1000))
        booking.write({"date_from": self.day(50), "date_to": self.day(54)})
        self.assertEqual(booking.instalment_ids.mapped("date"), [self.today, self.day(20)])

    def test_tax_after_the_invoice(self):
        tax = self.env["account.tax"].create({"name": "S10", "amount": 10, "type_tax_use": "sale", "company_id": self.company.id})
        booking = self.booking(self.service("hotel", 500, 1000)).with_user(self.manager)
        invoice = booking._make_invoice()
        with self.assertRaises(UserError):
            booking.service_ids.tax_ids = tax
        invoice.button_cancel()
        booking.service_ids.tax_ids = tax
        self.assertEqual((booking.amount_total, booking._make_invoice().amount_total), (1100, 1100))

    def test_contact_of_a_company(self):
        firm = self.env["res.partner"].create({"name": "Acme Travel Club", "is_company": True})
        person = self.env["res.partner"].create({"name": "Ana Weber", "parent_id": firm.id})
        booking = self.booking(self.service("hotel", 500, 1000), partner_id=person.id)
        self.pay(booking)
        invoice = booking._make_invoice()
        invoice.action_post()
        self.env.invalidate_all()
        self.assertEqual((invoice.amount_residual, booking.balance), (700, 700))

    def test_quotation_is_free_again(self):
        quote = self.env["travel.quote"].with_user(self.consultant).create({"partner_id": self.customer.id, "title": "Island", "date_from": self.day(60), "date_to": self.day(64),
                                                                            "option_ids": [(0, 0, {"name": "A", "service_ids": [(0, 0, self.service())]})]})
        quote.option_ids.action_accept()
        self.assertEqual(quote.state, "accepted")
        quote.booking_ids.with_user(self.manager).unlink()
        self.assertEqual((quote.state, quote.accepted_option_id.id), ("sent", False))
        quote.option_ids.action_accept()

    # ------------------------------------------------------------------ rights
    def test_visa_handler(self):
        booking = self.booking(self.service())
        self.person(booking, self.traveller())
        vals = {"booking_id": booking.id, "type_id": self.env.ref("scidecs_travel.visa_type_tourist").id}
        with self.assertRaises(UserError):
            self.env["travel.visa.start"].with_user(self.consultant).create(dict(vals, user_id=self.consultant.id)).action_start()
        visa = self.env["travel.visa"].with_context(tracking_disable=False).create({"booking_id": booking.id, "traveller_id": booking.passenger_ids.traveller_id.id, "type_id": vals["type_id"], "user_id": self.consultant.id})
        self.assertNotIn(self.consultant.partner_id, visa.message_partner_ids)
        visa.user_id = self.desk
        self.assertIn(self.desk.partner_id, visa.message_partner_ids)
        self.assertIn(self.desk, self.env["res.users"].search(visa._handler_domain()))
        self.assertNotIn(self.consultant, self.env["res.users"].search(visa._handler_domain()))

    def test_wizards_and_other_companies(self):
        booking = self.booking(self.service("hotel", 500, 1000))
        other = self.env["res.company"].create({"name": "Other Agency"})
        stranger = new_test_user(self.env, login="travel_stranger", groups="scidecs_travel.group_travel_consultant", company_id=other.id, company_ids=[(6, 0, other.ids)])
        for model, vals in (("travel.payment", {"journal_id": self.bank.id, "amount": 1}), ("travel.cancel", {}),
                            ("travel.visa.start", {"type_id": self.env.ref("scidecs_travel.visa_type_tourist").id, "user_id": self.desk.id})):
            with self.subTest(model=model), self.assertRaises(AccessError):
                self.env[model].with_user(stranger).create(dict(vals, booking_id=booking.id))
        fields_spec = {"booking_id": {}, "amount_total": {}, "amount": {}, "balance": {}}
        with self.assertRaises(AccessError):
            self.env["travel.payment"].with_user(stranger).onchange({"booking_id": booking.id}, ["booking_id"], fields_spec)
