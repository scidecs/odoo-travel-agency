# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import refuse_values, sql_constraints

DOCUMENTS = "scidecs_travel.group_travel_documents"
CONSULTANT = "scidecs_travel.group_travel_consultant"
PASSPORT_STATES = [("none", "Not needed"), ("missing", "No passport"), ("soon", "Expires too soon"), ("ok", "OK")]


class TravelTraveller(models.Model):
    """A person who travels. Everything from the passport is in ``travel.passport``, behind a role of its own."""
    _name = "travel.traveller"
    _description = "Traveller"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True, help="As written in the passport.")
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company, index=True)
    partner_id = fields.Many2one("res.partner", string="Customer", index=True, help="Who books for this person.")
    phone = fields.Char()
    wishes = fields.Char(string="Food and Seat", help="For example vegetarian, window seat.")
    birth_date = fields.Date(groups=DOCUMENTS)
    nationality_id = fields.Many2one("res.country", groups=DOCUMENTS)
    passport_ids = fields.One2many("travel.passport", "traveller_id", string="Passports", groups=DOCUMENTS)
    visa_ids = fields.One2many("travel.visa", "traveller_id", string="Visas", groups=DOCUMENTS)
    passenger_ids = fields.One2many("travel.passenger", "traveller_id", string="Trips", groups=CONSULTANT)

    def _passport_state(self, date_to, destination):
        """Only the answer, never the passport: consultants without the role read it too."""
        self.ensure_one()
        if not destination.passport_needed:
            return "none"
        dates = [day for day in self.sudo().passport_ids.mapped("valid_until") if day]
        if not dates:
            return "missing"
        needed = fields.Date.add(date_to or fields.Date.context_today(self), months=destination.passport_months)
        return "ok" if max(dates) >= needed else "soon"


class TravelPassport(models.Model):
    _name = "travel.passport"
    _description = "Passport"
    _order = "valid_until desc, id desc"
    _rec_name = "number"

    traveller_id = fields.Many2one("travel.traveller", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="traveller_id.company_id", store=True, index=True)
    number = fields.Char(required=True)
    country_id = fields.Many2one("res.country", string="Issued by")
    issued_on = fields.Date()
    valid_until = fields.Date(required=True)
    scan = fields.Binary(attachment=True)
    scan_name = fields.Char()

    @api.constrains("issued_on", "valid_until")
    def _check_dates(self):
        for passport in self:
            if passport.issued_on and passport.issued_on >= passport.valid_until:
                raise ValidationError(_("The passport ends before it was issued."))


class TravelPassenger(models.Model):
    """A traveller on one booking."""
    _name = "travel.passenger"
    _description = "Traveller on a booking"
    _order = "booking_id, sequence, id"
    _check_company_auto = True

    booking_id = fields.Many2one("travel.booking", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="booking_id.company_id", store=True, index=True)
    sequence = fields.Integer(default=10)
    traveller_id = fields.Many2one("travel.traveller", required=True, ondelete="restrict", index=True, check_company=True)
    name = fields.Char(related="traveller_id.name")
    kind = fields.Selection([("adult", "Adult"), ("child", "Child"), ("infant", "Infant")], default="adult", required=True)
    room = fields.Char(help="People with the same text share a room, for example Double 1.")
    ticket = fields.Char(string="Ticket Number")
    state = fields.Selection([("active", "Travels"), ("cancelled", "Cancelled")], string="Status", default="active", required=True, readonly=True, copy=False)
    passport_state = fields.Selection(PASSPORT_STATES, string="Passport", compute="_compute_passport_state", compute_sudo=True)
    visa_state = fields.Char(string="Visa", compute="_compute_visa_state", compute_sudo=True)
    sql_constraints(locals(), ("once", "unique(booking_id, traveller_id)", "This traveller is already on the booking."))

    @api.depends("traveller_id.passport_ids.valid_until", "booking_id.date_to", "booking_id.destination_id.passport_needed", "booking_id.destination_id.passport_months")
    def _compute_passport_state(self):
        for person in self:
            person.passport_state = person.traveller_id._passport_state(person.booking_id.date_to, person.booking_id.destination_id) if person.traveller_id else "none"

    @api.depends("booking_id.visa_ids.state", "booking_id.visa_ids.traveller_id")
    def _compute_visa_state(self):
        for person in self:
            visa = person.booking_id.visa_ids.filtered(lambda visa: visa.traveller_id == person.traveller_id and visa.state != "cancelled")[:1]
            person.visa_state = dict(visa._fields["state"]._description_selection(self.env))[visa.state] if visa else False

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, {"state"})
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, {"state", "booking_id"})
        return super().write(vals)
