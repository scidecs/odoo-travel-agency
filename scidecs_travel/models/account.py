# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.exceptions import UserError

from . import compat

SEES = "scidecs_travel.group_travel_consultant,account.group_account_invoice"


class AccountMove(models.Model):
    _inherit = "account.move"

    # Copied, so that a credit note made in Odoo stays with the booking
    travel_booking_id = fields.Many2one("travel.booking", string="Travel Booking", readonly=True, copy=True, index="btree_not_null", ondelete="restrict", groups=SEES)

    def _travel_paid_part(self):
        """How much of a posted invoice or bill is settled, from 0 to 1. From Odoo 18 a payment may have no journal entry of its own;
        then the invoice shows no smaller residual and the payment itself is counted."""
        self.ensure_one()
        if not self.amount_total:
            return 1.0
        settled = self.amount_total - self.amount_residual
        if "matched_payment_ids" in self._fields:
            for payment in self.matched_payment_ids.filtered(lambda payment: not payment.move_id and payment.state in ("in_process", "paid", "reconciled")):
                settled += payment.currency_id._convert(payment.amount, self.currency_id, self.company_id, payment.date)
        return min(max(settled / self.amount_total, 0.0), 1.0)

    def _post(self, soft=True):
        posted = super()._post(soft)
        posted.sudo().travel_booking_id._travel_settle()
        return posted


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    travel_service_id = fields.Many2one("travel.service", string="Travel Service", readonly=True, copy=True, index="btree_not_null", ondelete="restrict", groups=SEES)


    travel_units = fields.Float(readonly=True, copy=False, groups=SEES)  # how much of the service a supplier bill was made for

    def _travel_covered(self):
        """Units of the service on supplier bills less those given back. A credit note that only lowers the price gives no units back."""
        units = 0.0
        for line in self:
            if line.move_id.move_type == "in_invoice":
                units += max(line.travel_units, line.quantity)
            elif not line.move_id.reversed_entry_id:
                units -= line.travel_units
            else:
                first = line.move_id.reversed_entry_id.invoice_line_ids.filtered(lambda old: old.travel_service_id == line.travel_service_id)[:1]
                if first and first.currency_id.is_zero(first.price_unit - line.price_unit):
                    units -= max(first.travel_units, first.quantity) if first.quantity == line.quantity else line.quantity
        return units

    def _travel_undone(self):
        """Bills that accounting reversed completely."""
        reversals = self.filtered(lambda line: line.move_id.move_type == "in_refund" and line.move_id.reversed_entry_id)
        net = sum(line.price_total if line.move_id.move_type == "in_invoice" else -line.price_total for line in self)
        return bool(reversals) and all(line.currency_id.is_zero(net) for line in reversals) and abs(self._travel_covered()) < 0.00001


class AccountPayment(models.Model):
    _inherit = "account.payment"

    travel_booking_id = fields.Many2one("travel.booking", string="Travel Booking", readonly=True, copy=False, index="btree_not_null", ondelete="restrict", groups=SEES)

    if compat.ODOO_MAJOR < 18:  # called "ref" on the journal entry there
        memo = fields.Char(related="move_id.ref", string="Memo", readonly=False)

    def _travel_open_lines(self):
        """The part of posted payments that no invoice has used yet."""
        return self.move_id.line_ids.filtered(lambda line: line.parent_state == "posted" and line.account_id.account_type == "asset_receivable" and not line.reconciled)


class TravelBooking(models.Model):
    _inherit = "travel.booking"

    def _travel_settle(self):
        """Match invoices, credit notes and payments of the same booking with each other."""
        for booking in self.sudo():
            lines = booking.payment_ids._travel_open_lines() | booking._invoices().filtered(lambda move: move.state == "posted").line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable" and not line.reconciled)
            for account in lines.account_id:
                same = lines.filtered(lambda line: line.account_id == account)
                for partner in same.partner_id:
                    group = same.filtered(lambda line: line.partner_id == partner)
                    if group.filtered(lambda line: line.balance > 0) and group.filtered(lambda line: line.balance < 0):
                        group.reconcile()

    def _pay(self, amount, journal, date, memo, inbound=True):
        """A posted Odoo payment for the booking. It settles the invoice at once, or later when the invoice is made."""
        self.ensure_one()
        company, currency, journal = self.company_id, self.currency_id, journal.sudo()
        if currency.compare_amounts(amount, 0) <= 0:
            raise UserError(self.env._("Enter an amount above zero."))
        if journal.company_id != company or journal.type not in ("cash", "bank", "credit"):
            raise UserError(self.env._("Choose a cash, bank or card journal of %s.", company.name))
        if journal.currency_id and journal.currency_id != currency:
            raise UserError(self.env._("%s uses another currency.", journal.name))
        direction = "inbound" if inbound else "outbound"
        payment = self.env["account.payment"].sudo().with_company(company).create({
            "payment_type": direction, "partner_type": "customer", "partner_id": self.partner_id.commercial_partner_id.id, "amount": amount, "currency_id": currency.id,
            "journal_id": journal.id, "date": date, "memo": memo, "travel_booking_id": self.id})
        if compat.ODOO_MAJOR >= 18 and not payment.outstanding_account_id:
            payment.outstanding_account_id = payment._get_outstanding_account(direction)
        payment.action_post()
        self._travel_settle()
        return payment
