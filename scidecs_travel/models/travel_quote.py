# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from .compat import check_access, document_tax_mode, refuse_values, tax_totals, use_new_icons, without_defaults

OWN_STEPS = {"name", "state", "sent_on", "accepted_option_id"}


class TravelQuote(models.Model):
    _name = "travel.quote"
    _description = "Travel quotation"
    _inherit = ["travel.trip", "mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _rec_names_search = ["name", "title", "partner_id.name"]

    name = fields.Char(string="Quotation", required=True, readonly=True, copy=False, default="/")
    title = fields.Char(string="Trip", help="For example A Week in Bali.")
    state = fields.Selection([("draft", "Draft"), ("sent", "Sent"), ("accepted", "Accepted"), ("lost", "Not Taken")], string="Status", default="draft", required=True,
                             readonly=True, copy=False, tracking=True, index=True)
    enquiry_id = fields.Many2one("travel.enquiry", readonly=True, index=True, check_company=True, ondelete="set null")
    partner_id = fields.Many2one("res.partner", string="Customer", required=True, index=True, tracking=True)
    valid_until = fields.Date(default=lambda self: fields.Date.add(fields.Date.context_today(self), days=7), tracking=True)
    expired = fields.Boolean(compute="_compute_expired")
    package_id = fields.Many2one("travel.package", string="Package", check_company=True)
    option_ids = fields.One2many("travel.option", "quote_id", string="Options", copy=True)
    option_count = fields.Integer(compute="_compute_option_count")
    day_ids = fields.One2many("travel.day", "quote_id", string="Itinerary", copy=True)
    includes = fields.Text(string="Included")
    excludes = fields.Text(string="Not Included")
    note = fields.Text(string="Message to the Customer")
    internal_note = fields.Text(help="Never printed.")
    sent_on = fields.Datetime(readonly=True, copy=False)
    accepted_option_id = fields.Many2one("travel.option", string="Chosen Option", readonly=True, copy=False, ondelete="set null")
    booking_ids = fields.One2many("travel.booking", "quote_id", string="Bookings")
    booking_count = fields.Integer(compute="_compute_option_count")

    @api.depends("valid_until", "state")
    def _compute_expired(self):
        today = fields.Date.context_today(self)
        for quote in self:
            quote.expired = bool(quote.valid_until and quote.valid_until < today and quote.state in ("draft", "sent"))

    @api.depends("option_ids", "booking_ids")
    def _compute_option_count(self):
        for quote in self:
            quote.option_count, quote.booking_count = len(quote.option_ids), len(quote.booking_ids)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS)
            self = without_defaults(self, OWN_STEPS)
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].sudo().next_by_code("travel.quote") or "/"
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS | {"company_id"})
            if set(vals) - {"internal_note", "user_id", "activity_ids", "message_follower_ids", "message_ids"}:
                self._check_state("draft", "sent", "lost")
        if "currency_id" in vals and any(quote.option_ids.service_ids for quote in self if quote.currency_id.id != vals["currency_id"]):
            raise UserError(self.env._("Choose the currency before you add services."))
        return super().write(vals)

    def unlink(self):
        if any(quote.booking_ids for quote in self):
            raise UserError(self.env._("A quotation with a booking can't be deleted."))
        return super().unlink()

    def _check_state(self, *states):
        for quote in self:
            if quote.state not in states:
                raise UserError(self.env._("%(quote)s is %(state)s: this step is not possible now.", quote=quote.name,
                                           state=dict(self._fields["state"]._description_selection(self.env))[quote.state]))

    def _set_state(self, state, **vals):
        check_access(self, "write")
        self.sudo().write(dict(vals, state=state))

    # ------------------------------------------------------------------ options
    def action_add_option(self):
        """An empty option, or the services of the package that was chosen."""
        self.ensure_one()
        self._check_state("draft", "sent")
        package = self.package_id
        option = self.env["travel.option"].create({
            "quote_id": self.id, "name": package.name or self.env._("Option %s", len(self.option_ids) + 1),
            "service_ids": package.service_ids._copies(self.currency_id, self.company_id) if package else []})
        if package:
            values = {"package_id": False}
            if not self.day_ids:
                values["day_ids"] = package.day_ids._copies()
            for name in ("title", "includes", "excludes", "destination_id"):
                if not self[name]:
                    values[name] = package.name if name == "title" else package[name].id if name == "destination_id" else package[name]
            if self.date_from and not self.date_to:
                values["date_to"] = fields.Date.add(self.date_from, days=package.days - 1)
            self.write(values)
        return option.action_open()

    # ------------------------------------------------------------------ sending and answer
    def action_send(self):
        self.ensure_one()
        self._check_state("draft", "sent")
        self._check_options()
        return self._compose("scidecs_travel.mail_template_quote", "travel_quote_sent")

    def _compose(self, template, mark):
        template = self.env.ref(template, raise_if_not_found=False)
        return {"type": "ir.actions.act_window", "name": self.env._("Send by Email"), "res_model": "mail.compose.message", "view_mode": "form", "views": [(False, "form")],
                "target": "new", "context": {"default_model": self._name, "default_res_ids": self.ids, "default_template_id": template.id if template else False,
                                             "default_composition_mode": "comment", mark: True, "force_email": True}}

    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        if self.env.context.get("travel_quote_sent"):
            self.with_context(travel_quote_sent=False).filtered(lambda quote: quote.state == "draft")._mark_sent()
        return message

    def _mark_sent(self):
        if self:
            self._set_state("sent", sent_on=fields.Datetime.now())

    def action_mark_sent(self):
        self._check_state("draft")
        self._check_options()
        self._mark_sent()
        return True

    def _check_options(self):
        for quote in self:
            if not quote.option_ids or any(not option.service_ids for option in quote.option_ids):
                raise UserError(self.env._("Add at least one option, and services to every option."))

    def action_lost(self):
        self._check_state("draft", "sent")
        self._set_state("lost")
        return True

    def action_reopen(self):
        self._check_state("lost")
        self._set_state("draft")
        return True

    def action_open_bookings(self):
        return self.env["travel.enquiry"]._open(self.booking_ids, self.env._("Bookings"))

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        return arch, view


