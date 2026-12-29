# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.compat import check_access
from ..models.travel_visa import HANDLER


class TravelVisaStart(models.TransientModel):
    """Consultants start visas for a booking without a right to see the applications."""
    _name = "travel.visa.start"
    _description = "Start visa applications"

    booking_id = fields.Many2one("travel.booking", required=True, readonly=True)
    company_id = fields.Many2one(related="booking_id.company_id")
    type_id = fields.Many2one("travel.visa.type", string="Kind of Visa", required=True, domain="[('company_id', 'in', (False, company_id))]")
    user_id = fields.Many2one("res.users", string="Handled by", required=True, default=lambda self: self._default_handler(),
                              domain=lambda self: self.env["travel.visa"]._handler_domain())
    passenger_ids = fields.Many2many("travel.passenger", string="For", compute="_compute_passenger_ids", store=True, readonly=False, compute_sudo=False,
                                     domain="[('booking_id', '=', booking_id), ('state', '=', 'active')]")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:  # related fields would show the numbers of a booking the user can't open
            check_access(self.env["travel.booking"].browse(vals.get("booking_id") or self.env.context.get("default_booking_id") or []), "read")
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("booking_id"):
            check_access(self.env["travel.booking"].browse(vals["booking_id"]), "read")
        return super().write(vals)

    def _default_handler(self):
        """Somebody who may open the application: the user, or the only colleague with the role."""
        Visa = self.env["travel.visa"]
        if self.env.user.has_group(HANDLER):
            return self.env.user
        colleagues = self.env["res.users"].search(Visa._handler_domain() + [("company_ids", "in", self.env.company.id)], limit=2)
        return colleagues if len(colleagues) == 1 else False

    @api.depends("booking_id")
    def _compute_passenger_ids(self):
        for wizard in self:
            wizard.passenger_ids = wizard.booking_id.passenger_ids.filtered(lambda person: person.state == "active")

    def action_start(self):
        self.ensure_one()
        booking = self.booking_id
        check_access(booking, "write")
        booking._check_state("draft", "confirmed")
        if not self.user_id.has_group(HANDLER):
            raise UserError(self.env._("%s can't open visa applications. Choose somebody with the role Passports and Visas.", self.user_id.name))
        people = self.passenger_ids.filtered(lambda person: person.booking_id == booking and person.state == "active")
        if not people:
            raise UserError(self.env._("Enter the travellers on the booking first."))
        running = booking.sudo().visa_ids.filtered(lambda visa: visa.type_id == self.type_id and visa.state not in ("cancelled", "refused")).traveller_id
        todo = people.traveller_id - running
        if not todo:
            raise UserError(self.env._("Every traveller already has an application of this kind."))
        # The person who starts it must not follow it: messages about the application are for those who may see passports.
        self.env["travel.visa"].sudo().with_context(mail_create_nosubscribe=True, mail_auto_subscribe_no_notify=True).create([
            {"booking_id": booking.id, "traveller_id": person.id, "type_id": self.type_id.id, "user_id": self.user_id.id} for person in todo])
        return {"type": "ir.actions.act_window_close"}
