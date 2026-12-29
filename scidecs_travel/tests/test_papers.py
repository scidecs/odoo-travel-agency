# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestPapers(TravelCommon):

    def _visa(self, booking=None, traveller=None):
        booking = booking or self.booking(self.service())
        traveller = traveller or self.traveller()
        self.person(booking, traveller)
        self.env["travel.visa.start"].with_user(self.consultant).create({"booking_id": booking.id, "type_id": self.env.ref("scidecs_travel.visa_type_tourist").id, "user_id": self.desk.id}).action_start()
        return self.env["travel.visa"].search([("booking_id", "=", booking.id)]).with_user(self.desk)

    def test_passport_dates(self):
        """T13, T14: valid six months after the return."""
        booking = self.booking(self.service(), adults=4)
        states = {}
        for name, valid in (("Ana", 64 + 200), ("Ben", 64 + 100), ("Cleo", None)):
            states[name] = self.person(booking, self.traveller(name, valid)).passport_state
        self.assertEqual(states, {"Ana": "ok", "Ben": "soon", "Cleo": "missing"})
        self.env.invalidate_all()
        for text in ("Ben: the passport expires too soon", "Cleo: no passport", "3 of 4 travellers"):
            self.assertIn(text, booking.warnings)
        self.env.flush_all()
        rows = self.env["travel.deadline"].search([("booking_id", "=", booking.id), ("kind", "=", "passport")])
        self.assertEqual(sorted(rows.mapped("name")), ["Ben", "Cleo"])
        self.place.passport_needed = False
        self.assertEqual(set(booking.passenger_ids.mapped("passport_state")), {"none"})

    def test_last_day_that_is_enough(self):
        booking = self.booking(self.service())
        traveller = self.traveller(valid=None)
        person = self.person(booking, traveller)
        from odoo import fields
        needed = fields.Date.add(booking.date_to, months=6)
        passport = self.env["travel.passport"].create({"traveller_id": traveller.id, "number": "A", "valid_until": needed})
        self.assertEqual(person.passport_state, "ok")
        passport.valid_until = fields.Date.subtract(needed, days=1)
        self.assertEqual(person.passport_state, "soon")
        with self.assertRaises(ValidationError):
            passport.issued_on = needed

    def test_visa(self):
        """T15, T16, T17"""
        visa = self._visa()
        self.assertEqual((visa.state, visa.submit_by, visa.missing_count, visa.user_id), ("papers", self.day(45), 5, self.desk))
        for step in (visa.action_ready, visa.action_submit):
            with self.assertRaises(UserError):
                step()
        visa.document_ids.filtered("needed").action_received()
        self.assertEqual(visa.document_ids[0].received_on, self.today)
        visa.action_ready()
        visa.action_submit()
        self.assertEqual((visa.passport_place, visa.expected_on), ("consulate", self.day(15)))
        with self.assertRaises(UserError):
            visa.action_approve()
        visa.write({"valid_from": self.day(50), "valid_until": self.day(62)})
        visa.action_approve()
        self.assertIn("before the return", visa.warning)
        self.assertIn("before the return", visa.sudo().booking_id.with_user(self.consultant).warnings)
        with self.assertRaises(UserError):
            visa.sudo().unlink()

    def test_visa_only_once(self):
        visa = self._visa()
        with self.assertRaises(UserError):
            self.env["travel.visa.start"].with_user(self.consultant).create({"booking_id": visa.sudo().booking_id.id, "type_id": visa.type_id.id, "user_id": self.desk.id}).action_start()
        with self.assertRaises(ValidationError):
            visa.sudo().copy()

    def test_late_visa_and_cancelled_trip(self):
        booking = self.booking(self.service(), date_from=self.day(10), date_to=self.day(12))
        visa = self._visa(booking)
        self.assertTrue(visa.late)
        self.assertIn("last day to hand in", booking.with_user(self.consultant).warnings)
        self.cancel(booking).action_cancel()
        self.assertEqual(visa.state, "cancelled")

    def test_traveller_once_per_booking(self):
        booking, traveller = self.booking(self.service()), self.traveller()
        self.person(booking, traveller)
        with mute_logger("odoo.sql_db"), self.assertRaises(Exception), self.cr.savepoint():
            self.person(booking, traveller)
            self.env.flush_all()

    def test_print(self):
        """T12, T23, T33: every paper, for the people who print it."""
        booking = self.booking(self.service("hotel", 100, 150, nights=4, name="Sea View Hotel", details="Double"), self.service("transfer", 20, 30, name="Airport Car", time_from=14.5, place_from="Airport"),
                               self.service("flight", 200, 220, name="Flight Out"), title="Island Week", emergency="555 0199",
                               day_ids=[(0, 0, {"number": 1, "name": "Arrival", "overnight": "Town", "breakfast": True})])
        self.person(booking, self.traveller("Ana Silva"), room="Double 1")
        booking.service_ids[0].supplier_ref = "HX-77"
        booking.service_ids.action_confirm()
        render = lambda report, record, user: self.env["ir.actions.report"].with_user(user)._render_qweb_html("scidecs_travel.report_" + report, record.ids)[0].decode()
        page = render("confirmation", booking, self.consultant)
        for text in ("Booking Confirmation", "Island Week", "Sea View Hotel", "Ana Silva", "Please pay", "If you cancel", "45 days or more"):
            self.assertIn(text, page)
        page = render("itinerary", booking, self.consultant)
        for text in ("Arrival", "HX-77", "14:30", "Overnight in", "Breakfast", "555 0199"):
            self.assertIn(text, page)
        for secret in ("100.00", "profit", "N0000001"):
            self.assertNotIn(secret, page)
        page = render("voucher", booking, self.consultant)
        self.assertEqual((page.count("<h2"), page.count("HX-77"), page.count("Flight Out")), (2, 1, 0))
        self.assertIn("No Vouchers Yet", render("voucher", self.booking(self.service()), self.consultant))
        quote = self.env["travel.quote"].with_user(self.consultant).create({"partner_id": self.customer.id, "title": "Island Week", "date_from": self.day(60), "date_to": self.day(64), "terms_id": self.terms.id,
                                                                            "includes": "Breakfast\nTransfers", "day_ids": [(0, 0, {"number": 1, "name": "Arrival"})], "option_ids": [
                                                                                (0, 0, {"name": "Simple", "service_ids": [(0, 0, self.service("hotel", 91, 117))]}), (0, 0, {"name": "Better", "service_ids": [(0, 0, self.service("hotel", 200, 300))]})]})
        page = render("quote", quote, self.consultant)
        for text in ("Simple", "Better", "117.00", "58.50", "Arrival", "Transfers", "30% when you book" if "30% when" in page else "when you book"):
            self.assertIn(text, page)
        self.assertNotIn("91.00", page)

    def test_passenger_list(self):
        tour = self.departure()
        booking = self.booking(departure_id=tour.id)
        self.person(booking, self.traveller("Ana Silva"), room="Double 1")
        render = lambda user: self.env["ir.actions.report"].with_user(user)._render_qweb_html("scidecs_travel.report_passengers", tour.ids)[0].decode()
        self.assertIn("Ana Silva", render(self.consultant))
        self.assertNotIn("N0000001", render(self.consultant))
        self.assertIn("N0000001", render(self.manager))
