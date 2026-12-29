# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.compat import check_access


class TravelPayment(models.TransientModel):
    _name = "travel.payment"
    _description = "Payment for a booking"

    booking_id = fields.Many2one("travel.booking", required=True, readonly=True)
    company_id = fields.Many2one(related="booking_id.company_id", related_sudo=False)
    currency_id = fields.Many2one(related="booking_id.currency_id", related_sudo=False)
    partner_id = fields.Many2one(related="booking_id.partner_id", related_sudo=False)
    amount_total = fields.Monetary(related="booking_id.amount_total", related_sudo=False)
    amount_paid = fields.Monetary(related="booking_id.amount_paid", related_sudo=False, string="Paid so far")
    balance = fields.Monetary(related="booking_id.balance", related_sudo=False, string="Still to pay")
    refund = fields.Boolean(compute="_compute_refund")
    amount = fields.Monetary(compute="_compute_amount", store=True, readonly=False, required=True, precompute=True, compute_sudo=False)
    journal_id = fields.Many2one("account.journal", string="Paid by", required=True, compute="_compute_journal_id", store=True, readonly=False, precompute=True, compute_sudo=False,
                                 domain="[('type', 'in', ('cash', 'bank', 'credit')), ('company_id', '=', company_id)]")
    date = fields.Date(required=True, default=fields.Date.context_today)
    memo = fields.Char(string="Note", help="For example the card slip or transfer number.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:  # related fields would show the numbers of a booking the user can't open
            check_access(self.env["travel.booking"].browse(vals.get("booking_id") or self.env.context.get("default_booking_id") or []), "read")
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("booking_id"):
            check_access(self.env["travel.booking"].browse(vals["booking_id"]), "read")
        return super().write(vals)

    @api.depends("booking_id")
    def _compute_refund(self):
        for wizard in self:
            wizard.refund = wizard.booking_id.balance < 0

    @api.depends("booking_id")
    def _compute_amount(self):
        """What is due next, or what goes back."""
        today = fields.Date.context_today(self)
        for wizard in self:
            open_lines = wizard.booking_id.instalment_ids.filtered(lambda line: line.left > 0).sorted("date")
            due = open_lines.filtered(lambda line: line.date <= today) or open_lines[:1]
            wizard.amount = -wizard.booking_id.balance if wizard.refund else sum(due.mapped("left"))

    @api.depends("booking_id")
    def _compute_journal_id(self):
        for wizard in self:
            wizard.journal_id = self.env["account.journal"].search([("type", "in", ("bank", "cash")), ("company_id", "=", wizard.booking_id.company_id.id)], limit=1)

    def action_pay(self):
        self.ensure_one()
        booking = self.booking_id
        check_access(booking, "write")
        if self.refund and booking.currency_id.compare_amounts(self.amount, -booking.balance) > 0:
            raise UserError(self.env._("The customer gets back %s at most.", booking._money(-booking.balance)))
        payment = booking._pay(self.amount, self.journal_id, self.date, " ".join(part for part in (booking.name, self.memo) if part), inbound=not self.refund)
        text = self.env._("%s paid back to the customer.") if self.refund else self.env._("%s received from the customer.")
        booking.message_post(body=text % booking._money(payment.amount), subtype_xmlid="mail.mt_note")
        return {"type": "ir.actions.act_window_close"}
