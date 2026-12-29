# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .compat import check_access, refuse_values, use_new_icons, without_defaults
from .travel_package import MANAGER, TAKEN
from .travel_quote import _totals

OWN_STEPS = {"name", "state", "cancelled_on", "cancel_reason", "quote_id"}
FARE_COUNTS = ("adults", "children", "infants", "single_rooms")
FARES = {"adult": "price_adult", "child": "price_child", "infant": "price_infant", "single": "price_single"}


class TravelBooking(models.Model):
    _name = "travel.booking"
    _description = "Travel booking"
    _inherit = ["travel.trip", "mail.thread", "mail.activity.mixin"]
    _order = "date_from, id"
    _rec_names_search = ["name", "title", "partner_id.name"]

    name = fields.Char(string="Booking", required=True, readonly=True, copy=False, default="/")
    title = fields.Char(string="Trip")
    state = fields.Selection([("draft", "Not Confirmed"), ("confirmed", "Confirmed"), ("done", "Travelled"), ("cancelled", "Cancelled")], string="Status", default="draft",
                             required=True, readonly=True, copy=False, tracking=True, index=True)
    enquiry_id = fields.Many2one("travel.enquiry", index=True, check_company=True, ondelete="set null", copy=False)
    quote_id = fields.Many2one("travel.quote", string="Quotation", readonly=True, index=True, check_company=True, ondelete="restrict", copy=False)
    departure_id = fields.Many2one("travel.departure", string="Group Departure", index=True, check_company=True, ondelete="restrict", tracking=True,
                                   domain=[("state", "=", "open")])
    seats_left = fields.Integer(related="departure_id.seats_left")
    partner_id = fields.Many2one("res.partner", string="Customer", required=True, index=True, tracking=True)
    phone = fields.Char(related="partner_id.phone")
    hold_until = fields.Date(string="Hold Seats until", copy=False, help="While the booking is not confirmed, the seats are kept until the end of this day.")
    date_from = fields.Date(tracking=True)
    passenger_ids = fields.One2many("travel.passenger", "booking_id", string="Names", copy=False)
    service_ids = fields.One2many("travel.service", "booking_id", string="Services", copy=True)
    day_ids = fields.One2many("travel.day", "booking_id", string="Itinerary", copy=True)
    instalment_ids = fields.One2many("travel.instalment", "booking_id", string="Payment Plan", copy=False)
    visa_ids = fields.One2many("travel.visa", "booking_id", string="Visas", groups="scidecs_travel.group_travel_documents")
    includes = fields.Text(string="Included")
    excludes = fields.Text(string="Not Included")
    emergency = fields.Char(string="Emergency Contact", help="Printed on the itinerary and the vouchers.")
    internal_note = fields.Text(help="Never printed.")
    cancelled_on = fields.Date(readonly=True, copy=False)
    cancel_reason = fields.Char(readonly=True, copy=False)
    warnings = fields.Text(compute="_compute_warnings", string="To Check")

    amount_untaxed = fields.Monetary(compute="_compute_amounts", store=True, string="Without Tax")
    amount_tax = fields.Monetary(compute="_compute_amounts", store=True, string="Tax")
    amount_total = fields.Monetary(compute="_compute_amounts", store=True, string="Total", tracking=True)
    amount_paid = fields.Monetary(compute="_compute_paid", store=True, compute_sudo=True, string="Paid")
    balance = fields.Monetary(compute="_compute_paid", store=True, compute_sudo=True, string="Still to Pay", help="Below zero: the customer gets money back.")
    to_invoice = fields.Boolean(compute="_compute_to_invoice", store=True, compute_sudo=True)
    own_cost = fields.Monetary(compute="_compute_own_cost", store=True, compute_sudo=True, string="Cost of Services")
    group_cost = fields.Monetary(compute="_compute_profit", store=True, compute_sudo=True, string="Share of Group Cost")
    profit = fields.Monetary(compute="_compute_profit", store=True, compute_sudo=True)
    margin = fields.Float(compute="_compute_profit", store=True, compute_sudo=True, string="Profit %")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company Currency")
    sales_company = fields.Monetary(compute="_compute_profit", store=True, compute_sudo=True, string="Sales", currency_field="company_currency_id")
    cost_company = fields.Monetary(compute="_compute_profit", store=True, compute_sudo=True, string="Costs", currency_field="company_currency_id")
    profit_company = fields.Monetary(compute="_compute_profit", store=True, compute_sudo=True, string="Profit in Company Currency", currency_field="company_currency_id")

    move_ids = fields.One2many("account.move", "travel_booking_id", string="Invoices and Bills")
    payment_ids = fields.One2many("account.payment", "travel_booking_id", string="Payments")
    invoice_count = fields.Integer(compute="_compute_counts", compute_sudo=True)
    bill_count = fields.Integer(compute="_compute_counts", compute_sudo=True)
    visa_count = fields.Integer(compute="_compute_counts", compute_sudo=True)
    to_bill = fields.Boolean(compute="_compute_counts", compute_sudo=True)

    # ------------------------------------------------------------------ money
    @api.depends("service_ids.amount_total", "service_ids.amount_untaxed", "service_ids.tax_ids", "partner_id", "currency_id")
    def _compute_amounts(self):
        for booking in self:
            booking.amount_untaxed, booking.amount_tax, booking.amount_total = _totals(booking.service_ids, booking)

    @api.depends("amount_total", "move_ids.state", "move_ids.amount_total", "move_ids.amount_residual", "move_ids.payment_state", "payment_ids.state",
                 "payment_ids.move_id.line_ids.amount_residual_currency")
    def _compute_paid(self):
        """Money that really came in, less money that went back. Credit notes only move the debt, they are no payment."""
        for booking in self:
            paid = 0.0
            for move in booking.move_ids.filtered(lambda move: move.state == "posted" and move.move_type in ("out_invoice", "out_refund")):
                sign = 1 if move.move_type == "out_invoice" else -1
                paid += sign * move.currency_id._convert(move.amount_total * move._travel_paid_part(), booking.currency_id, booking.company_id, move.date)
            for line in booking.payment_ids._travel_open_lines():
                paid -= line.currency_id._convert(line.amount_residual_currency, booking.currency_id, booking.company_id, line.date)
            booking.amount_paid = booking.currency_id.round(paid)
            booking.balance = booking.currency_id.round(booking.amount_total - paid)

    @api.depends("state", "service_ids.invoiced", "service_ids.price_unit", "service_ids.quantity", "service_ids.nights", "service_ids.state", "service_ids.cancel_charge")
    def _compute_to_invoice(self):
        for booking in self:
            booking.to_invoice = booking.state != "draft" and any(not booking.currency_id.is_zero(service._price_now() - service.invoiced) for service in booking.service_ids)

    @api.depends("service_ids.cost")
    def _compute_own_cost(self):
        for booking in self:
            booking.own_cost = sum(booking.service_ids.mapped("cost"))

    @api.depends("amount_untaxed", "own_cost", "state", "people", "date_from", "departure_id.cost", "departure_id.people")
    def _compute_profit(self):
        for booking in self:
            currency, company = booking.currency_id or booking.company_id.currency_id, booking.company_id
            group = booking.departure_id
            share = group.cost * booking.people / group.people if booking.state in TAKEN and group.people else 0.0
            booking.group_cost = group.currency_id._convert(share, currency, company, fields.Date.context_today(self)) if share else 0.0
            booking.profit = booking.amount_untaxed - booking.own_cost - booking.group_cost
            booking.margin = 100.0 * booking.profit / booking.amount_untaxed if booking.amount_untaxed else 0.0
            day = min(booking.date_from or fields.Date.context_today(self), fields.Date.context_today(self))
            for name, amount in (("sales_company", booking.amount_untaxed), ("cost_company", booking.own_cost + booking.group_cost), ("profit_company", booking.profit)):
                booking[name] = currency._convert(amount, company.currency_id, company, day)

    @api.depends("move_ids", "service_ids.invoice_line_ids", "service_ids.billed", "service_ids.cost", "service_ids.quantity", "service_ids.supplier_id", "service_ids.state", "visa_ids", "state")
    def _compute_counts(self):
        for booking in self:
            booking.invoice_count = len(booking._invoices())
            booking.bill_count = len(booking._bills())
            booking.visa_count = len(booking.visa_ids)
            booking.to_bill = booking.state != "draft" and any(service._to_bill() for service in booking.service_ids)

    def _invoices(self):
        return self.move_ids.filtered(lambda move: move.move_type in ("out_invoice", "out_refund"))

    def _bills(self):
        return self.service_ids.invoice_line_ids.move_id.filtered(lambda move: move.move_type in ("in_invoice", "in_refund"))

    # ------------------------------------------------------------------ both sides, by date
    def _customer_by(self, day):
        """What the customer has paid, or has to pay by this day, whichever is more."""
        planned = sum(line.amount for line in self.instalment_ids if line.date and line.date <= day)
        return max(planned, self.amount_paid)

    def _money_gap(self):
        """The first day on which the suppliers want more than the customer has to have paid: (day, suppliers, customer) or None."""
        wanted = []
        for service in self.service_ids.filtered(lambda service: service.state != "cancelled" and service.supplier_id):
            deposit = min(service.deposit, service.supplier_total)
            if deposit and service.deposit_by:
                wanted.append((service.deposit_by, deposit * service.rate))
            if service.balance_by:
                wanted.append((service.balance_by, (service.supplier_total - (deposit if service.deposit_by else 0.0)) * service.rate))
        total = 0.0
        for index, (day, amount) in enumerate(sorted(wanted)):
            total += amount
            if index + 1 < len(wanted) and sorted(wanted)[index + 1][0] == day:
                continue
            due = self._customer_by(day)
            if self.currency_id.compare_amounts(total, due) > 0:
                return day, total, due
        return None

    @api.depends("state", "hold_until", "adults", "children", "infants", "date_from", "date_to", "passenger_ids.state", "passenger_ids.passport_state", "amount_paid", "amount_total",
                 "instalment_ids.amount", "instalment_ids.date", "service_ids.state", "service_ids.confirm_by", "service_ids.deposit", "service_ids.deposit_by",
                 "service_ids.balance_by", "service_ids.free_until", "service_ids.cancel_policy", "service_ids.supplier_total", "departure_id.people", "profit")
    def _compute_warnings(self):
        for booking in self:
            booking.warnings = "\n".join(booking._warnings()) if booking.state in ("draft", "confirmed") and booking.id else False

    def _warnings(self):
        self.ensure_one()
        today, result = fields.Date.context_today(self), []
        day_text = lambda day: day.strftime("%d %b %Y")
        soon = fields.Date.add(today, days=3)
        if self.state == "draft" and self.hold_until and self.hold_until < today:
            result.append(self.env._("The seats were held until %s and are free again.", day_text(self.hold_until)))
        gap = self._money_gap()
        if gap:
            result.append(self.env._("By %(day)s the suppliers want %(supplier)s, but the customer has to have paid only %(customer)s by then.",
                            day=day_text(gap[0]), supplier=self._money(gap[1]), customer=self._money(gap[2])))
        for service in self.service_ids.filtered(lambda service: service.state != "cancelled"):
            if service.cancel_policy == "until" and service.free_until and service.free_until >= today and \
                    self.currency_id.compare_amounts(self._customer_by(service.free_until), self.amount_total) < 0:
                result.append(self.env._("%(service)s can be cancelled free of charge until %(day)s. The customer has not paid everything by then.",
                                service=service.name, day=day_text(service.free_until)))
            if service.state == "planned" and service.confirm_by and service.confirm_by <= soon:
                result.append(self.env._("%(service)s has to be confirmed by %(day)s.", service=service.name, day=day_text(service.confirm_by)))
        active = self.passenger_ids.filtered(lambda person: person.state == "active")
        number = self.adults + self.children + self.infants
        if len(active) != number:
            result.append(self.env._("%(names)s of %(number)s travellers are entered by name.", names=len(active), number=number))
        for person in active:
            if person.passport_state == "missing":
                result.append(self.env._("%s: no passport is entered.", person.name))
            elif person.passport_state == "soon":
                result.append(self.env._("%s: the passport expires too soon for this trip.", person.name))
        for visa in self.sudo().visa_ids.filtered("warning"):
            result.append("%s: %s" % (visa.traveller_id.name, visa.warning))
        if self.departure_id and self.departure_id.people < self.departure_id.min_people:
            result.append(self.env._("The group has %(people)s of the %(needed)s travellers it needs.", people=self.departure_id.people, needed=self.departure_id.min_people))
        if self.state == "confirmed" and self.profit < 0:
            result.append(self.env._("The booking makes a loss of %s.", self._money(-self.profit)))
        return result

    # ------------------------------------------------------------------ records
    @api.onchange("departure_id")
    def _onchange_departure_id(self):
        for name, value in self._departure_values(self.departure_id).items():
            self[name] = value

    @api.model
    def _departure_values(self, departure):
        if not departure:
            return {}
        return {"date_from": departure.date_from, "date_to": departure.date_to, "destination_id": departure.destination_id.id, "currency_id": departure.currency_id.id,
                "terms_id": departure.terms_id.id, "title": departure.package_id.name, "includes": departure.package_id.includes, "excludes": departure.package_id.excludes}

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals, OWN_STEPS - {"quote_id"})
            self = without_defaults(self, OWN_STEPS)
        for vals in vals_list:
            departure = self.env["travel.departure"].browse(vals.get("departure_id") or self.env.context.get("default_departure_id") or False)
            if departure:
                if departure.state != "open":
                    raise UserError(self.env._("%s is not open for sale.", departure.name))
                vals.update({name: value for name, value in self._departure_values(departure).items() if name in ("date_from", "date_to", "currency_id") or not vals.get(name)})
                if not vals.get("day_ids"):
                    vals["day_ids"] = departure.package_id.day_ids._copies()
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].sudo().next_by_code("travel.booking") or "/"
        bookings = super().create(vals_list)
        for booking in bookings:
            booking._sync_fares()
            if not booking.instalment_ids:
                booking._make_plan()
        bookings.departure_id._check_seats()
        return bookings

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, OWN_STEPS | {"company_id"})
            self._check_agreed(vals)
        trip = {"departure_id", "date_from", "date_to", "adults", "children", "infants", "single_rooms", "currency_id", "partner_id", "terms_id"}
        if trip & set(vals) and not self.env.su:
            self._check_state("draft", "confirmed")
        for booking in self:
            if "currency_id" in vals and vals["currency_id"] != booking.currency_id.id and (booking.service_ids or booking.payment_ids):
                raise UserError(self.env._("Choose the currency before you add services."))
            if "partner_id" in vals and vals["partner_id"] != booking.partner_id.id and (booking.sudo()._invoices() or booking.sudo().payment_ids):
                raise UserError(self.env._("%s already has an invoice or a payment, so the customer can't be changed.", booking.name))
        if "departure_id" in vals:
            departure = self.env["travel.departure"].browse(vals["departure_id"] or False)
            if departure and departure.state != "open" and any(booking.departure_id != departure for booking in self):
                raise UserError(self.env._("%s is not open for sale.", departure.name))
            if any(departure.currency_id != booking.currency_id for booking in self if departure and booking.service_ids):
                raise UserError(self.env._("The departure is sold in another currency."))
            moved = self.filtered(lambda booking: departure and booking.departure_id != departure)
            vals = {**{name: value for name, value in self._departure_values(departure).items() if name in ("date_from", "date_to")}, **vals}
            if not departure:
                self.service_ids.filtered(lambda service: service.is_fare).unlink()
        elif {"date_from", "date_to"} & set(vals) and not self.env.su and any(
                booking.departure_id and fields.Date.to_date(vals.get(name, booking[name])) != booking.departure_id[name] for booking in self for name in ("date_from", "date_to")):
            raise UserError(self.env._("The dates come from the group departure."))
        starts = {booking: booking.date_from for booking in self}
        result = super().write(vals)
        if "departure_id" in vals:
            for booking in moved:
                booking._sync_fares(renew=True)
        if {"departure_id", "adults", "children", "infants", "single_rooms"} & set(vals):
            for booking in self:
                booking._sync_fares()
        if {"departure_id", "adults", "children", "hold_until"} & set(vals):
            self.departure_id._check_seats()
        if {"date_from", "terms_id"} & set(vals):
            for booking in self.filtered(lambda booking: booking.state == "draft" and not booking.amount_paid):
                booking._make_plan()
        if "date_from" in vals:
            today = fields.Date.context_today(self)
            for booking in self.filtered(lambda booking: booking.state != "draft" or booking.amount_paid):  # what is still to pay moves with the trip
                start = starts[booking]
                for line in booking.instalment_ids.filtered(lambda line: line.kind == "rest" and line.left > 0 and line.date and line.date > today):
                    if start and booking.date_from:
                        line.date = max(line.date + (booking.date_from - start), today)
        return result

    def _check_agreed(self, vals):
        """On a confirmed booking only a manager can go round the cancellation charges."""
        if self.env.user.has_group(MANAGER):
            return
        for booking in self.filtered(lambda booking: booking.state == "confirmed"):
            if any(name in vals and (vals[name] or 0) < booking[name] for name in FARE_COUNTS):
                raise UserError(self.env._("%s is confirmed. Use Cancel, Some travellers, so that the charges are worked out.", booking.name))
            if "terms_id" in vals and vals["terms_id"] != booking.terms_id.id:
                group = self.env["travel.departure"].browse(vals.get("departure_id") or False)
                if not group or vals["terms_id"] != group.terms_id.id:
                    raise AccessError(self.env._("Only a travel manager can change the booking conditions of a confirmed booking."))

    def copy_data(self, default=None):
        """The same trip again: without group fares, which are made new, and without charges of people who cancelled."""
        result = super().copy_data(default)
        for booking, vals in zip(self, result):
            if "service_ids" in vals and "service_ids" not in (default or {}):
                services = booking.service_ids.filtered(lambda service: not service.is_fare and not service.is_charge)
                vals["service_ids"] = []
                for service in services:
                    data = dict(service.copy_data()[0], cancel_policy="none" if service.cancel_policy == "until" else service.cancel_policy)
                    data.pop("date", None)  # follows from the day of the trip
                    vals["service_ids"].append((0, 0, data))
        return result

    def unlink(self):
        for booking in self:
            if booking.state != "draft" or booking.sudo().move_ids or booking.sudo().payment_ids or booking.sudo().visa_ids:
                raise UserError(self.env._("Only a booking that is not confirmed and has no invoice, payment or visa can be deleted. Cancel %s instead.", booking.name))
        quotes = self.quote_id
        result = super().unlink()
        for quote in quotes.sudo().filtered(lambda quote: quote.state == "accepted" and not quote.booking_ids):  # the customer can choose again
            quote.write({"state": "sent", "accepted_option_id": False})
            quote.enquiry_id.filtered(lambda enquiry: enquiry.state == "won")._set_state("quoted")
        return result

    def _check_state(self, *states):
        for booking in self:
            if booking.state not in states:
                raise UserError(self.env._("%(booking)s is %(state)s: this step is not possible now.", booking=booking.name,
                                           state=dict(self._fields["state"]._description_selection(self.env))[booking.state]))

    def _set_state(self, state, **vals):
        check_access(self, "write")
        self.sudo().write(dict(vals, state=state))

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only a travel manager can do this."))

    def _sync_fares(self, renew=False):
        """The price lines of a group departure: one for adults, children, infants and single rooms when there are any."""
        self.ensure_one()
        departure = self.departure_id
        if not departure or self.state == "cancelled":
            return
        names = {"adult": self.env._("%s, adult", departure.package_id.name), "child": self.env._("%s, child", departure.package_id.name),
                 "infant": self.env._("%s, infant", departure.package_id.name), "single": self.env._("Single room extra")}
        have = {service.basis: service for service in self.service_ids.filtered(lambda service: service.is_fare and service.state != "cancelled")}
        for index, (basis, field) in enumerate(FARES.items()):
            number = {"adult": self.adults, "child": self.children, "infant": self.infants, "single": self.single_rooms}[basis]
            if number and basis not in have:
                self.env["travel.service"].sudo().create({"booking_id": self.id, "type_id": departure.type_id.id, "name": names[basis], "basis": basis, "is_fare": True,
                                                          "sequence": index, "price_unit": departure[field], "cancel_policy": "free"})
            elif basis in have and renew:  # moved to another departure
                have[basis].sudo().write({"type_id": departure.type_id.id, "name": names[basis], "price_unit": departure[field]})

    # ------------------------------------------------------------------ payment plan
    def _make_plan(self):
        """From the booking conditions: a deposit now and the rest before departure, or everything now when the trip is close."""
        self.ensure_one()
        today, terms = fields.Date.context_today(self), self.terms_id
        rest = fields.Date.subtract(self.date_from, days=terms.balance_days) if self.date_from else False
        lines = [(5, 0, 0)]
        if terms and 0 < terms.deposit_percent < 100 and rest and rest > today:
            lines.append((0, 0, {"name": self.env._("Deposit"), "date": today, "kind": "percent", "value": terms.deposit_percent}))
            lines.append((0, 0, {"name": self.env._("Rest"), "date": rest, "kind": "rest"}))
        else:
            late = terms and terms.deposit_percent == 0 and rest and rest > today
            lines.append((0, 0, {"name": self.env._("Full payment"), "date": rest if late else today, "kind": "rest"}))
        self.instalment_ids = lines

    def action_make_plan(self):
        self._check_state("draft", "confirmed")
        for booking in self:
            booking._make_plan()
        return True

    # ------------------------------------------------------------------ steps
    def action_confirm(self):
        for booking in self:
            booking._check_state("draft")
            if not booking.date_from or not booking.date_to:
                raise UserError(self.env._("Enter the departure and the return first."))
            if not booking.service_ids:
                raise UserError(self.env._("Add at least one service first."))
            if booking.departure_id and booking.departure_id.state != "open":
                raise UserError(self.env._("%s is not open for sale.", booking.departure_id.name))
            booking._set_state("confirmed", hold_until=False)
            if not booking.instalment_ids:
                booking._make_plan()
            booking.departure_id._check_seats()
            booking.enquiry_id.filtered(lambda enquiry: enquiry.state != "won")._set_state("won")
        return True

    def action_done(self):
        self._check_state("confirmed")
        self._set_state("done")
        return True

    def action_not_done(self):
        self._check_state("done")
        self._set_state("confirmed")
        return True

    def action_reopen(self):
        """A manager takes a cancellation back. Seats and services have to be confirmed again."""
        self._check_manager()
        self._check_state("cancelled")
        for booking in self:
            booking.service_ids.sudo().write({"state": "planned", "cancel_charge": 0.0, "supplier_charge": 0.0})
            booking._set_state("draft", cancelled_on=False, cancel_reason=False)
            booking._sync_fares()
            booking.sudo()._make_plan()
        return True

    def action_cancel(self):
        self.ensure_one()
        self._check_state("draft", "confirmed")
        wizard = self.env["travel.cancel"].create({"booking_id": self.id})
        return {"type": "ir.actions.act_window", "name": self.env._("Cancel Booking"), "res_model": "travel.cancel", "res_id": wizard.id, "view_mode": "form",
                "views": [(False, "form")], "target": "new"}

    def _cancel(self, day, charges, supplier_charges, reason):
        """Cancel the whole booking. ``charges`` and ``supplier_charges`` are by service id; the wizard has checked who may do this."""
        self.ensure_one()
        booking = self.sudo()
        for service in booking.service_ids.filtered(lambda service: service.state != "cancelled"):
            service.write({"cancel_charge": charges.get(service.id, 0.0), "supplier_charge": supplier_charges.get(service.id, 0.0), "state": "cancelled"})
        booking.write({"state": "cancelled", "cancelled_on": day, "cancel_reason": reason, "hold_until": False})
        booking.visa_ids.filtered(lambda visa: visa.state in ("papers", "ready"))._step(("papers", "ready"), "cancelled")
        booking.instalment_ids = [(5, 0, 0), (0, 0, {"name": self.env._("Cancellation charge"), "date": day, "kind": "rest"})]
        booking.message_post(body=self.env._("Cancelled. The customer pays %(charge)s, the suppliers keep %(supplier)s. Reason: %(reason)s", charge=booking._money(booking.amount_total),
                                             supplier=booking._money(booking.own_cost), reason=reason or "-"), subtype_xmlid="mail.mt_note")

    # ------------------------------------------------------------------ invoices, bills and payments
    def _make_invoice(self):
        """A draft for the difference between what is agreed and what is already invoiced: an invoice, or a credit note when it is less."""
        self.ensure_one()
        lines, total = [], 0.0
        for service in self.service_ids:
            price, before = service._price_now(), service.invoiced
            if self.currency_id.is_zero(price - before):
                continue
            total += price - before
            if self.currency_id.is_zero(before):
                quantity = 1.0 if service.state == "cancelled" else service._units()
                unit = service.cancel_charge if service.state == "cancelled" else service.price_unit
                name = self.env._("Cancellation charge: %s", service._line_name()) if service.state == "cancelled" else service._line_name()
            else:
                quantity, unit = 1.0, price - before
                name = self.env._("Cancelled: %s", service._line_name()) if service.state == "cancelled" else self.env._("Change: %s", service._line_name())
            lines.append((service, name, quantity, unit))
        if not lines:
            raise UserError(self.env._("Everything is already invoiced."))
        sign = 1 if total >= 0 else -1
        position = self.env["account.fiscal.position"].with_company(self.company_id)._get_fiscal_position(self.partner_id)
        due = self.instalment_ids.filtered(lambda line: line.left > 0).mapped("date") or [fields.Date.context_today(self)]
        return self.env["account.move"].with_company(self.company_id).create({
            "move_type": "out_invoice" if sign > 0 else "out_refund", "partner_id": self.partner_id.id, "currency_id": self.currency_id.id, "travel_booking_id": self.id,
            "invoice_origin": self.name, "ref": self.title or self.name, "fiscal_position_id": position.id if position else False,
            **({"invoice_payment_term_id": False, "invoice_date_due": max(due)} if sign > 0 else {}),
            "invoice_line_ids": [(0, 0, {"name": name, "product_id": service.type_id.product_id.id, "quantity": quantity, "price_unit": sign * unit,
                                         "tax_ids": [(6, 0, service.tax_ids.ids)], "travel_service_id": service.id}) for service, name, quantity, unit in lines]})

    def action_invoice(self):
        self.ensure_one()
        self._check_state("confirmed", "done", "cancelled")
        return self._open_moves(self._make_invoice(), self.env._("Invoice"))

    @api.model
    def _open_moves(self, moves, name):
        return self.env["travel.enquiry"]._open(moves, name)

    def action_open_invoices(self):
        self.ensure_one()
        return self._open_moves(self._invoices(), self.env._("Invoices"))

    def action_bills(self):
        self.ensure_one()
        self._check_state("confirmed", "done", "cancelled")
        return self._open_moves(self.service_ids._make_bills(), self.env._("Supplier Bills"))

    def action_open_bills(self):
        self.ensure_one()
        return self._open_moves(self._bills(), self.env._("Supplier Bills"))

    def action_pay(self):
        """Money from the customer, or back to them."""
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Refund") if self.balance < 0 else self.env._("Record Payment"), "res_model": "travel.payment",
                "view_mode": "form", "views": [(False, "form")], "target": "new", "context": {"default_booking_id": self.id}}

    # ------------------------------------------------------------------ visas and papers
    def action_start_visas(self):
        self.ensure_one()
        self._check_state("draft", "confirmed")
        return {"type": "ir.actions.act_window", "name": self.env._("Start Visas"), "res_model": "travel.visa.start", "view_mode": "form", "views": [(False, "form")],
                "target": "new", "context": {"default_booking_id": self.id}}

    def action_open_visas(self):
        self.ensure_one()
        return self.env["travel.enquiry"]._open(self.visa_ids, self.env._("Visas"))

    def action_send(self):
        self.ensure_one()
        self._check_state("confirmed", "done")
        return self.env["travel.quote"]._compose.__func__(self, "scidecs_travel.mail_template_booking", "travel_booking_sent")

    def _all_services(self):
        """Own services and those of the group, in the order of the trip, for the papers of the customer."""
        services = self.service_ids.filtered(lambda service: not service.is_fare and not service.is_charge) | self.departure_id.service_ids
        return services.filtered(lambda service: service.state != "cancelled").sorted(lambda service: (service.date or fields.Date.today(), service.time_from or 24.0, service.sequence, service.id))

    def _vouchers(self):
        return self._all_services().filtered(lambda service: service.state == "confirmed" and service.kind in ("hotel", "transfer", "activity", "other"))

    # ------------------------------------------------------------------ every night
    @api.model
    def _cron_daily(self):
        """Close trips that are over, and remind the consultants of dates that are near."""
        today = fields.Date.context_today(self)
        self.search([("state", "=", "confirmed"), ("date_to", "<", today)])._set_state("done")
        self.env["travel.departure"].search([("state", "in", ("open", "closed")), ("date_to", "<", today)]).sudo().write({"state": "done"})
        self.env.flush_all()
        near = self.env["travel.deadline"].search([("booking_id", "!=", False), ("date", "<=", fields.Date.add(today, days=2))])
        note = self.env._("Dates to check")
        for booking in near.booking_id:
            if booking.user_id.active and not booking.activity_ids.filtered(lambda activity: activity.summary == note):
                booking.activity_schedule("mail.mail_activity_data_todo", date_deadline=today, summary=note, user_id=booking.user_id.id,
                                          note=", ".join(near.filtered(lambda row: row.booking_id == booking).mapped("name")))

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        use_new_icons(arch)
        return arch, view


