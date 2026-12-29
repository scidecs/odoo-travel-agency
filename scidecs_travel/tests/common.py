# -*- coding: utf-8 -*-
from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

from ..models import compat


class TravelCommon(AccountTestInvoicingCommon):
    """An agency with a consultant, a visa desk, a manager and somebody without a role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id,
                            compat.OWN_GROUPS_FIELD: [(4, cls.env.ref("scidecs_travel.group_travel_manager").id)]})
        env = cls.env
        cls.today = fields.Date.context_today(env.user)
        cls.consultant = cls._user("travel_consultant", "scidecs_travel.group_travel_consultant")
        cls.desk = cls._user("travel_desk", "scidecs_travel.group_travel_documents")
        cls.manager = cls._user("travel_manager", "scidecs_travel.group_travel_manager")
        cls.outsider = cls._user("travel_outsider", "base.group_user")
        cls.type = {name: env.ref("scidecs_travel.type_" + name) for name in ("flight", "hotel", "transfer", "activity", "package", "other")}
        cls.terms = env.ref("scidecs_travel.terms_standard")
        cls.place = env["travel.destination"].create({"name": "Test Island", "passport_months": 6})
        cls.customer, cls.hotel, cls.airline = env["res.partner"].create([{"name": "Nadia Rahman", "email": "nadia@example.com"}, {"name": "Test Hotel"}, {"name": "Test Air"}])
        cls.bank = cls.company_data["default_journal_bank"]

    @classmethod
    def _user(cls, login, *groups, companies=None):
        companies = companies or cls.company
        return new_test_user(cls.env, login=login, groups=",".join(groups), company_id=companies[0].id, company_ids=[(6, 0, companies.ids)], email="%s@example.com" % login)

    def day(self, number):
        return fields.Date.add(self.today, days=number)

    def service(self, kind="hotel", cost=100, price=None, **vals):
        """Values of one service; without ``price`` the markup of the kind decides."""
        values = {"type_id": self.type[kind].id, "name": kind.title(), "supplier_id": (self.airline if kind == "flight" else self.hotel).id, "cost_unit": cost}
        if price is not None:
            values["price_unit"] = price
        return dict(values, **vals)

    def booking(self, *services, user=None, confirm=True, **vals):
        """Two adults, 60 days from now, for five days."""
        Booking = self.env["travel.booking"].with_user(user or self.consultant)
        booking = Booking.create(dict({"partner_id": self.customer.id, "destination_id": self.place.id, "date_from": self.day(60), "date_to": self.day(64), "terms_id": self.terms.id,
                                       "service_ids": [(0, 0, values) for values in services]}, **vals))
        if confirm:
            booking.action_confirm()
        return booking

    def traveller(self, name="Nadia Rahman", valid=2000, company=None):
        return self.env["travel.traveller"].create({"name": name, "company_id": (company or self.company).id,
                                                    "passport_ids": [(0, 0, {"number": "N0000001", "valid_until": self.day(valid)})] if valid else []})

    def person(self, booking, traveller, **vals):
        return self.env["travel.passenger"].create(dict({"booking_id": booking.id, "traveller_id": traveller.id}, **vals))

    def departure(self, seats=20, services=(), **vals):
        package = self.env["travel.package"].create({"name": "Test Tour", "destination_id": self.place.id, "days": 4, "terms_id": self.terms.id,
                                                     "day_ids": [(0, 0, {"number": 1, "name": "Arrival"})], "service_ids": [(0, 0, values) for values in services]})
        return self.env["travel.departure"].create(dict({"package_id": package.id, "date_from": self.day(60), "seats": seats, "price_adult": 500, "price_child": 300, "price_infant": 50, "price_single": 100},
                                                        **vals))

    def cancel(self, booking, user=None, **vals):
        wizard = self.env["travel.cancel"].with_user(user or self.consultant).create(dict({"booking_id": booking.id}, **vals))
        return wizard

    def pay(self, booking, amount=None, user=None):
        vals = {"booking_id": booking.id, "journal_id": self.bank.id}
        if amount is not None:
            vals["amount"] = amount
        wizard = self.env["travel.payment"].with_user(user or self.consultant).create(vals)
        wizard.action_pay()
        self.env.invalidate_all()
        return wizard

    def post_bills(self, services, factor=1.0):
        moves = services.with_user(self.manager)._make_bills()
        for move in moves:
            move.invoice_date = self.today
            for line in move.invoice_line_ids:
                line.price_unit *= factor
            move.action_post()
        self.env.invalidate_all()
        return moves
