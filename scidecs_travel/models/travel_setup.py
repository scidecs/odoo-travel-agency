# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import sql_constraints

KINDS = [("flight", "Flight"), ("hotel", "Hotel"), ("transfer", "Transfer"), ("activity", "Activity"), ("visa", "Visa"),
         ("insurance", "Insurance"), ("package", "Tour Price"), ("other", "Other")]


class TravelServiceType(models.Model):
    _name = "travel.service.type"
    _description = "Kind of travel service"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    kind = fields.Selection(KINDS, required=True, default="other", help="Decides which papers print it: vouchers are made for hotels, transfers, activities and others.")
    markup = fields.Float(string="Markup %", help="Added to the cost to suggest the selling price. Can be changed on every service.")
    nonrefundable = fields.Boolean(string="Never Refunded", help="The customer pays the full price of this service when cancelling, whatever the booking conditions say.")
    product_id = fields.Many2one("product.product", string="Product", domain=[("type", "=", "service")],
                                 help="Optional. Only its income and expense accounts are used on invoices and bills.")
    sale_tax_ids = fields.Many2many("account.tax", "travel_type_sale_tax_rel", "type_id", "tax_id", string="Taxes on Sales",
                                    domain=[("type_tax_use", "=", "sale")])
    purchase_tax_ids = fields.Many2many("account.tax", "travel_type_purchase_tax_rel", "type_id", "tax_id", string="Taxes on Supplier Bills",
                                        domain=[("type_tax_use", "=", "purchase")])
    company_id = fields.Many2one("res.company", help="Empty: used by all companies.")

    def _taxes(self, name, company, partner):
        """The taxes chosen here that belong to the company, after the fiscal position of the partner."""
        own = company.sudo().parent_ids  # a branch uses the taxes of its parent; the company itself is included
        taxes = self.sudo()[name].filtered(lambda tax: tax.company_id in own)
        position = self.env["account.fiscal.position"].sudo().with_company(company)._get_fiscal_position(partner) if partner else False
        return position.map_tax(taxes) if position else taxes


class TravelDestination(models.Model):
    _name = "travel.destination"
    _description = "Destination"
    _order = "name"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    country_id = fields.Many2one("res.country")
    passport_needed = fields.Boolean(string="Passport Needed", default=True)
    passport_months = fields.Integer(string="Months after the Return", default=6,
                                     help="How long a passport must still be valid after the trip. Check the rule of the country and of the airline.")
    note = fields.Text(string="Entry Rules and Tips", help="For your own team.")

    @api.constrains("passport_months")
    def _check_months(self):
        if any(not 0 <= place.passport_months <= 60 for place in self):
            raise ValidationError(self.env._("The months after the return are between 0 and 60."))


class TravelTerms(models.Model):
    _name = "travel.terms"
    _description = "Booking conditions"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    deposit_percent = fields.Float(string="Deposit %", default=30, help="Due when the trip is booked.")
    balance_days = fields.Integer(string="Rest Due", default=30, help="Days before departure. A later booking is paid at once.")
    rule_ids = fields.One2many("travel.terms.rule", "terms_id", string="Cancellation Charges", copy=True)
    text = fields.Text(string="Text on Papers", translate=True, help="Printed on quotations and confirmations.")
    company_id = fields.Many2one("res.company", help="Empty: used by all companies.")

    @api.constrains("deposit_percent", "balance_days")
    def _check_deposit(self):
        for terms in self:
            if not 0 <= terms.deposit_percent <= 100 or terms.balance_days < 0:
                raise ValidationError(self.env._("The deposit is between 0 and 100 percent, and the days can't be negative."))

    def _percent(self, days):
        """What a customer pays when cancelling this many days before departure."""
        rules = self.rule_ids.sorted("days", reverse=True)
        for rule in rules:
            if days >= rule.days:
                return rule.percent
        return 100.0 if rules else 0.0

    def _rule_text(self):
        """The rules as sentences, for the papers of the customer."""
        lines, before = [], None
        for rule in self.rule_ids.sorted("days", reverse=True):
            if before is None:
                lines.append(self.env._("%(days)s days or more before departure: %(percent)g%%", days=rule.days, percent=rule.percent))
            else:
                lines.append(self.env._("%(last)s to %(first)s days before departure: %(percent)g%%", first=rule.days, last=before - 1, percent=rule.percent))
            before = rule.days
        if before:
            lines.append(self.env._("Later: 100%"))
        return lines


class TravelTermsRule(models.Model):
    _name = "travel.terms.rule"
    _description = "Cancellation charge"
    _order = "days desc"

    terms_id = fields.Many2one("travel.terms", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="terms_id.company_id", store=True)
    days = fields.Integer(string="Days before Departure, or More", required=True)
    percent = fields.Float(string="Charge %", required=True)
    sql_constraints(locals(), ("days_unique", "unique(terms_id, days)", "There is already a charge for this number of days."),
                    ("values_ok", "CHECK(days >= 0 AND percent >= 0 AND percent <= 100)", "The charge is between 0 and 100 percent, and the days can't be negative."))


class TravelVisaType(models.Model):
    _name = "travel.visa.type"
    _description = "Kind of visa"
    _order = "country_id, name"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    country_id = fields.Many2one("res.country")
    process_days = fields.Integer(string="Days Needed", default=15, help="From handing in to the answer. The app works out the last day to hand in from it.")
    document_ids = fields.One2many("travel.visa.type.document", "type_id", string="Documents", copy=True)
    note = fields.Text()
    company_id = fields.Many2one("res.company", help="Empty: used by all companies.")


class TravelVisaTypeDocument(models.Model):
    _name = "travel.visa.type.document"
    _description = "Document for a kind of visa"
    _order = "sequence, id"

    type_id = fields.Many2one("travel.visa.type", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="type_id.company_id", store=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, translate=True)
    needed = fields.Boolean(default=True)
