# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import formatLang


class TravelTrip(models.AbstractModel):
    """What an enquiry, a quotation and a booking have in common."""
    _name = "travel.trip"
    _description = "Trip"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self.env.company.currency_id)
    destination_id = fields.Many2one("travel.destination", index=True)
    date_from = fields.Date(string="Departure")
    date_to = fields.Date(string="Return")
    nights = fields.Integer(compute="_compute_nights")
    adults = fields.Integer(default=2)
    children = fields.Integer()
    infants = fields.Integer(help="Take no seat on a group departure and are not counted in prices per person.")
    single_rooms = fields.Integer(string="Single Rooms")
    people = fields.Integer(string="Travellers", compute="_compute_people", store=True, help="Adults and children, without infants.")
    user_id = fields.Many2one("res.users", string="Consultant", default=lambda self: self.env.user, domain=[("share", "=", False)], index=True)
    terms_id = fields.Many2one("travel.terms", string="Booking Conditions", check_company=True, default=lambda self: self._default_terms())

    @api.model
    def _default_terms(self):
        return self.env["travel.terms"].search([("company_id", "in", (False, self.env.company.id))], limit=1)

    @api.depends("date_from", "date_to")
    def _compute_nights(self):
        for trip in self:
            trip.nights = (trip.date_to - trip.date_from).days if trip.date_from and trip.date_to else 0

    @api.depends("adults", "children")
    def _compute_people(self):
        for trip in self:
            trip.people = trip.adults + trip.children

    @api.constrains("date_from", "date_to", "adults", "children", "infants", "single_rooms")
    def _check_trip(self):
        for trip in self:
            if trip.date_from and trip.date_to and trip.date_to < trip.date_from:
                raise ValidationError(self.env._("The return is before the departure."))
            if min(trip.adults, trip.children, trip.infants, trip.single_rooms) < 0 or trip.adults + trip.children < 1:
                raise ValidationError(self.env._("Enter at least one adult or child, and no negative numbers."))

    def _money(self, amount, currency=None):
        return formatLang(self.env, amount, currency_obj=currency or self.currency_id)

    def _who(self):
        """2 adults, 1 child"""
        parts = []
        for number, one, many in ((self.adults, self.env._("adult"), self.env._("adults")), (self.children, self.env._("child"), self.env._("children")),
                                  (self.infants, self.env._("infant"), self.env._("infants"))):
            if number:
                parts.append("%s %s" % (number, one if number == 1 else many))
        return ", ".join(parts)


class TravelDay(models.Model):
    _name = "travel.day"
    _description = "Itinerary day"
    _order = "number, id"

    quote_id = fields.Many2one("travel.quote", ondelete="cascade", index=True)
    package_id = fields.Many2one("travel.package", ondelete="cascade", index=True)
    booking_id = fields.Many2one("travel.booking", ondelete="cascade", index=True)
    company_id = fields.Many2one("res.company", compute="_compute_company_id", store=True, index=True)
    number = fields.Integer(string="Day", default=1, required=True)
    date = fields.Date(compute="_compute_date")
    name = fields.Char(string="Title", required=True)
    text = fields.Text(string="Programme")
    overnight = fields.Char(string="Overnight in")
    breakfast = fields.Boolean()
    lunch = fields.Boolean()
    dinner = fields.Boolean()

    @api.depends("quote_id.company_id", "package_id.company_id", "booking_id.company_id")
    def _compute_company_id(self):
        for day in self:
            day.company_id = (day.quote_id or day.package_id or day.booking_id).company_id

    @api.depends("number", "quote_id.date_from", "booking_id.date_from")
    def _compute_date(self):
        for day in self:
            start = (day.quote_id or day.booking_id).date_from
            day.date = fields.Date.add(start, days=day.number - 1) if start else False

    @api.constrains("number", "quote_id", "package_id", "booking_id")
    def _check_day(self):
        for day in self:
            if day.number < 1:
                raise ValidationError(self.env._("The first day of the itinerary is day 1."))
            if len([1 for owner in (day.quote_id, day.package_id, day.booking_id) if owner]) != 1:
                raise ValidationError(self.env._("A day belongs to one quotation, package or booking."))

    def _meals(self):
        return ", ".join(self._fields[name]._description_string(self.env) for name in ("breakfast", "lunch", "dinner") if self[name])

    def _copies(self):
        """Values for the same days on another record."""
        return [(0, 0, {name: day[name] for name in ("number", "name", "text", "overnight", "breakfast", "lunch", "dinner")}) for day in self]
