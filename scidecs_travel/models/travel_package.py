# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .compat import refuse_values, use_new_icons, without_defaults

MANAGER = "scidecs_travel.group_travel_manager"
TAKEN = ("confirmed", "done")


class TravelPackage(models.Model):
    _name = "travel.package"
    _description = "Travel package"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self.env.company.currency_id)
    destination_id = fields.Many2one("travel.destination")
    days = fields.Integer(default=1, required=True)
    adults = fields.Integer(string="Priced for Adults", default=2, required=True, help="Services counted by person are worked out for this number.")
    children = fields.Integer(string="Priced for Children")
    infants = fields.Integer(string="Priced for Infants")
    single_rooms = fields.Integer()
    people = fields.Integer(compute="_compute_people", store=True)
    terms_id = fields.Many2one("travel.terms", string="Booking Conditions", check_company=True)
    day_ids = fields.One2many("travel.day", "package_id", string="Itinerary", copy=True)
    service_ids = fields.One2many("travel.service", "package_id", string="Services", copy=True)
    includes = fields.Text(string="Included")
    excludes = fields.Text(string="Not Included")
    amount_total = fields.Monetary(compute="_compute_amounts", store=True, string="Price")
    per_person = fields.Monetary(compute="_compute_amounts", store=True, string="Per Person")
    cost = fields.Monetary(compute="_compute_amounts", store=True)
    profit = fields.Monetary(compute="_compute_amounts", store=True)
    departure_ids = fields.One2many("travel.departure", "package_id", string="Departures")
    departure_count = fields.Integer(compute="_compute_departure_count")

    @api.depends("adults", "children")
    def _compute_people(self):
        for package in self:
            package.people = package.adults + package.children

    @api.depends("service_ids.amount_total", "service_ids.amount_untaxed", "service_ids.cost", "people")
    def _compute_amounts(self):
        for package in self:
            package.amount_total = sum(package.service_ids.mapped("amount_total"))
            package.cost = sum(package.service_ids.mapped("cost"))
            package.profit = sum(package.service_ids.mapped("amount_untaxed")) - package.cost
            package.per_person = package.amount_total / package.people if package.people else 0.0

    @api.depends("departure_ids")
    def _compute_departure_count(self):
        for package in self:
            package.departure_count = len(package.departure_ids)

    @api.constrains("days", "adults", "children", "infants")
    def _check_numbers(self):
        for package in self:
            if package.days < 1 or min(package.adults, package.children, package.infants) < 0 or package.people < 1:
                raise ValidationError(self.env._("A package has at least one day and is priced for at least one traveller."))

    def write(self, vals):
        if "currency_id" in vals and any(package.departure_ids and package.currency_id.id != vals["currency_id"] for package in self):
            raise UserError(self.env._("The package has departures, so its currency can't be changed. Copy the package instead."))
        return super().write(vals)

    def action_open_departures(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Departures"), "res_model": "travel.departure", "view_mode": "list,form",
                "views": [(False, "list"), (False, "form")], "domain": [("package_id", "=", self.id)], "context": {"default_package_id": self.id}}

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        return arch, view


