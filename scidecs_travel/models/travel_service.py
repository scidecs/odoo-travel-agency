# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .compat import check_access, compute_taxes, document_tax_mode, refuse_values, sql_constraints, without_defaults

PARENTS = ("option_id", "package_id", "departure_id", "booking_id")
COUNTS = {"person": "people", "adult": "adults", "child": "children", "infant": "infants", "single": "single_rooms"}
# Set by the app's own steps only
OWN_STEPS = {"state", "cancel_charge", "supplier_charge", "kept_units", "is_fare", "is_charge", "invoice_line_ids"}
COPIED = ("sequence", "name", "day", "nights", "time_from", "time_to", "place_from", "place_to", "details", "basis", "cost_unit", "markup",
          "nonrefundable", "cancel_policy", "late_percent")
VOUCHERS = ("hotel", "transfer", "activity", "other")


def of(names, parents=PARENTS):
    return ["%s.%s" % (parent, name) for parent in parents for name in names]


class TravelService(models.Model):
    """One thing that is bought from a supplier and sold to a customer: on an option of a quotation, a package, a departure or a booking.

    ``price`` is always what the customer pays in the way prices are entered (with or without tax), ``cost`` what the supplier gets.
    """
    _name = "travel.service"
    _description = "Travel service"
    _order = "sequence, id"
    _check_company_auto = True

    option_id = fields.Many2one("travel.option", ondelete="cascade", index=True)
    package_id = fields.Many2one("travel.package", ondelete="cascade", index=True)
    departure_id = fields.Many2one("travel.departure", ondelete="cascade", index=True)
    booking_id = fields.Many2one("travel.booking", ondelete="cascade", index=True)
    sql_constraints(locals(), ("one_owner", "CHECK(num_nonnulls(option_id, package_id, departure_id, booking_id) = 1)",
                               "A service belongs to one option, package, departure or booking."))
    company_id = fields.Many2one("res.company", compute="_compute_owner", store=True, index=True, precompute=True)
    currency_id = fields.Many2one("res.currency", compute="_compute_owner", store=True, precompute=True)
    sequence = fields.Integer(default=10)
    type_id = fields.Many2one("travel.service.type", string="Kind", required=True, check_company=True, ondelete="restrict")
    kind = fields.Selection(related="type_id.kind", store=True, string="Kind of Service")
    name = fields.Char(string="Service", required=True)
    supplier_id = fields.Many2one("res.partner", index=True)

    day = fields.Integer(string="Day", default=1, help="Day of the trip. The date follows from it.")
    date = fields.Date(compute="_compute_date", store=True, readonly=False)
    nights = fields.Integer(help="For hotels: cost and price are per night.")
    date_end = fields.Date(string="Until", compute="_compute_date_end")
    time_from = fields.Float(string="Time")
    time_to = fields.Float(string="Until (time)")
    place_from = fields.Char(string="From")
    place_to = fields.Char(string="To")
    details = fields.Char(help="Room and meals, class and luggage, meeting point.")

    basis = fields.Selection([("each", "Number I type"), ("person", "Adults and children"), ("adult", "Adults"), ("child", "Children"), ("infant", "Infants"),
                              ("single", "Single rooms")], string="Counted by", default="each", required=True)
    quantity = fields.Float(compute="_compute_quantity", store=True, readonly=False, precompute=True, digits=(16, 2))
    cost_currency_id = fields.Many2one("res.currency", string="Supplier Currency", compute="_compute_cost_currency_id", store=True, readonly=False, precompute=True)
    rate = fields.Float(compute="_compute_rate", store=True, readonly=False, precompute=True, digits=(16, 6),
                        help="How much one unit of the supplier's currency is worth in the currency of the trip. Filled with today's Odoo rate; type your own if you like.")
    foreign = fields.Boolean(compute="_compute_foreign")
    cost_unit = fields.Float(string="Cost", digits="Product Price", help="What the supplier asks, for one, without tax.")
    markup = fields.Float(string="Markup %", compute="_compute_markup", store=True, readonly=False, precompute=True)
    price_unit = fields.Float(string="Price", digits="Product Price", compute="_compute_price_unit", store=True, readonly=False, precompute=True)
    tax_ids = fields.Many2many("account.tax", "travel_service_tax_rel", "service_id", "tax_id", string="Taxes", compute="_compute_tax_ids",
                               store=True, readonly=False, precompute=True, check_company=True, domain=[("type_tax_use", "=", "sale")])
    amount_untaxed = fields.Monetary(compute="_compute_amounts", store=True, string="Without Tax")
    amount_total = fields.Monetary(compute="_compute_amounts", store=True, string="Total")

    state = fields.Selection([("planned", "To Confirm"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")], string="Status", default="planned", required=True, readonly=True, copy=False)
    supplier_ref = fields.Char(string="Confirmation Number", copy=False)
    confirm_by = fields.Date(string="Confirm by", copy=False, help="Until when the supplier holds the price or the seats. Ticketing time limit for flights.")
    deposit = fields.Monetary(string="Supplier Deposit", currency_field="cost_currency_id", copy=False)
    deposit_by = fields.Date(string="Deposit Due", copy=False)
    balance_by = fields.Date(string="Rest Due", copy=False, help="Until when the supplier wants the rest, or everything if there is no deposit.")
    cancel_policy = fields.Selection([("none", "Never refunded"), ("until", "Free until a date"), ("free", "Always free")], string="Supplier's Cancellation", default="none", required=True)
    free_until = fields.Date(string="Free until", copy=False)
    late_percent = fields.Float(string="Kept after That Day %", default=100, help="What the supplier keeps when you cancel after the free date.")
    nonrefundable = fields.Boolean(string="Never Refunded to the Customer", compute="_compute_nonrefundable", store=True, readonly=False, precompute=True)

    is_fare = fields.Boolean(readonly=True, copy=False)  # the price of a group departure
    is_charge = fields.Boolean(readonly=True, copy=False)  # what a traveller who cancelled still pays
    cancel_charge = fields.Float(readonly=True, copy=False, digits="Product Price")
    supplier_charge = fields.Float(readonly=True, copy=False, digits="Product Price")
    kept_units = fields.Float(readonly=True, copy=False)  # billed for travellers who cancelled, and not given back by the supplier
    price_agreed = fields.Boolean(compute="_compute_price_agreed")

    invoice_line_ids = fields.One2many("account.move.line", "travel_service_id")
    invoiced = fields.Float(compute="_compute_invoiced", store=True, compute_sudo=True, digits="Product Price", string="Invoiced")
    billed = fields.Boolean(compute="_compute_supplier", store=True, compute_sudo=True, string="Supplier Bill")
    cost = fields.Monetary(compute="_compute_supplier", store=True, compute_sudo=True, string="Cost of the Trip", help="From the posted supplier bill, or the planned cost.")
    supplier_total = fields.Monetary(compute="_compute_supplier", store=True, compute_sudo=True, currency_field="cost_currency_id")
    supplier_paid = fields.Monetary(compute="_compute_supplier", store=True, compute_sudo=True, currency_field="cost_currency_id", string="Paid to Supplier")
    deposit_left = fields.Monetary(compute="_compute_supplier", store=True, compute_sudo=True, currency_field="cost_currency_id")
    balance_left = fields.Monetary(compute="_compute_supplier", store=True, compute_sudo=True, currency_field="cost_currency_id")

    # ------------------------------------------------------------------ where it belongs
    def _owner(self):
        return self.option_id or self.package_id or self.departure_id or self.booking_id

    @api.depends(*of(["company_id", "currency_id"]))
    def _compute_owner(self):
        for service in self:
            owner = service._owner()
            service.company_id = owner.company_id or self.env.company
            service.currency_id = owner.currency_id or self.env.company.currency_id

    @api.depends("day", *of(["date_from"], ("option_id", "departure_id", "booking_id")))
    def _compute_date(self):
        for service in self:
            start = (service.option_id or service.departure_id or service.booking_id).date_from
            service.date = fields.Date.add(start, days=max(service.day, 1) - 1) if start else service.date if not service._origin else False

    @api.depends("date", "nights")
    def _compute_date_end(self):
        for service in self:
            service.date_end = fields.Date.add(service.date, days=service.nights) if service.date and service.nights else False

    @api.depends("basis", *of(sorted(COUNTS.values())))
    def _compute_quantity(self):
        for service in self:
            owner = service._owner()
            service.quantity = (owner[COUNTS[service.basis]] if owner else 1) if service.basis in COUNTS else service.quantity or 1

    # ------------------------------------------------------------------ cost and price
    @api.depends("company_id")
    def _compute_cost_currency_id(self):
        for service in self:
            service.cost_currency_id = service.cost_currency_id or service.company_id.currency_id

    @api.depends("cost_currency_id", "currency_id")
    def _compute_rate(self):
        today = fields.Date.context_today(self)
        for service in self:
            company = service.company_id or self.env.company
            service.rate = self.env["res.currency"]._get_conversion_rate(service.cost_currency_id, service.currency_id, company, today) \
                if service.cost_currency_id and service.currency_id else 1.0

    @api.depends("cost_currency_id", "currency_id")
    def _compute_foreign(self):
        for service in self:
            service.foreign = bool(service.cost_currency_id) and service.cost_currency_id != service.currency_id

    @api.depends("type_id")
    def _compute_markup(self):
        for service in self:
            service.markup = service.type_id.markup

    @api.depends("type_id")
    def _compute_nonrefundable(self):
        for service in self:
            service.nonrefundable = service.type_id.nonrefundable

    @api.depends("booking_id.state")
    def _compute_price_agreed(self):
        for service in self:
            service.price_agreed = bool(service._origin.id and service.booking_id and service.booking_id.state != "draft")

    @api.depends("cost_unit", "rate", "markup")
    def _compute_price_unit(self):
        """On a confirmed booking the price is agreed: a new cost changes the profit, not the price."""
        for service in self:
            if service.cost_unit and not service.price_agreed:
                price = service.cost_unit * service.rate * (1 + service.markup / 100.0)
                service.price_unit = service.currency_id.round(price) if service.currency_id else price
            else:
                service.price_unit = service.price_unit

    @api.depends("type_id", "company_id", "booking_id.partner_id", "option_id.quote_id.partner_id")
    def _compute_tax_ids(self):
        for service in self:
            partner = service.booking_id.partner_id or service.option_id.quote_id.partner_id
            service.tax_ids = service.type_id._taxes("sale_tax_ids", service.company_id or self.env.company, partner)

    def _units(self):
        return self.quantity * (self.nights or 1)

    def _price_now(self):
        """What the customer has agreed to pay, in the way prices are entered."""
        return self.cancel_charge if self.state == "cancelled" else self.price_unit * self._units()

    def _cost_now(self):
        """What the supplier will ask, in the supplier's currency."""
        return self.supplier_charge if self.state == "cancelled" else self.cost_unit * (self._units() + self.kept_units)

    def _base_line(self):
        """For Odoo's tax engine: (record, product, taxes, price, quantity)."""
        price, quantity = (self.cancel_charge, 1.0) if self.state == "cancelled" else (self.price_unit, self._units())
        return self, self.type_id.sudo().product_id, self.sudo().tax_ids, price, quantity

    def _with_tax(self, price, quantity=1.0):
        currency = self.currency_id or self.env.company.currency_id
        taxes = self.sudo().tax_ids
        if not taxes:
            return currency.round(price * quantity), currency.round(price * quantity)
        result = compute_taxes(taxes, price, currency, quantity=quantity, product=self.type_id.sudo().product_id, mode=document_tax_mode(self.company_id.sudo()))
        return result["total_excluded"], result["total_included"]

    @api.depends("quantity", "nights", "price_unit", "tax_ids", "currency_id", "state", "cancel_charge")
    def _compute_amounts(self):
        for service in self:
            _record, _product, _taxes, price, quantity = service._base_line()
            service.amount_untaxed, service.amount_total = service._with_tax(price, quantity)

    # ------------------------------------------------------------------ invoices and supplier bills
    @api.depends("invoice_line_ids.parent_state", "invoice_line_ids.quantity", "invoice_line_ids.price_unit", "invoice_line_ids.discount")
    def _compute_invoiced(self):
        for service in self:
            total = 0.0
            for line in service.invoice_line_ids:
                if line.parent_state != "cancel" and line.move_id.move_type in ("out_invoice", "out_refund"):
                    amount = line.quantity * line.price_unit * (1 - (line.discount or 0.0) / 100.0)
                    total += amount if line.move_id.move_type == "out_invoice" else -amount
            service.invoiced = total

    def _supplier_lines(self):
        """Lines of bills and refunds that count."""
        return self.sudo().invoice_line_ids.filtered(lambda line: line.parent_state != "cancel" and line.move_id.move_type in ("in_invoice", "in_refund"))

    def _bill_diff(self, lines):
        """What these lines do not cover yet, in the supplier's currency. Below zero: the supplier has to give money back."""
        if self.state == "cancelled":
            sent = 0.0
            for line in lines:
                amount = line.quantity * line.price_unit * (1 - (line.discount or 0.0) / 100.0)
                amount = line.currency_id._convert(amount, self.cost_currency_id, line.company_id, line.move_id.date or fields.Date.context_today(self))
                sent += amount if line.move_id.move_type == "in_invoice" else -amount
            return self.cost_currency_id.round(self.supplier_charge - sent)
        return self.cost_currency_id.round(self.cost_unit * (self._units() + self.kept_units - lines._travel_covered()))

    def _to_bill(self):
        """What the next bill (above zero) or refund (below zero) is about."""
        return self._bill_diff(self._supplier_lines()) if self.supplier_id else 0.0

    @api.depends("quantity", "nights", "cost_unit", "rate", "state", "supplier_charge", "kept_units", "deposit", "deposit_by", "cost_currency_id", "currency_id",
                 "invoice_line_ids.quantity", "invoice_line_ids.price_unit", "invoice_line_ids.travel_units", "invoice_line_ids.parent_state", "invoice_line_ids.balance", "invoice_line_ids.price_total", "invoice_line_ids.move_id.amount_residual",
                 "invoice_line_ids.move_id.payment_state")
    def _compute_supplier(self):
        for service in self:
            company, own = service.company_id or self.env.company, service.cost_currency_id or self.env.company.currency_id
            lines = service._supplier_lines()
            posted = lines.filtered(lambda line: line.parent_state == "posted")
            if posted._travel_undone():  # a wrong bill that accounting reversed: the planned cost counts again
                lines, posted = lines - posted, posted.browse()
            service.billed = bool(lines)
            total = left = own.round(service._cost_now())
            cost = service._cost_now() * service.rate
            if posted:
                total = left = cost = 0.0
                for line in posted:
                    move, sign = line.move_id, 1 if line.move_id.move_type == "in_invoice" else -1
                    day = move.date or fields.Date.context_today(self)
                    amount = line.currency_id._convert(line.price_total, own, company, day)
                    total += sign * amount
                    left += sign * amount * (1 - move._travel_paid_part())
                    cost += company.currency_id._convert(line.balance, service.currency_id, company, day, round=False)
                more = max(service._bill_diff(posted), 0.0)  # travellers added after the bill
                total, left, cost = total + more, left + more, cost + more * service.rate
            service.cost = (service.currency_id or company.currency_id).round(cost)
            service.supplier_total = total
            service.supplier_paid = own.round(total - left)
            deposit = service.deposit if service.deposit_by else 0.0  # without a day it is part of the rest
            service.deposit_left = min(max(own.round(deposit - service.supplier_paid), 0.0), max(left, 0.0))
            service.balance_left = max(own.round(left - service.deposit_left), 0.0)

    # ------------------------------------------------------------------ cancelling
    def _customer_rule(self, percent, price):
        """What the customer pays for a cancelled service with this price."""
        return self.currency_id.round(price if self.nonrefundable or self.is_charge else price * percent / 100.0)

    def _supplier_rule(self, day, cost):
        """What the supplier keeps when the service is cancelled on this day."""
        if self.booking_id.state == "draft" and self.state == "planned":  # nothing was ordered yet
            return 0.0
        if self.cancel_policy == "free" or (self.cancel_policy == "until" and self.free_until and day <= self.free_until):
            return 0.0
        part = self.late_percent if self.cancel_policy == "until" else 100.0
        return self.cost_currency_id.round(cost * part / 100.0)

    def _supplier_keeps(self, day):
        """The same for all that is left of the service, with what the supplier kept for travellers who cancelled earlier."""
        return self.cost_currency_id.round(self._supplier_rule(day, self.cost_unit * self._units()) + self.cost_unit * self.kept_units)

    # ------------------------------------------------------------------ checks and records
    @api.constrains("quantity", "nights", "price_unit", "cost_unit", "rate", "late_percent", "day")
    def _check_numbers(self):
        for service in self:
            if service.day < 1:
                raise ValidationError(self.env._("The first day of a trip is day 1."))
            if min(service.quantity, service.nights, service.price_unit, service.cost_unit) < 0:
                raise ValidationError(self.env._("Quantity, nights, cost and price of %s can't be negative.", service.name))
            if service.rate <= 0:
                raise ValidationError(self.env._("The exchange rate of %s must be above zero.", service.name))
            if not 0 <= service.late_percent <= 100:
                raise ValidationError(self.env._("What the supplier keeps is between 0 and 100 percent."))

    @api.constrains("deposit", "cost_unit")
    def _check_deposit(self):  # not when the number of travellers changes: that must stay possible
        for service in self:
            if service.deposit < 0:
                raise ValidationError(self.env._("The deposit for %s can't be negative.", service.name))
            if service.departure_id or service.state == "cancelled" or service.billed:  # a new departure has no travellers yet
                continue
            if service.deposit > service.cost_currency_id.round(service.cost_unit * service._units()):
                raise ValidationError(self.env._("The deposit for %s is higher than its cost.", service.name))

    @api.constrains("cancel_policy", "free_until", "booking_id", "departure_id")
    def _check_free_until(self):
        for service in self:
            if service.cancel_policy == "until" and not service.free_until and (service.booking_id or service.departure_id):
                raise ValidationError(self.env._("Enter until which date %s can be cancelled free of charge.", service.name))

    @api.onchange("type_id")
    def _onchange_type_id(self):
        if self.type_id and not self.name:
            self.name = self.type_id.name

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS)
            self = without_defaults(self, OWN_STEPS)
        if all(any(vals.get(name) for name in PARENTS) for vals in vals_list):  # "New Booking" on a departure sends default_departure_id along
            self = without_defaults(self, PARENTS)
        services = super().create(vals_list)
        services._check_open()
        return services

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS | set(PARENTS))
            self._check_open()
            if set(vals) - {"sequence"}:
                self._check_charge()
        if "tax_ids" in vals and any(not service.currency_id.is_zero(service.sudo().invoiced) for service in self):
            before = {service: service.sudo().tax_ids for service in self}
            result = super().write(vals)
            for service, taxes in before.items():
                if service.sudo().tax_ids != taxes:
                    raise UserError(self.env._("%s is already invoiced with its taxes. Cancel or credit the invoice first, then change them.", service.name))
            return result
        return super().write(vals)

    def _check_charge(self):
        """What somebody who cancelled still pays: only a manager may change it."""
        if not self.env.su and any(service.is_charge for service in self) and not self.env.user.has_group("scidecs_travel.group_travel_manager"):
            raise AccessError(self.env._("Only a travel manager can change a cancellation charge."))

    def unlink(self):
        self._check_open()
        self._check_charge()
        for service in self:
            if service.sudo().invoice_line_ids.filtered(lambda line: line.parent_state != "cancel"):
                raise UserError(self.env._("%s is on an invoice or a supplier bill and can't be deleted. Set its price to zero and invoice the difference.", service.name))
        return super().unlink()

    def _check_open(self):
        if self.env.su:
            return
        for service in self:
            if service.booking_id.state == "cancelled" or service.state == "cancelled":
                raise UserError(self.env._("%s is cancelled and can't be changed.", service.booking_id.name or service.name))
            if service.option_id.quote_id.state == "accepted":
                raise UserError(self.env._("%s is accepted. Change the booking instead.", service.option_id.quote_id.name))

    def action_confirm(self):
        """The supplier confirmed it."""
        for service in self:
            if service.state != "planned" or not (service.booking_id or service.departure_id):
                raise UserError(self.env._("%s can't be confirmed now.", service.name))
        self._check_write()
        self.sudo().write({"state": "confirmed"})
        return True

    def action_unconfirm(self):
        if any(service.state != "confirmed" for service in self):
            raise UserError(self.env._("Only a confirmed service can go back."))
        self._check_write()
        self.sudo().write({"state": "planned"})
        return True

    def _check_write(self):
        check_access(self, "write")

    def _copies(self, currency, company, with_price=True):
        """Values for the same services on another trip. The date follows from the day there."""
        result = []
        for service in self.filtered(lambda service: not service.is_charge and service.state != "cancelled"):
            vals = {name: service[name] for name in COPIED}
            vals.update(type_id=service.type_id.id, supplier_id=service.supplier_id.id, cost_currency_id=service.cost_currency_id.id)
            if service.basis == "each":
                vals["quantity"] = service.quantity
            if service.currency_id == currency:
                vals["rate"] = service.rate
            if not with_price:
                vals.update(price_unit=0.0, markup=0.0)
            elif service.currency_id == currency or not service.cost_unit:
                vals["price_unit"] = service.currency_id._convert(service.price_unit, currency, company, fields.Date.context_today(self))
            if vals["cancel_policy"] == "until":  # the date is not known yet
                vals["cancel_policy"] = "none"
            result.append((0, 0, vals))
        return result

    # ------------------------------------------------------------------ supplier bills
    def _make_bills(self):
        """A draft bill per supplier and currency for what is not billed yet, and a draft refund for what the supplier has to give back."""
        moves = self.env["account.move"]
        groups = {}
        for service in self:
            diff = service._to_bill()
            if diff:
                groups.setdefault((service.supplier_id, service.cost_currency_id, "in_invoice" if diff > 0 else "in_refund"), []).append((service, abs(diff)))
        for (supplier, currency, move_type), items in groups.items():
            company = items[0][0].company_id
            owners = [service._owner() for service, _amount in items]
            days = [day for service, _amount in items for day in (service.deposit_by, service.balance_by) if day]
            lines = []
            for service, amount in items:
                units = amount / service.cost_unit if service.cost_unit else 0.0
                plain = service.state != "cancelled" and service.kept_units == 0 and move_type == "in_invoice"
                lines.append((0, 0, {
                    "name": service._line_name(), "product_id": service.type_id.product_id.id, "travel_service_id": service.id, "travel_units": units,
                    "quantity": units if plain else 1, "price_unit": service.cost_unit if plain else amount,
                    "tax_ids": [(6, 0, service.type_id._taxes("purchase_tax_ids", company, supplier).ids)]}))
            moves |= self.env["account.move"].with_company(company).create({
                "move_type": move_type, "partner_id": supplier.id, "currency_id": currency.id, "invoice_origin": ", ".join(sorted({owner.display_name for owner in owners})),
                "travel_booking_id": owners[0].id if len({owner for owner in owners}) == 1 and owners[0]._name == "travel.booking" else False,
                **({"invoice_payment_term_id": False, "invoice_date_due": min(days)} if days and move_type == "in_invoice" else {}),
                "invoice_line_ids": lines})
        if not moves:
            raise UserError(self.env._("There is nothing to bill: every service with a supplier and a cost already has a bill."))
        return moves

    def _never_refunded(self):
        """Names for the conditions on paper, each once."""
        return list(dict.fromkeys(self.filtered(lambda service: service.nonrefundable and not service.is_charge and service.state != "cancelled").mapped("name")))

    def _line_name(self):
        """On invoices and bills."""
        parts = [self.name]
        if self.date and self.kind != "package":
            parts.append(fields.Date.to_string(self.date) if not self.nights else "%s - %s" % (fields.Date.to_string(self.date), fields.Date.to_string(self.date_end)))
        return ", ".join(parts)

    def _clock(self, name):
        """14.5 as 14:30; an empty time prints nothing."""
        value = self[name]
        return "%02d:%02d" % divmod(round(value * 60), 60) if value else ""

    def _route(self):
        return " - ".join(place for place in (self.place_from, self.place_to) if place)
