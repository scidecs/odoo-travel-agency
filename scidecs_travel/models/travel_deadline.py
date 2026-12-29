# -*- coding: utf-8 -*-
from odoo import api, fields, models, tools

KINDS = [("next", "Next step"), ("quote", "Quotation ends"), ("hold", "Seats held until"), ("customer", "Customer pays"),
         ("confirm", "Confirm with supplier"), ("deposit", "Supplier deposit"), ("balance", "Pay supplier"), ("free", "Last free cancellation"),
         ("visa", "Hand in visa"), ("passport", "Passport to check")]


class TravelDeadline(models.Model):
    """Every date that can cost money, from enquiries, quotations, bookings, departures, suppliers and visas. Read straight from those records."""
    _name = "travel.deadline"
    _description = "Date to watch"
    _auto = False
    _order = "date, id"

    date = fields.Date(readonly=True)
    kind = fields.Selection(KINDS, string="What", readonly=True)
    side = fields.Selection([("customer", "Customer"), ("supplier", "Supplier"), ("papers", "Papers")], readonly=True)
    name = fields.Char(string="For", readonly=True)
    booking_id = fields.Many2one("travel.booking", readonly=True)
    departure_id = fields.Many2one("travel.departure", readonly=True)
    quote_id = fields.Many2one("travel.quote", readonly=True)
    enquiry_id = fields.Many2one("travel.enquiry", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Customer or Supplier", readonly=True)
    amount = fields.Monetary(readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    user_id = fields.Many2one("res.users", string="Responsible", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    late = fields.Boolean(compute="_compute_late")

    @api.depends("date")
    def _compute_late(self):
        today = fields.Date.context_today(self)
        for row in self:
            row.late = bool(row.date and row.date < today)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        service = """
            SELECT s.id * 16 + %(number)s, s.%(date)s, '%(kind)s', 'supplier', s.name, s.booking_id, s.departure_id, NULL::int, NULL::int, s.supplier_id, %(amount)s,
                   s.cost_currency_id, COALESCE(b.user_id, d.user_id), s.company_id
              FROM travel_service s LEFT JOIN travel_booking b ON b.id = s.booking_id LEFT JOIN travel_departure d ON d.id = s.departure_id
             WHERE s.%(date)s IS NOT NULL AND s.state != 'cancelled' AND (b.state IN (%(states)s) OR d.state IN ('open', 'closed'%(done)s)) AND %(where)s"""
        parts = [service % dict(dict(done="", states="'draft', 'confirmed'"), **values) for values in (
            dict(number=1, date="confirm_by", kind="confirm", amount="s.supplier_total", where="s.state = 'planned'"),
            dict(number=2, date="deposit_by", kind="deposit", amount="s.deposit_left", where="s.deposit_left > 0", states="'confirmed', 'done'", done=", 'done'"),
            dict(number=3, date="balance_by", kind="balance", amount="s.balance_left", where="s.balance_left > 0", states="'confirmed', 'done'", done=", 'done'"),
            dict(number=4, date="free_until", kind="free", amount="s.supplier_total", where="s.cancel_policy = 'until' AND s.free_until >= CURRENT_DATE"),
        )]
        parts += ["""
            SELECT i.id * 16 + 5, i.date, 'customer', 'customer', i.name, b.id, NULL::int, NULL::int, NULL::int, b.partner_id, i."left", b.currency_id, b.user_id, b.company_id
              FROM travel_instalment i JOIN travel_booking b ON b.id = i.booking_id
             WHERE i."left" > 0 AND b.state != 'draft'""", """
            SELECT b.id * 16 + 6, b.hold_until, 'hold', 'customer', COALESCE(b.title, b.name), b.id, b.departure_id, NULL::int, NULL::int, b.partner_id, b.amount_total, b.currency_id,
                   b.user_id, b.company_id
              FROM travel_booking b WHERE b.state = 'draft' AND b.hold_until IS NOT NULL""", """
            SELECT q.id * 16 + 7, q.valid_until, 'quote', 'customer', COALESCE(q.title, q.name), NULL::int, NULL::int, q.id, NULL::int, q.partner_id, NULL::numeric, q.currency_id,
                   q.user_id, q.company_id
              FROM travel_quote q WHERE q.state = 'sent' AND q.valid_until IS NOT NULL""", """
            SELECT e.id * 16 + 8, e.next_step_on, 'next', 'customer', COALESCE(NULLIF(e.next_step, ''), e.contact_name), NULL::int, NULL::int, NULL::int, e.id, e.partner_id,
                   NULL::numeric, e.currency_id, e.user_id, e.company_id
              FROM travel_enquiry e WHERE e.state IN ('new', 'quoted') AND e.next_step_on IS NOT NULL""", """
            SELECT v.id * 16 + 9, v.submit_by, 'visa', 'papers', t.name, v.booking_id, NULL::int, NULL::int, NULL::int, b.partner_id, NULL::numeric, b.currency_id,
                   COALESCE(v.user_id, b.user_id), v.company_id
              FROM travel_visa v JOIN travel_traveller t ON t.id = v.traveller_id JOIN travel_booking b ON b.id = v.booking_id
             WHERE v.state IN ('papers', 'ready') AND v.submit_by IS NOT NULL AND b.state IN ('draft', 'confirmed')""", """
            SELECT p.id * 16 + 10, b.date_from - 60, 'passport', 'papers', t.name, b.id, NULL::int, NULL::int, NULL::int, b.partner_id, NULL::numeric, b.currency_id, b.user_id, b.company_id
              FROM travel_passenger p JOIN travel_traveller t ON t.id = p.traveller_id JOIN travel_booking b ON b.id = p.booking_id
              JOIN travel_destination d ON d.id = b.destination_id
             WHERE p.state = 'active' AND d.passport_needed AND b.state = 'confirmed' AND b.date_from IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM travel_passport x WHERE x.traveller_id = t.id
                               AND x.valid_until >= b.date_to + make_interval(months => COALESCE(d.passport_months, 0)))"""]
        self.env.cr.execute("CREATE VIEW %s (id, date, kind, side, name, booking_id, departure_id, quote_id, enquiry_id, partner_id, amount, currency_id, user_id, company_id) AS (%s)"
                            % (self._table, " UNION ALL ".join(parts)))

    def action_open(self):
        self.ensure_one()
        record = self.booking_id or self.departure_id or self.quote_id or self.enquiry_id
        return self.env["travel.enquiry"]._open(record, record.display_name)