class TravelDeparture(models.Model):
    """A package on a date, with seats that are sold one by one."""
    _name = "travel.departure"
    _description = "Group departure"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from, id"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    package_id = fields.Many2one("travel.package", required=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one(related="package_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="package_id.currency_id", store=True)
    destination_id = fields.Many2one(related="package_id.destination_id", store=True)
    date_from = fields.Date(string="Departure", required=True, tracking=True)
    date_to = fields.Date(string="Return", compute="_compute_date_to", store=True, readonly=False, required=True, precompute=True)
    user_id = fields.Many2one("res.users", string="Responsible", default=lambda self: self.env.user, domain=[("share", "=", False)])
    guide_id = fields.Many2one("res.partner", string="Tour Leader")
    seats = fields.Integer(required=True, default=20, tracking=True)
    min_people = fields.Integer(string="Runs from", help="Smallest number of travellers.")
    terms_id = fields.Many2one("travel.terms", string="Booking Conditions", compute="_compute_terms_id", store=True, readonly=False, check_company=True, precompute=True)
    type_id = fields.Many2one("travel.service.type", string="Sold as", required=True, check_company=True, default=lambda self: self._default_type(),
                              help="Decides the taxes on the tour price.")
    price_adult = fields.Monetary(compute="_compute_price_adult", store=True, readonly=False, precompute=True, tracking=True)
    price_child = fields.Monetary()
    price_infant = fields.Monetary()
    price_single = fields.Monetary(string="Single Room Extra")
    state = fields.Selection([("open", "Open"), ("closed", "Closed for Sale"), ("done", "Done"), ("cancelled", "Cancelled")], string="Status", default="open",
                             required=True, readonly=True, copy=False, tracking=True, index=True)
    booking_ids = fields.One2many("travel.booking", "departure_id", string="Bookings")
    service_ids = fields.One2many("travel.service", "departure_id", string="Group Costs", copy=False)
    note = fields.Text()

    adults = fields.Integer(compute="_compute_people", store=True)
    children = fields.Integer(compute="_compute_people", store=True)
    infants = fields.Integer(compute="_compute_people", store=True)
    single_rooms = fields.Integer(compute="_compute_people", store=True)
    people = fields.Integer(string="Booked", compute="_compute_people", store=True, help="Adults and children on confirmed bookings.")
    held = fields.Integer(string="On Hold", compute="_compute_seats", help="On draft bookings whose hold date has not passed.")
    seats_left = fields.Integer(compute="_compute_seats", string="Seats Left")
    sales = fields.Monetary(compute="_compute_result", store=True, string="Sales without Tax")
    cost = fields.Monetary(compute="_compute_cost", store=True, string="Group Cost")
    own_cost = fields.Monetary(compute="_compute_result", store=True, string="Cost on Bookings")
    profit = fields.Monetary(compute="_compute_result", store=True)

    @api.model
    def _default_type(self):
        return self.env["travel.service.type"].search([("kind", "=", "package"), ("company_id", "in", (False, self.env.company.id))], limit=1)

    @api.depends("package_id.name", "date_from")
    def _compute_name(self):
        for departure in self:
            departure.name = "%s, %s" % (departure.package_id.name or "", departure.date_from.strftime("%d %b %Y") if departure.date_from else "")

    @api.depends("package_id", "date_from")  # not on the days: a longer package next year leaves this year's tours alone
    def _compute_date_to(self):
        for departure in self:
            departure.date_to = fields.Date.add(departure.date_from, days=max(departure.package_id.days, 1) - 1) if departure.date_from else False

    @api.depends("package_id")
    def _compute_terms_id(self):
        for departure in self:
            departure.terms_id = departure.package_id.terms_id or self.env["travel.booking"]._default_terms()

    @api.depends("package_id")
    def _compute_price_adult(self):
        for departure in self:
            services, people = departure.package_id.service_ids, departure.package_id.people
            departure.price_adult = sum(service._price_now() for service in services) / people if people else 0.0

    @api.depends("booking_ids.state", "booking_ids.adults", "booking_ids.children", "booking_ids.infants", "booking_ids.single_rooms")
    def _compute_people(self):
        for departure in self:
            sold = departure.booking_ids.filtered(lambda booking: booking.state in TAKEN)
            for name in ("adults", "children", "infants", "single_rooms"):
                departure[name] = sum(sold.mapped(name))
            departure.people = departure.adults + departure.children

    @api.depends("seats", "people", "booking_ids.hold_until", "booking_ids.state", "booking_ids.people")
    def _compute_seats(self):
        today = fields.Date.context_today(self)
        for departure in self:
            held = departure.sudo().booking_ids.filtered(lambda booking: booking.state == "draft" and booking.hold_until and booking.hold_until >= today)
            departure.held = sum(held.mapped("people"))
            departure.seats_left = departure.seats - departure.people - departure.held

    @api.depends("service_ids.cost")
    def _compute_cost(self):  # on its own: the bookings read it for their share
        for departure in self:
            departure.cost = sum(departure.service_ids.mapped("cost"))

    @api.depends("booking_ids.state", "booking_ids.amount_untaxed", "booking_ids.own_cost", "cost")
    def _compute_result(self):
        for departure in self:
            sold = departure.booking_ids.filtered(lambda booking: booking.state != "draft")
            departure.sales = sum(sold.mapped("amount_untaxed"))
            departure.own_cost = sum(sold.mapped("own_cost"))
            departure.profit = departure.sales - departure.own_cost - departure.cost

    @api.constrains("seats", "min_people", "date_from", "date_to", "price_adult", "price_child", "price_infant", "price_single")
    def _check_departure(self):
        for departure in self:
            if departure.date_to < departure.date_from:
                raise ValidationError(self.env._("The return is before the departure."))
            if departure.seats < 1 or departure.min_people < 0 or min(departure.price_adult, departure.price_child, departure.price_infant, departure.price_single) < 0:
                raise ValidationError(self.env._("A departure has at least one seat, and prices can't be negative."))
        self._check_seats()

    def _check_seats(self):
        """Two consultants may sell the last seat at the same moment: the row is written, so the second one waits,
        Odoo runs it again with the new numbers, and it is refused."""
        if self.ids:
            self.env.flush_all()
            self.env.cr.execute("UPDATE travel_departure SET write_date = write_date WHERE id IN %s", (tuple(self.ids),))
        self.invalidate_recordset(["held", "seats_left"])
        for departure in self:
            if departure.seats_left < 0:
                raise ValidationError(self.env._("%(trip)s has %(seats)s seats. This is %(over)s too many.", trip=departure.name, seats=departure.seats, over=-departure.seats_left))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, {"state"})
            self = without_defaults(self, {"state"})
        departures = super().create(vals_list)
        for departure in departures.filtered(lambda departure: not departure.service_ids):
            departure.service_ids = departure.package_id.service_ids._copies(departure.currency_id, departure.company_id, with_price=False)
        return departures

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, {"state"})
        if "package_id" in vals and any(departure.booking_ids for departure in self):
            raise UserError(self.env._("A departure with bookings can't change its package."))
        result = super().write(vals)
        if {"date_from", "date_to"} & set(vals):
            for departure in self:  # the bookings travel with the group
                departure.sudo().booking_ids.filtered(lambda booking: booking.state in ("draft", "confirmed")).write(
                    {"date_from": departure.date_from, "date_to": departure.date_to})
        return result

    def unlink(self):
        if any(departure.booking_ids for departure in self):
            raise UserError(self.env._("A departure with bookings can't be deleted. Cancel it instead."))
        return super().unlink()

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only a travel manager can do this."))

    def _step(self, allowed, state):
        self._check_manager()
        if any(departure.state not in allowed for departure in self):
            raise UserError(self.env._("This step is not possible now."))
        self.sudo().write({"state": state})
        return True

    def action_close(self):
        return self._step(("open",), "closed")

    def action_open(self):
        return self._step(("closed", "done"), "open")

    def action_done(self):
        return self._step(("open", "closed"), "done")

    def action_cancel(self):
        """The agency calls the tour off: no booking pays anything."""
        self._step(("open", "closed"), "cancelled")
        for departure in self:
            today = fields.Date.context_today(self)
            for service in departure.service_ids:
                service.sudo().write({"supplier_charge": service._supplier_keeps(today), "cancel_charge": 0.0, "state": "cancelled"})
            for booking in departure.booking_ids.filtered(lambda booking: booking.state in ("draft", "confirmed")):
                booking._cancel(today, {}, {service.id: service._supplier_keeps(today) for service in booking.service_ids if service.state != "cancelled"},
                                self.env._("The agency cancelled the departure."))
        return True

    def action_book(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Booking"), "res_model": "travel.booking", "view_mode": "form", "views": [(False, "form")],
                "context": {"default_departure_id": self.id}}

    def action_bills(self):
        self.ensure_one()
        return self.env["travel.booking"]._open_moves(self.service_ids._make_bills(), self.env._("Supplier Bills"))

    def action_open_bills(self):
        self.ensure_one()
        return self.env["travel.booking"]._open_moves(self.service_ids.invoice_line_ids.move_id, self.env._("Supplier Bills"))

    def _passengers(self):
        """Everybody who travels, room by room."""
        return self.booking_ids.filtered(lambda booking: booking.state in TAKEN).passenger_ids.filtered(lambda person: person.state == "active").sorted(
            lambda person: (person.booking_id.id, person.room or "", person.sequence, person.id))

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        return arch, view
