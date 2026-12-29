# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestRights(TravelCommon):

    def test_no_role(self):
        booking = self.booking(self.service())
        traveller = self.traveller()
        tour = self.departure()
        quote = self.env["travel.quote"].create({"partner_id": self.customer.id})
        for record in (booking, booking.service_ids, booking.instalment_ids, traveller, traveller.passport_ids, tour, quote, self.terms, self.place):
            with self.subTest(model=record._name), self.assertRaises(AccessError):
                record.with_user(self.outsider).read(["display_name"])
        root = self.env.ref("scidecs_travel.menu_scidecs_travel_root")
        self.assertNotIn(root.id, self.env["ir.ui.menu"].with_user(self.outsider)._visible_menu_ids())

    def test_consultant_never_sees_a_passport(self):
        """T18"""
        booking, traveller = self.booking(self.service()), self.traveller()
        person = self.person(booking, traveller).with_user(self.consultant)
        self.assertEqual((person.passport_state, person.name), ("ok", "Nadia Rahman"))
        traveller = traveller.with_user(self.consultant)
        for name in ("birth_date", "nationality_id", "passport_ids", "visa_ids"):
            with self.subTest(field=name), self.assertRaises(AccessError):
                traveller.read([name])
        with self.assertRaises(AccessError):
            self.env["travel.passport"].with_user(self.consultant).search([]).read(["number"])
        with self.assertRaises(AccessError):  # not by searching either
            self.env["travel.traveller"].with_user(self.consultant).search([("passport_ids.number", "like", "N")])
        with self.assertRaises(AccessError):
            self.env["travel.visa"].with_user(self.consultant).search([]).read(["name"])

    def test_messages_do_not_leak(self):
        """The consultant who starts a visa doesn't follow it, and the booking log has no passport number."""
        booking = self.booking(self.service())
        self.person(booking, self.traveller())
        self.env["travel.visa.start"].with_user(self.consultant).with_context(tracking_disable=False).create({"booking_id": booking.id, "type_id": self.env.ref("scidecs_travel.visa_type_tourist").id, "user_id": self.desk.id}).action_start()
        visa = self.env["travel.visa"].search([("booking_id", "=", booking.id)])
        self.assertNotIn(self.consultant.partner_id, visa.message_partner_ids)
        self.assertNotIn("N0000001", " ".join(str(body) for body in booking.message_ids.mapped("body")))

    def test_visa_desk(self):
        """Passports and visas, but no money."""
        booking, traveller = self.booking(self.service()), self.traveller()
        visa = self.env["travel.visa"].create({"booking_id": booking.id, "traveller_id": traveller.id, "type_id": self.env.ref("scidecs_travel.visa_type_tourist").id}).with_user(self.desk)
        self.assertEqual((visa.booking_ref, visa.date_from), (booking.name, booking.date_from))
        traveller.with_user(self.desk).write({"birth_date": "1990-01-01", "passport_ids": [(0, 0, {"number": "B2", "valid_until": self.day(900)})]})
        self.assertEqual(len(traveller.passport_ids), 2)
        for record in (booking, booking.service_ids, booking.instalment_ids, self.terms):
            with self.subTest(model=record._name), self.assertRaises(AccessError):
                record.with_user(self.desk).read(["display_name"])

    def test_setup_is_for_managers(self):
        tour = self.departure(services=[self.service()])
        env = self.env(user=self.consultant)
        for record, vals in ((self.terms, {"deposit_percent": 0}), (self.terms.rule_ids[0], {"percent": 0}), (self.place, {"passport_months": 0}), (tour, {"price_adult": 1}), (tour.package_id, {"name": "X"}),
                             (self.type["hotel"], {"markup": 0}), (tour.service_ids, {"cost_unit": 0}), (tour.package_id.service_ids, {"cost_unit": 0}), (tour.package_id.day_ids, {"name": "X"})):
            with self.subTest(model=record._name), self.assertRaises(AccessError):
                record.with_env(env).write(vals)
        with self.assertRaises(AccessError):
            env["travel.service"].create(self.service(departure_id=tour.id))
        with self.assertRaises(AccessError):
            tour.service_ids.with_env(env).action_confirm()

    def test_fields_nobody_types(self):
        booking = self.booking(self.service("hotel", 100, 150))
        service, tour = booking.service_ids, self.departure()
        for user in (self.consultant, self.manager):
            for record, vals in ((booking, {"state": "done"}), (booking, {"amount_paid": 999}), (booking, {"balance": 0}), (booking, {"name": "X"}), (booking, {"cancelled_on": self.today}),
                                 (service, {"state": "cancelled"}), (service, {"cancel_charge": 1}), (service, {"invoiced": 1}), (service, {"cost": 1}), (service, {"is_fare": True}),
                                 (booking.instalment_ids, {"left": 0}), (tour, {"state": "done"})):
                with self.subTest(vals=vals), self.assertRaises(AccessError):
                    record.with_user(user).write(vals)
            with self.assertRaises(AccessError):  # the same through the booking
                booking.with_user(user).write({"service_ids": [(1, service.id, {"cancel_charge": 1})]})
        with self.assertRaises(AccessError):
            self.booking(self.service(), state="confirmed")
        sneaky = self.env["travel.booking"].with_user(self.consultant).with_context(default_state="done", default_amount_paid=500).create({"partner_id": self.customer.id})
        self.assertEqual((sneaky.state, sneaky.amount_paid), ("draft", 0))

    def test_service_stays_where_it_is(self):
        one, two = self.booking(self.service()), self.booking(self.service())
        with self.assertRaises(AccessError):
            one.service_ids.booking_id = two
        tour = self.departure()
        with self.assertRaises(AccessError):
            one.service_ids.write({"booking_id": False, "departure_id": tour.id})

    def test_two_companies(self):
        other = self.env["res.company"].create({"name": "Second Agency"})
        self.env.user.company_ids = [(4, other.id)]
        stranger = self._user("travel_other", "scidecs_travel.group_travel_manager", companies=other)
        booking, traveller, tour = self.booking(self.service()), self.traveller(), self.departure()
        self.person(booking, traveller)
        visa = self.env["travel.visa"].create({"booking_id": booking.id, "traveller_id": traveller.id, "type_id": self.env.ref("scidecs_travel.visa_type_tourist").id})
        quote = self.env["travel.quote"].create({"partner_id": self.customer.id, "option_ids": [(0, 0, {"name": "One", "service_ids": [(0, 0, self.service())]})], "day_ids": [(0, 0, {"name": "A"})]})
        enquiry = self.env["travel.enquiry"].create({"contact_name": "Ana", "next_step_on": self.today})
        self.env.flush_all()
        self.env.invalidate_all()
        for record in (booking, booking.service_ids, booking.instalment_ids, booking.passenger_ids, traveller, traveller.passport_ids, tour, tour.package_id, visa, visa.document_ids, quote,
                       quote.option_ids, quote.day_ids, quote.option_ids.service_ids, enquiry):
            with self.subTest(model=record._name):
                self.assertFalse(self.env[record._name].with_user(stranger).search([("id", "in", record.ids)]))
                with self.assertRaises(AccessError):
                    record.with_user(stranger).read(["display_name"])
        self.assertFalse(self.env["travel.deadline"].with_user(stranger).search([]))
        for model in ("travel.payment", "travel.cancel"):
            with self.subTest(model=model), self.assertRaises(AccessError):
                wizard = self.env[model].with_user(stranger).create(dict({"booking_id": booking.id}, **({"amount": 1, "journal_id": self.bank.id} if model == "travel.payment" else {})))
                wizard.action_pay() if model == "travel.payment" else wizard.action_cancel()
        # Conditions of one company are not seen in the other, and records of two companies don't mix
        self.terms.copy({"company_id": self.company.id, "name": "Ours"})
        self.assertNotIn("Ours", self.env["travel.terms"].with_user(stranger).search([]).mapped("name"))
        theirs = self.env["travel.booking"].with_company(other).create({"partner_id": self.customer.id, "company_id": other.id})
        self.assertEqual(theirs.currency_id, other.currency_id)
        with self.assertRaises(UserError):
            self.person(theirs, traveller)
        with self.assertRaises(UserError):
            theirs.departure_id = tour

    def test_company_of_a_new_record(self):
        other = self.env["res.company"].create({"name": "Second Agency"})
        both = self._user("travel_both", "scidecs_travel.group_travel_manager", companies=self.company | other)
        env = self.env(user=both, context=dict(self.env.context, allowed_company_ids=[other.id, self.company.id]))
        enquiry = env["travel.enquiry"].create({"contact_name": "Ana", "date_from": self.day(30)})
        self.assertEqual(enquiry.company_id, other)
        env = self.env(user=both, context=dict(self.env.context, allowed_company_ids=[self.company.id, other.id]))
        quote = env["travel.quote"].browse(enquiry.with_env(env).action_quote()["res_id"])
        self.assertEqual(quote.company_id, other)
        option = env["travel.option"].create({"quote_id": quote.id, "name": "One", "service_ids": [(0, 0, self.service())]})
        self.assertEqual(option.service_ids.company_id, other)
        option.action_accept()
        self.assertEqual(quote.booking_ids.company_id, other)