class TravelOption(models.Model):
    """One version of the trip, with its own services and price."""
    _name = "travel.option"
    _description = "Option of a travel quotation"
    _order = "quote_id, sequence, id"

    quote_id = fields.Many2one("travel.quote", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Option", required=True)
    note = fields.Char(string="In One Line", help="Printed under the name, for example Hotels with breakfast near the beach.")
    company_id = fields.Many2one(related="quote_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="quote_id.currency_id")
    partner_id = fields.Many2one(related="quote_id.partner_id")
    quote_state = fields.Selection(related="quote_id.state")
    date_from = fields.Date(related="quote_id.date_from")
    adults = fields.Integer(related="quote_id.adults")
    children = fields.Integer(related="quote_id.children")
    infants = fields.Integer(related="quote_id.infants")
    single_rooms = fields.Integer(related="quote_id.single_rooms")
    people = fields.Integer(related="quote_id.people")
    service_ids = fields.One2many("travel.service", "option_id", string="Services", copy=True)
    amount_untaxed = fields.Monetary(compute="_compute_amounts", store=True, string="Without Tax")
    amount_tax = fields.Monetary(compute="_compute_amounts", store=True, string="Tax")
    amount_total = fields.Monetary(compute="_compute_amounts", store=True, string="Total")
    per_person = fields.Monetary(compute="_compute_amounts", store=True, string="Per Person")
    cost = fields.Monetary(compute="_compute_amounts", store=True)
    profit = fields.Monetary(compute="_compute_amounts", store=True)

    @api.depends("service_ids.amount_total", "service_ids.amount_untaxed", "service_ids.cost", "service_ids.tax_ids", "quote_id.people", "quote_id.partner_id")
    def _compute_amounts(self):
        for option in self:
            option.amount_untaxed, option.amount_tax, option.amount_total = _totals(option.service_ids, option.quote_id)
            option.per_person = option.amount_total / option.people if option.people else 0.0
            option.cost = sum(option.service_ids.mapped("cost"))
            option.profit = option.amount_untaxed - option.cost

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals)
        options = super().create(vals_list)
        if not self.env.su:
            options.quote_id._check_state("draft", "sent", "lost")
        return options

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, {"quote_id"})
            self.quote_id._check_state("draft", "sent", "lost")
        return super().write(vals)

    def unlink(self):
        self.quote_id._check_state("draft", "sent", "lost")
        return super().unlink()

    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": self._name, "res_id": self.id, "view_mode": "form", "views": [(False, "form")]}

    def action_open_quote(self):
        return self.env["travel.enquiry"]._open(self.quote_id, self.env._("Quotation"))

    def action_copy_option(self):
        """A second version to change, for example with better hotels."""
        self.ensure_one()
        self.quote_id._check_state("draft", "sent")
        option = self.copy({"name": self.env._("%s (copy)", self.name)})
        for old, new in zip(self.service_ids, option.service_ids):  # the same trip, so the dates of the suppliers stay
            new.write({name: old[name] for name in ("free_until", "confirm_by", "deposit", "deposit_by", "balance_by")})
        return option.action_open()

    def action_accept(self):
        """The customer chose this one: make the booking."""
        self.ensure_one()
        quote = self.quote_id
        quote._check_state("draft", "sent")
        if not self.service_ids:
            raise UserError(self.env._("Add at least one option, and services to every option."))
        if not quote.date_from:
            raise UserError(self.env._("Enter the departure date on the quotation first."))
        check_access(quote, "write")
        booking = self.env["travel.booking"].with_company(quote.company_id).create({
            "quote_id": quote.id, "enquiry_id": quote.enquiry_id.id, "title": quote.title, "partner_id": quote.partner_id.id, "destination_id": quote.destination_id.id,
            "date_from": quote.date_from, "date_to": quote.date_to, "adults": quote.adults, "children": quote.children, "infants": quote.infants,
            "single_rooms": quote.single_rooms, "currency_id": quote.currency_id.id, "terms_id": quote.terms_id.id, "user_id": quote.user_id.id,
            "includes": quote.includes, "excludes": quote.excludes, "day_ids": quote.day_ids._copies(), "service_ids": self._services_for_booking()})
        quote.sudo().write({"state": "accepted", "accepted_option_id": self.id})
        quote.enquiry_id._set_state("won")
        return self.env["travel.enquiry"]._open(booking, self.env._("Booking"))

    def _services_for_booking(self):
        """Prices, taxes and dates exactly as the customer saw them."""
        services = self.service_ids.filtered(lambda service: not service.is_charge)
        result = services._copies(self.currency_id, self.company_id)
        for service, (_new, _zero, vals) in zip(services, result):
            vals.update(quantity=service.quantity, date=service.date, tax_ids=[(6, 0, service.tax_ids.ids)], cancel_policy=service.cancel_policy, free_until=service.free_until,
                        confirm_by=service.confirm_by, deposit=service.deposit, deposit_by=service.deposit_by, balance_by=service.balance_by)
            if vals["cancel_policy"] == "until" and not vals["free_until"]:
                vals["cancel_policy"] = "none"
        return result


def _totals(services, trip):
    """(without tax, tax, total) as Odoo will work it out on the invoice."""
    company = trip.company_id or trip.env.company
    currency = trip.currency_id or company.currency_id
    lines = [service._base_line() for service in services]
    if not lines:
        return 0.0, 0.0, 0.0
    return tax_totals(lines, trip.partner_id.sudo(), currency, company.sudo(), document_tax_mode(company.sudo()))
