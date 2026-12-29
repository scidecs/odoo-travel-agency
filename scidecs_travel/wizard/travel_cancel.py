# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.compat import check_access
from ..models.travel_package import MANAGER

COUNT_FIELDS = {"adult": "adults", "child": "children", "infant": "infants", "single": "single_rooms"}


class TravelCancel(models.TransientModel):
    """Both sides of a cancellation before it happens: what the customer pays, and what the suppliers keep."""
    _name = "travel.cancel"
    _description = "Cancel a booking"

    booking_id = fields.Many2one("travel.booking", required=True, readonly=True, ondelete="cascade")
    currency_id = fields.Many2one(related="booking_id.currency_id")
    can_waive = fields.Boolean(compute="_compute_can_waive")
    who = fields.Selection([("all", "The whole booking"), ("some", "Some travellers")], string="Cancel", default="all", required=True)
    date = fields.Date(string="Cancelled on", required=True, default=fields.Date.context_today)
    by_agency = fields.Boolean(string="Cancelled by Us", help="The customer pays nothing.")
    days = fields.Integer(string="Days before Departure", compute="_compute_percent")
    percent = fields.Float(string="Charge by the Conditions %", compute="_compute_percent")
    passenger_ids = fields.Many2many("travel.passenger", string="Who", domain="[('booking_id', '=', booking_id), ('state', '=', 'active')]")
    adults = fields.Integer(compute="_compute_counts", store=True, readonly=False, compute_sudo=False)
    children = fields.Integer(compute="_compute_counts", store=True, readonly=False, compute_sudo=False)
    infants = fields.Integer(compute="_compute_counts", store=True, readonly=False, compute_sudo=False)
    single_rooms = fields.Integer(string="Single Rooms")
    line_ids = fields.One2many("travel.cancel.line", "wizard_id", compute="_compute_line_ids", store=True, readonly=False, compute_sudo=False)
    reason = fields.Char(required=False)
    charge = fields.Monetary(string="Customer Pays", compute="_compute_totals", help="Without tax if your prices are without tax.")
    supplier = fields.Monetary(string="Suppliers Keep", compute="_compute_totals")
    result = fields.Monetary(string="Left for Us", compute="_compute_totals")
    paid = fields.Monetary(related="booking_id.amount_paid", related_sudo=False, string="Paid so far")
    settle = fields.Monetary(string="Still to Pay", compute="_compute_totals", help="With tax. Below zero: the customer gets this back.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:  # related fields would show the numbers of a booking the user can't open
            check_access(self.env["travel.booking"].browse(vals.get("booking_id") or self.env.context.get("default_booking_id") or []), "read")
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("booking_id"):
            check_access(self.env["travel.booking"].browse(vals["booking_id"]), "read")
        return super().write(vals)

    @api.depends_context("uid")
    def _compute_can_waive(self):
        self.can_waive = self.env.user.has_group(MANAGER)

    @api.depends("booking_id", "date", "by_agency")
    def _compute_percent(self):
        for wizard in self:
            start = wizard.booking_id.date_from
            wizard.days = (start - wizard.date).days if start and wizard.date else 0
            wizard.percent = 0.0 if wizard.by_agency or wizard.booking_id.state == "draft" else wizard.booking_id.terms_id._percent(wizard.days)

    @api.depends("passenger_ids")
    def _compute_counts(self):
        for wizard in self:
            for kind in ("adult", "child", "infant"):
                wizard[COUNT_FIELDS[kind]] = len(wizard.passenger_ids.filtered(lambda person: person.kind == kind))

    def _number(self, service):
        """How many of this service are cancelled."""
        if self.who == "all":
            return service.quantity
        if service.basis == "person":
            return self.adults + self.children
        return self[COUNT_FIELDS[service.basis]] if service.basis in COUNT_FIELDS else 0

    def _line_values(self):
        """Service by service, by the rules of today."""
        self.ensure_one()
        values = []
        for service in self.booking_id.service_ids.filtered(lambda service: service.state != "cancelled"):
            units = min(self._number(service), service.quantity) * (service.nights or 1)
            if not units:
                continue
            price = service.price_unit * units
            charge = 0.0 if self.by_agency or self.booking_id.state == "draft" else service._customer_rule(self.percent, price)
            kept = service._supplier_rule(self.date, service.cost_unit * units) if self.date else 0.0
            if self.date and self.who == "all":
                kept = service._supplier_keeps(self.date)
            values.append({"service_id": service.id, "units": units, "price": price, "rule_charge": charge, "charge": charge, "supplier_charge": kept})
        return values

    @api.depends("booking_id", "date", "by_agency", "who", "adults", "children", "infants", "single_rooms")
    def _compute_line_ids(self):
        for wizard in self:
            wizard.line_ids = [(5, 0, 0)] + [(0, 0, values) for values in wizard._line_values()] if wizard.booking_id else [(5, 0, 0)]

    @api.depends("line_ids.charge", "line_ids.supplier_charge", "paid", "who")
    def _compute_totals(self):
        for wizard in self:
            booking = wizard.booking_id
            wizard.charge = sum(wizard.line_ids.mapped("charge"))
            wizard.supplier = sum(line.supplier_charge * line.service_id.rate for line in wizard.line_ids)
            wizard.result = wizard.charge - wizard.supplier
            with_tax = sum(line.service_id._with_tax(line.charge)[1] for line in wizard.line_ids)
            if wizard.who == "all":  # what was cancelled earlier is still owed
                with_tax += sum(booking.service_ids.filtered(lambda service: service.state == "cancelled").mapped("amount_total"))
            else:
                gone = sum(line.service_id._with_tax(line.price)[1] for line in wizard.line_ids)
                with_tax += booking.amount_total - gone
            wizard.settle = with_tax - wizard.paid

    def _check_rights(self, rules):
        today = fields.Date.context_today(self)
        if self.date > today:
            raise UserError(self.env._("The day of the cancellation can't be in the future."))
        if self.env.su or self.env.user.has_group(MANAGER):
            return
        if self.date != today or self.by_agency:
            raise AccessError(self.env._("Only a travel manager can cancel for an earlier day or on behalf of the agency."))
        for line in self.line_ids:
            if self.currency_id.compare_amounts(line.charge, rules[line.service_id.id]["rule_charge"]) < 0:
                raise AccessError(self.env._("Only a travel manager can charge less than the booking conditions: %s.", line.service_id.name))

    def action_cancel(self):
        self.ensure_one()
        booking = self.booking_id
        check_access(booking, "write")
        booking._check_state("draft", "confirmed")
        rules = {values["service_id"]: values for values in self._line_values()}  # worked out again: what the screen sent is not trusted
        if set(self.line_ids.service_id.ids) != set(rules) or len(self.line_ids) != len(rules):
            raise UserError(self.env._("The booking was changed in the meantime. Close this window and open it again."))
        self._check_rights(rules)
        for line in self.line_ids:
            if line.charge < 0 or line.supplier_charge < 0:
                raise UserError(self.env._("A charge can't be negative."))
            if self.currency_id.compare_amounts(line.charge, rules[line.service_id.id]["price"]) > 0:
                raise UserError(self.env._("The charge for %s is higher than its price.", line.service_id.name))
        if self.who == "all":
            booking._cancel(self.date, {line.service_id.id: line.charge for line in self.line_ids}, {line.service_id.id: line.supplier_charge for line in self.line_ids}, self.reason)
        else:
            self._cancel_some()
        return {"type": "ir.actions.act_window_close"}

    def _cancel_some(self):
        """Prices per person go down with the number of travellers. What the person still pays is added as a line of its own."""
        booking = self.booking_id.sudo()
        gone = {name: self[name] for name in COUNT_FIELDS.values()}
        if min(gone.values()) < 0 or not any(gone.values()) or any(gone[name] > booking[name] for name in gone):
            raise UserError(self.env._("Choose who is cancelling, not more than there are on the booking."))
        if gone["adults"] + gone["children"] >= booking.people:
            raise UserError(self.env._("Nobody would be left. Cancel the whole booking instead."))
        people = self.passenger_ids.sudo().filtered(lambda person: person.booking_id == booking)
        names = ", ".join(people.mapped("name")) or self.env._("%s travellers", gone["adults"] + gone["children"] + gone["infants"])
        charges = [{
            "booking_id": booking.id, "type_id": line.service_id.type_id.id, "name": self.env._("Cancellation charge: %(service)s, %(names)s", service=line.service_id.name, names=names),
            "basis": "each", "quantity": 1, "date": line.service_id.date, "sequence": 90, "is_charge": True, "nonrefundable": True, "state": "confirmed",
            "supplier_id": line.service_id.supplier_id.id, "cost_currency_id": line.service_id.cost_currency_id.id, "rate": line.service_id.rate,
            # With a supplier bill in the books the cost is already there, until the supplier's credit note comes.
            "cost_unit": 0.0 if line.service_id.billed else line.supplier_charge, "markup": 0.0, "price_unit": line.charge,
            "tax_ids": [(6, 0, line.service_id.tax_ids.ids)]} for line in self.line_ids if line.charge or (line.supplier_charge and not line.service_id.billed)]
        for line in self.line_ids.filtered(lambda line: line.service_id.billed and line.service_id.cost_unit):
            service = line.service_id.sudo()
            service.kept_units += line.supplier_charge / service.cost_unit
        people.write({"state": "cancelled"})
        booking.visa_ids.filtered(lambda visa: visa.traveller_id in people.traveller_id and visa.state in ("papers", "ready"))._step(("papers", "ready"), "cancelled")
        booking.write({name: booking[name] - number for name, number in gone.items()})
        self.env["travel.service"].sudo().create(charges)
        booking.message_post(body=self.env._("Cancelled: %(names)s. Reason: %(reason)s", names=names, reason=self.reason or "-"), subtype_xmlid="mail.mt_note")


class TravelCancelLine(models.TransientModel):
    _name = "travel.cancel.line"
    _description = "Cancel a booking: service"

    wizard_id = fields.Many2one("travel.cancel", required=True, ondelete="cascade")
    service_id = fields.Many2one("travel.service", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="service_id.currency_id")
    supplier_currency_id = fields.Many2one(related="service_id.cost_currency_id", string="Supplier's Currency")
    name = fields.Char(related="service_id.name", string="Name")
    units = fields.Float(string="Number")
    price = fields.Monetary()
    rule_charge = fields.Monetary(string="By the Conditions")
    charge = fields.Monetary(string="Customer Pays")
    supplier_charge = fields.Monetary(string="Supplier Keeps", currency_field="supplier_currency_id")