class TravelInstalment(models.Model):
    """One date on which the customer pays. Money that came in fills the oldest dates first."""
    _name = "travel.instalment"
    _description = "Payment plan of a booking"
    _order = "date, id"

    booking_id = fields.Many2one("travel.booking", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="booking_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="booking_id.currency_id")
    name = fields.Char(string="Payment", required=True)
    date = fields.Date(string="Due", required=True, default=fields.Date.context_today)
    kind = fields.Selection([("percent", "Percent"), ("fixed", "Amount"), ("rest", "The rest")], default="percent", required=True)
    value = fields.Float(string="Percent or Amount")
    amount = fields.Monetary(compute="_compute_amount", store=True)
    left = fields.Monetary(compute="_compute_amount", store=True, string="Still to Pay")
    late = fields.Boolean(compute="_compute_late")

    @api.depends("kind", "value", "date", "booking_id.amount_total", "booking_id.amount_paid", "booking_id.instalment_ids.kind", "booking_id.instalment_ids.value", "booking_id.instalment_ids.date")
    def _compute_amount(self):
        for booking in self.booking_id:
            total, currency = booking.amount_total, booking.currency_id
            lines, amounts, rest = booking.instalment_ids, {}, False
            for line in lines:
                if line.kind == "rest":
                    rest = rest or line
                else:
                    amounts[line] = currency.round(total * line.value / 100.0 if line.kind == "percent" else line.value)
            if rest:
                amounts[rest] = max(currency.round(total - sum(amounts.values())), 0.0)
            paid = booking.amount_paid
            for line in lines.sorted(lambda line: (line.date or fields.Date.today(), line._origin.id or 0)):
                amount = amounts.get(line, 0.0)
                left = min(max(currency.round(amount - paid), 0.0), amount)
                paid = max(paid - amount, 0.0)
                line.amount, line.left = amount, left
        for line in self.filtered(lambda line: not line.booking_id):
            line.amount = line.left = 0.0

    @api.depends("date", "left")
    def _compute_late(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.late = bool(line.left > 0 and line.date and line.date < today)

    @api.constrains("kind", "value", "booking_id")
    def _check_plan(self):
        for line in self:
            if line.value < 0 or (line.kind == "percent" and line.value > 100):
                raise ValidationError(self.env._("A payment is between 0 and 100 percent, or an amount above zero."))
            if len(line.booking_id.instalment_ids.filtered(lambda other: other.kind == "rest")) > 1:
                raise ValidationError(self.env._("Only one payment can take the rest."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                refuse_values(self, vals)
            self = without_defaults(self, set())
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, {"booking_id"})
        return super().write(vals)
