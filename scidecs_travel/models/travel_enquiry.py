# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from .compat import check_access, refuse_values, without_defaults

OWN_STEPS = {"name", "state"}


class TravelEnquiry(models.Model):
    _name = "travel.enquiry"
    _description = "Travel enquiry"
    _inherit = ["travel.trip", "mail.thread", "mail.activity.mixin"]
    _order = "next_step_on, id desc"
    _rec_names_search = ["name", "contact_name", "partner_id.name", "phone"]

    name = fields.Char(string="Enquiry", required=True, readonly=True, copy=False, default="/")
    state = fields.Selection([("new", "New"), ("quoted", "Quoted"), ("won", "Booked"), ("lost", "Lost")], string="Status", default="new", required=True,
                             readonly=True, copy=False, tracking=True, index=True, group_expand="_expand_states")
    partner_id = fields.Many2one("res.partner", string="Customer", index=True, tracking=True)
    contact_name = fields.Char(string="Name", compute="_compute_contact", store=True, readonly=False, required=True, precompute=True)
    phone = fields.Char(compute="_compute_contact", store=True, readonly=False, precompute=True)
    email = fields.Char(compute="_compute_contact", store=True, readonly=False, precompute=True)
    source = fields.Selection([("phone", "Phone"), ("walkin", "Walk-in"), ("web", "Website"), ("message", "WhatsApp or chat"), ("social", "Social media"), ("referral", "Recommended"),
                               ("repeat", "Came before"), ("other", "Other")])
    request = fields.Text(string="What They Want")
    budget = fields.Monetary(help="For everybody together.")
    next_step = fields.Char()
    next_step_on = fields.Date(string="Next Step on", default=fields.Date.context_today)
    lost_reason = fields.Selection([("price", "Too expensive"), ("other", "Booked elsewhere"), ("dates", "Dates did not fit"), ("silent", "No answer"), ("plans", "Not travelling")])
    quote_ids = fields.One2many("travel.quote", "enquiry_id", string="Quotations")
    quote_count = fields.Integer(compute="_compute_counts")
    booking_ids = fields.One2many("travel.booking", "enquiry_id", string="Bookings")
    booking_count = fields.Integer(compute="_compute_counts")

    @api.model
    def _expand_states(self, states, domain, *_order):
        return ["new", "quoted", "won"]

    @api.depends("partner_id")
    def _compute_contact(self):
        for enquiry in self:
            partner = enquiry.partner_id
            enquiry.contact_name = partner.name or enquiry.contact_name
            enquiry.phone = partner.phone or enquiry.phone
            enquiry.email = partner.email or enquiry.email

    @api.depends("quote_ids", "booking_ids")
    def _compute_counts(self):
        for enquiry in self:
            enquiry.quote_count, enquiry.booking_count = len(enquiry.quote_ids), len(enquiry.booking_ids)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS)
            self = without_defaults(self, OWN_STEPS)
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].sudo().next_by_code("travel.enquiry") or "/"
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS | {"company_id"})
        return super().write(vals)

    def _set_state(self, state):
        if self:
            check_access(self, "write")
            self.sudo().write({"state": state, **({"next_step_on": False} if state in ("won", "lost") else {})})

    def _customer(self):
        """The contact, made from what was typed when there is none."""
        self.ensure_one()
        if not self.partner_id:
            self.partner_id = self.env["res.partner"].create({"name": self.contact_name, "phone": self.phone, "email": self.email})
        return self.partner_id

    def _trip_values(self):
        return {"enquiry_id": self.id, "partner_id": self._customer().id, "destination_id": self.destination_id.id, "date_from": self.date_from, "date_to": self.date_to,
                "adults": self.adults, "children": self.children, "infants": self.infants, "single_rooms": self.single_rooms, "user_id": self.user_id.id,
                "currency_id": self.currency_id.id, **({"terms_id": self.terms_id.id} if self.terms_id else {})}

    def _open(self, records, name):
        action = {"type": "ir.actions.act_window", "name": name, "res_model": records._name, "target": "current"}
        if len(records) == 1:
            return dict(action, res_id=records.id, view_mode="form", views=[(False, "form")])
        return dict(action, view_mode="list,form", views=[(False, "list"), (False, "form")], domain=[("id", "in", records.ids)])

    def action_quote(self):
        self.ensure_one()
        quote = self.env["travel.quote"].with_company(self.company_id).create(self._trip_values())
        if self.state in ("new", "lost"):
            self._set_state("quoted")
        return self._open(quote, self.env._("Quotation"))

    def action_book(self):
        """Without a quotation, for example a seat on a group departure."""
        self.ensure_one()
        booking = self.env["travel.booking"].with_company(self.company_id).create(self._trip_values())
        return self._open(booking, self.env._("Booking"))

    def action_lost(self):
        for enquiry in self:
            if not enquiry.lost_reason:
                raise UserError(self.env._("Choose first why it was lost. It is under Next Step."))
        self._set_state("lost")
        return True

    def action_reopen(self):
        self._set_state("new")
        return True

    def action_open_quotes(self):
        return self._open(self.quote_ids, self.env._("Quotations"))

    def action_open_bookings(self):
        return self._open(self.booking_ids, self.env._("Bookings"))
