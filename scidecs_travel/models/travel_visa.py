# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .compat import check_access, refuse_values, without_defaults

HANDLER = "scidecs_travel.group_travel_documents"
OWN_STEPS = {"name", "state", "submitted_on", "answered_on"}


class TravelVisa(models.Model):
    _name = "travel.visa"
    _description = "Visa application"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "submit_by, id"
    _rec_names_search = ["name", "traveller_id.name", "reference"]
    _check_company_auto = True

    name = fields.Char(string="Application", required=True, readonly=True, copy=False, default="/")
    state = fields.Selection([
        ("papers", "Collecting Papers"), ("ready", "Ready to Hand In"), ("submitted", "Handed In"), ("approved", "Approved"), ("refused", "Refused"), ("cancelled", "Cancelled"),
    ], string="Status", default="papers", required=True, readonly=True, copy=False, tracking=True, index=True, group_expand="_expand_states")
    booking_id = fields.Many2one("travel.booking", required=True, ondelete="restrict", index=True, check_company=True)
    booking_ref = fields.Char(related="booking_id.name", string="Booking Number")
    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company, index=True)
    date_from = fields.Date(related="booking_id.date_from", string="Departure", store=True)
    date_to = fields.Date(related="booking_id.date_to", string="Return", store=True)
    traveller_id = fields.Many2one("travel.traveller", required=True, ondelete="restrict", index=True, check_company=True)
    type_id = fields.Many2one("travel.visa.type", string="Kind of Visa", required=True, check_company=True)
    country_id = fields.Many2one(related="type_id.country_id")
    user_id = fields.Many2one("res.users", string="Handled by", default=lambda self: self.env.user, domain=lambda self: self._handler_domain(), tracking=True)
    document_ids = fields.One2many("travel.visa.document", "visa_id", string="Papers", copy=False)
    missing_count = fields.Integer(string="Papers Missing", compute="_compute_missing", store=True)
    submit_by = fields.Date(string="Hand In by", compute="_compute_submit_by", store=True, readonly=False, help="Departure less the days this visa needs.")
    submitted_on = fields.Date(string="Handed In", readonly=True, copy=False)
    expected_on = fields.Date(string="Answer Expected", copy=False)
    answered_on = fields.Date(readonly=True, copy=False)
    reference = fields.Char(string="Consulate Reference", copy=False)
    valid_from = fields.Date(copy=False)
    valid_until = fields.Date(copy=False)
    entries = fields.Selection([("single", "Single"), ("double", "Double"), ("multiple", "Multiple")], copy=False)
    scan = fields.Binary(string="Visa Copy", attachment=True, copy=False)
    scan_name = fields.Char(copy=False)
    passport_place = fields.Selection([("customer", "With the customer"), ("agency", "With us"), ("consulate", "At the consulate")], default="customer", required=True, tracking=True)
    note = fields.Text()
    warning = fields.Char(compute="_compute_warning")
    late = fields.Boolean(compute="_compute_warning")

    @api.model
    def _handler_domain(self):
        """Colleagues with the role, also when it comes with another role."""
        groups = "all_group_ids" if "all_group_ids" in self.env["res.users"]._fields else "groups_id"
        return [("share", "=", False), (groups, "in", self.env.ref(HANDLER).ids)]

    def _message_auto_subscribe_followers(self, updated_values, default_subtype_ids):
        """Messages about an application are for those who may see passports."""
        found = super()._message_auto_subscribe_followers(updated_values, default_subtype_ids)
        allowed = self.env["res.partner"].sudo().browse([item[0] for item in found]).filtered(lambda partner: any(user.has_group(HANDLER) for user in partner.user_ids))
        return [item for item in found if item[0] in allowed.ids]

    @api.model
    def _expand_states(self, states, domain, *_order):
        return ["papers", "ready", "submitted", "approved"]

    @api.depends("document_ids.state", "document_ids.needed")
    def _compute_missing(self):
        for visa in self:
            visa.missing_count = len(visa.document_ids.filtered(lambda paper: paper.needed and paper.state == "missing"))

    @api.depends("booking_id.date_from", "type_id")
    def _compute_submit_by(self):
        for visa in self:
            start = visa.sudo().booking_id.date_from
            visa.submit_by = fields.Date.subtract(start, days=visa.type_id.process_days) if start else False

    @api.depends("state", "submit_by", "valid_from", "valid_until", "date_from", "date_to")
    def _compute_warning(self):
        today = fields.Date.context_today(self)
        for visa in self:
            visa.late = bool(visa.state in ("papers", "ready") and visa.submit_by and visa.submit_by < today)
            visa.warning = False
            if visa.late:
                visa.warning = self.env._("The last day to hand in has passed.")
            elif visa.state == "approved" and visa.valid_until and visa.date_to and visa.valid_until < visa.date_to:
                visa.warning = self.env._("The visa ends before the return.")
            elif visa.state == "approved" and visa.valid_from and visa.date_from and visa.valid_from > visa.date_from:
                visa.warning = self.env._("The visa starts after the departure.")

    @api.constrains("valid_from", "valid_until")
    def _check_dates(self):
        for visa in self:
            if visa.valid_from and visa.valid_until and visa.valid_until < visa.valid_from:
                raise ValidationError(self.env._("The visa ends before it starts."))

    @api.constrains("booking_id", "traveller_id", "state")
    def _check_once(self):
        for visa in self.filtered(lambda visa: visa.state not in ("cancelled", "refused")):
            if self.sudo().search_count([("booking_id", "=", visa.sudo().booking_id.id), ("traveller_id", "=", visa.traveller_id.id), ("type_id", "=", visa.type_id.id),
                                         ("state", "not in", ("cancelled", "refused"))]) > 1:
                raise ValidationError(self.env._("%s already has an application of this kind for this trip.", visa.traveller_id.name))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS)
            self = without_defaults(self, OWN_STEPS)
        for vals in vals_list:
            booking = self.env["travel.booking"].sudo().browse(vals.get("booking_id"))
            if booking:
                vals["company_id"] = booking.company_id.id
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].sudo().next_by_code("travel.visa") or "/"
        visas = super().create(vals_list)
        for visa in visas:
            if not visa.document_ids:
                visa.document_ids = [(0, 0, {"name": paper.name, "needed": paper.needed, "sequence": paper.sequence}) for paper in visa.type_id.document_ids]
        return visas

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS | {"booking_id", "company_id"})
        return super().write(vals)

    def unlink(self):
        if any(visa.state in ("submitted", "approved") for visa in self):
            raise UserError(self.env._("An application that was handed in can't be deleted. Cancel it instead."))
        return super().unlink()

    def _step(self, allowed, state, **vals):
        check_access(self, "write")
        names = dict(self._fields["state"]._description_selection(self.env))
        for visa in self:
            if visa.state not in allowed:
                raise UserError(self.env._("%(visa)s is %(state)s: this step is not possible now.", visa=visa.name, state=names[visa.state]))
        self.sudo().write(dict(vals, state=state))
        return True

    def _check_papers(self):
        for visa in self.filtered("missing_count"):
            raise UserError(self.env._("Papers of %(name)s are missing: %(papers)s.", name=visa.traveller_id.name, papers=", ".join(
                visa.document_ids.filtered(lambda paper: paper.needed and paper.state == "missing").mapped("name"))))

    def action_ready(self):
        self._check_papers()
        return self._step(("papers",), "ready")

    def action_submit(self):
        self._check_papers()
        today = fields.Date.context_today(self)
        for visa in self:
            visa._step(("papers", "ready"), "submitted", submitted_on=today, passport_place="consulate",
                       expected_on=visa.expected_on or fields.Date.add(today, days=visa.type_id.process_days))
        return True

    def action_approve(self):
        for visa in self:
            if not visa.valid_until:
                raise UserError(self.env._("Enter until when the visa is valid."))
        return self._step(("submitted",), "approved", answered_on=fields.Date.context_today(self))

    def action_refuse(self):
        return self._step(("submitted",), "refused", answered_on=fields.Date.context_today(self))

    def action_cancel(self):
        return self._step(("papers", "ready", "submitted"), "cancelled")

    def action_back(self):
        return self._step(("ready", "submitted", "approved", "refused", "cancelled"), "papers", submitted_on=False, answered_on=False)


class TravelVisaDocument(models.Model):
    _name = "travel.visa.document"
    _description = "Paper for a visa"
    _order = "sequence, id"

    visa_id = fields.Many2one("travel.visa", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="visa_id.company_id", store=True, index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Paper", required=True)
    needed = fields.Boolean(default=True)
    state = fields.Selection([("missing", "Missing"), ("received", "Received")], string="Status", default="missing", required=True)
    received_on = fields.Date(compute="_compute_received_on", store=True, readonly=False)
    scan = fields.Binary(string="Copy", attachment=True)
    scan_name = fields.Char()

    @api.depends("state")
    def _compute_received_on(self):
        for paper in self:
            paper.received_on = (paper.received_on or fields.Date.context_today(self)) if paper.state == "received" else False

    def action_received(self):
        self.write({"state": "received"})
        return True
