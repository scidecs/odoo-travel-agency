# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestSales(TravelCommon):

    def _quote(self, **vals):
        return self.env["travel.quote"].with_user(self.consultant).create(dict({"partner_id": self.customer.id, "title": "Island Week", "destination_id": self.place.id, "date_from": self.day(60),
                                                                                "date_to": self.day(66), "adults": 2, "children": 1, "terms_id": self.terms.id}, **vals))

    def test_enquiry_to_booking(self):
        """T1, T2, T6: a call becomes a quotation with two options, the second one a booking."""
        enquiry = self.env["travel.enquiry"].with_user(self.consultant).create({"contact_name": "Lena Brandt", "phone": "555 0111", "destination_id": self.place.id, "date_from": self.day(60),
                                                                                "date_to": self.day(66), "adults": 2, "children": 1, "budget": 5000})
        self.assertRegex(enquiry.name, r"^E\d+")
        quote = self.env["travel.quote"].browse(enquiry.action_quote()["res_id"]).with_user(self.consultant)
        self.assertEqual((enquiry.state, quote.partner_id.name, quote.people), ("quoted", "Lena Brandt", 3))
        self.assertEqual(quote.partner_id.phone, "555 0111")
        quote.day_ids = [(0, 0, {"number": 2, "name": "Boat Trip", "breakfast": True, "dinner": True})]
        self.assertEqual(quote.day_ids.date, self.day(61))
        with self.assertRaises(UserError):  # nothing to send yet
            quote.action_mark_sent()
        for name, cost in (("Three Stars", 100), ("Five Stars", 200)):
            self.env["travel.option"].with_user(self.consultant).create({"quote_id": quote.id, "name": name, "service_ids": [
                (0, 0, self.service("hotel", cost, nights=6, quantity=1)), (0, 0, self.service("flight", 300, basis="person"))]})
        cheap, best = quote.option_ids
        self.assertEqual(cheap.amount_total, 6 * 115 + 3 * 315)
        self.assertEqual(best.per_person, (6 * 230 + 3 * 315) / 3)
        self.assertEqual(best.profit, 6 * 30 + 3 * 15)
        quote.action_mark_sent()
        booking = self.env["travel.booking"].browse(best.with_user(self.consultant).action_accept()["res_id"])
        self.assertEqual((quote.state, quote.accepted_option_id, enquiry.state), ("accepted", best, "won"))
        self.assertEqual((booking.amount_total, booking.profit, booking.day_ids.name, booking.state), (best.amount_total, best.profit, "Boat Trip", "draft"))
        self.assertEqual(booking.service_ids.mapped("quantity"), [1, 3])
        with self.assertRaises(UserError):  # what the customer accepted stays as it is
            best.service_ids[0].with_user(self.consultant).price_unit = 1
        with self.assertRaises(UserError):
            quote.adults = 5
        with self.assertRaises(UserError):
            cheap.with_user(self.consultant).action_accept()

    def test_own_price_and_dates_reach_the_booking(self):
        quote = self._quote()
        option = self.env["travel.option"].with_user(self.consultant).create({"quote_id": quote.id, "name": "One", "service_ids": [(0, 0, self.service(
            "hotel", 100, price=133, nights=2, quantity=1, day=3, cancel_policy="until", free_until=self.day(40), deposit=50, deposit_by=self.day(5), balance_by=self.day(30), confirm_by=self.day(2)))]})
        option.action_accept()
        service = quote.booking_ids.service_ids
        self.assertEqual((service.price_unit, service.date, service.date_end), (133, self.day(62), self.day(64)))
        self.assertEqual((service.cancel_policy, service.free_until, service.deposit, service.deposit_by, service.balance_by, service.confirm_by),
                         ("until", self.day(40), 50, self.day(5), self.day(30), self.day(2)))

    def test_price_follows_people(self):
        quote = self._quote()
        option = self.env["travel.option"].with_user(self.consultant).create({"quote_id": quote.id, "name": "One", "service_ids": [
            (0, 0, self.service("activity", 10, 20, basis="person")), (0, 0, self.service("activity", 10, 5, basis="child")), (0, 0, self.service("transfer", 10, 70))]})
        self.assertEqual(option.amount_total, 3 * 20 + 5 + 70)
        quote.write({"adults": 4, "children": 0})
        self.assertEqual(option.amount_total, 4 * 20 + 70)

    def test_supplier_in_another_currency(self):
        """T3: cost in the supplier's currency, own rate, markup on top."""
        euro = self.env["res.currency"].with_context(active_test=False).search([("id", "!=", self.company.currency_id.id)], limit=1)
        euro.active = True
        booking = self.booking(self.service("hotel", 100, cost_currency_id=euro.id, rate=1.2, markup=10, nights=2), confirm=False)
        service = booking.service_ids
        self.assertTrue(service.foreign)
        self.assertAlmostEqual(service.price_unit, 132)
        self.assertAlmostEqual(booking.own_cost, 240)
        self.assertAlmostEqual(service.supplier_total, 200)
        self.assertAlmostEqual(booking.profit, 24)
        bill = self.post_bills(service)
        self.assertEqual((bill.currency_id, bill.amount_untaxed), (euro, 200))

    def test_package_in_a_quotation(self):
        """T4: days, texts and services come with the package."""
        package = self.env["travel.package"].create({"name": "Island Classic", "destination_id": self.place.id, "days": 5, "includes": "Breakfast", "day_ids": [(0, 0, {"number": 1, "name": "Arrival"})],
                                                     "service_ids": [(0, 0, self.service("hotel", 50, nights=4)), (0, 0, self.service("flight", 200, basis="person"))]})
        self.assertEqual(package.per_person, (4 * 57.5 + 2 * 210) / 2)
        quote = self._quote(title=False, destination_id=False, date_to=False, package_id=package.id)
        quote.action_add_option()
        self.assertEqual((quote.title, quote.destination_id, quote.date_to, quote.day_ids.name, quote.includes), ("Island Classic", self.place, self.day(64), "Arrival", "Breakfast"))
        self.assertEqual(quote.option_ids.amount_total, 4 * 57.5 + 3 * 210)
        self.assertFalse(quote.package_id)
        self.assertEqual(package.service_ids.mapped("quantity"), [1, 2])  # the package itself is unchanged
        quote.option_ids.action_copy_option()
        self.assertEqual(len(quote.option_ids), 2)
        self.assertEqual(quote.option_ids[1].amount_total, quote.option_ids[0].amount_total)

    def test_quotation_ends(self):
        """T5"""
        quote = self._quote(valid_until=self.day(-1), option_ids=[(0, 0, {"name": "One", "service_ids": [(0, 0, self.service())]})])
        self.assertTrue(quote.expired)
        quote.action_mark_sent()
        self.env.flush_all()
        row = self.env["travel.deadline"].with_user(self.consultant).search([("quote_id", "=", quote.id)])
        self.assertEqual((row.kind, row.late), ("quote", True))
        quote.action_lost()
        self.assertFalse(quote.expired)
        with self.assertRaises(UserError):
            quote.option_ids.action_accept()

    def test_send_by_email(self):
        quote = self._quote(option_ids=[(0, 0, {"name": "One", "service_ids": [(0, 0, self.service())]})])
        action = quote.action_send()
        self.assertEqual(quote.state, "draft")  # only opening the window sends nothing
        Compose = self.env["mail.compose.message"].with_user(self.consultant).with_context(**action["context"])
        message = Compose.create({})
        self.assertIn(quote.name, message.subject)
        message.action_send_mail()
        self.assertEqual(quote.state, "sent")
        booking = self.booking(self.service())
        action = booking.action_send()
        message = self.env["mail.compose.message"].with_user(self.consultant).with_context(**action["context"]).create({})
        self.assertIn(booking.name, message.subject)

    def test_lost_needs_a_reason(self):
        enquiry = self.env["travel.enquiry"].with_user(self.consultant).create({"contact_name": "Somebody"})
        with self.assertRaises(UserError):
            enquiry.action_lost()
        enquiry.lost_reason = "price"
        enquiry.action_lost()
        self.assertEqual((enquiry.state, enquiry.next_step_on), ("lost", False))
        enquiry.action_reopen()
        self.assertEqual(enquiry.state, "new")

    def test_bad_input(self):
        for vals in ({"adults": -1}, {"adults": 0, "children": 0}, {"date_from": self.day(5), "date_to": self.day(4)}):
            with self.assertRaises(ValidationError):
                self.booking(self.service(), confirm=False, **vals)
        for vals in ({"quantity": -1}, {"cost_unit": -5}, {"rate": 0}, {"late_percent": 120}, {"deposit": 500}, {"cancel_policy": "until"}, {"day": 0}):
            with self.assertRaises(ValidationError):
                self.booking(self.service("hotel", 100, **vals), confirm=False)
        with self.assertRaises(ValidationError):
            self.place.passport_months = 100
        with self.assertRaises(ValidationError):
            self.terms.deposit_percent = 120
        empty = self.booking(confirm=False)
        with self.assertRaises(UserError):
            empty.action_confirm()
        with self.assertRaises(UserError):
            self.booking(self.service(), date_from=False, date_to=False)

    def test_copy(self):
        """The same trip next year: prices are kept, dates of suppliers are not."""
        booking = self.booking(self.service("hotel", 100, 150, confirm_by=self.day(5), balance_by=self.day(9)))
        again = booking.copy({"date_from": self.day(400), "date_to": self.day(404)})
        self.assertEqual((again.state, again.amount_total, again.service_ids.state, again.service_ids.date), ("draft", 150, "planned", self.day(400)))
        self.assertFalse(again.service_ids.balance_by)
        self.assertNotEqual(again.name, booking.name)
        self.assertTrue(again.instalment_ids)
        free = self.booking(self.service("hotel", 100, cancel_policy="until", free_until=self.day(20)))
        self.assertTrue(free.copy())
        quote = self._quote(option_ids=[(0, 0, {"name": "One", "service_ids": [(0, 0, self.service())]})])
        self.assertEqual(quote.copy().option_ids.amount_total, quote.option_ids.amount_total)
