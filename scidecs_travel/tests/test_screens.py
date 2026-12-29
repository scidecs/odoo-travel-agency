# -*- coding: utf-8 -*-
from odoo.tests import Form, TransactionCase, tagged
from odoo.tools.convert import convert_file

from ..models.compat import ODOO_MAJOR
from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestScreens(TravelCommon):

    def test_every_menu_opens(self):
        root = self.env.ref("scidecs_travel.menu_scidecs_travel_root")
        booking = self.booking(self.service("hotel", 10, 20, balance_by=self.day(5)))
        self.person(booking, self.traveller())
        self.env.flush_all()
        for user, least in ((self.desk, 2), (self.consultant, 7), (self.manager, 14)):
            env, seen = self.env(user=user), 0
            for menu in env["ir.ui.menu"].search([("id", "child_of", root.id), ("id", "in", list(env["ir.ui.menu"]._visible_menu_ids()))]):
                action = menu.sudo().action
                if not action or action._name != "ir.actions.act_window" or not action.res_model.startswith("travel."):
                    continue
                views = [(False, mode) for mode in action.view_mode.split(",")] + [(False, "search")]
                with self.subTest(user=user.login, menu=menu.name):
                    got = env[action.res_model].get_views(views)
                    fields = got["models"][action.res_model]
                    fields = fields["fields"] if ODOO_MAJOR >= 18 else fields  # 17 gives them without a heading
                    names = [name for name in fields if name in env[action.res_model]._fields]
                    self.assertTrue(names)
                    env[action.res_model].search([], limit=5).read(names)
                    seen += 1
            self.assertGreaterEqual(seen, least, user.login)

    def test_enquiry_and_quotation_forms(self):
        env = self.env(user=self.consultant)
        with Form(env["travel.enquiry"]) as form:
            form.contact_name = "Lena Brandt"
            form.destination_id = self.place
            form.date_from = self.day(30)
        quote = env["travel.quote"].browse(form.record.action_quote()["res_id"])
        quote.action_add_option()
        with Form(quote.option_ids) as option:
            with option.service_ids.new() as line:
                line.type_id = self.type["hotel"]
                self.assertEqual((line.name, line.markup), ("Hotel", 15))
                line.cost_unit = 100
                self.assertEqual(line.price_unit, 115)
                line.nights = 3
                self.assertEqual(line.amount_total, 345)
            with option.service_ids.new() as line:
                line.type_id = self.type["flight"]
                line.basis = "person"
                self.assertEqual(line.quantity, 2)
                line.cost_unit = 100
                line.price_unit = 130
        self.assertEqual(quote.option_ids.amount_total, 345 + 260)
        with Form(quote) as form:
            form.adults = 3
        self.assertEqual(quote.option_ids.amount_total, 345 + 390)

    def test_booking_form(self):
        env = self.env(user=self.consultant)
        tour = self.departure()
        with Form(env["travel.booking"].with_context(default_departure_id=tour.id)) as form:
            form.partner_id = self.customer
            self.assertEqual((form.date_from, form.title), (tour.date_from, "Test Tour"))
            form.children = 1
        booking = form.record
        self.assertEqual(booking.amount_total, 1300)
        with Form(booking) as form:
            with form.passenger_ids.new() as line:
                line.traveller_id = self.traveller().with_user(self.consultant)
                self.assertEqual(line.passport_state, "ok")
            with form.service_ids.new() as line:
                line.type_id = self.type["hotel"]
                line.cost_unit = 100
                line.cancel_policy = "until"
                line.free_until = self.day(5)
            with form.instalment_ids.edit(0) as line:
                line.value = 50
        self.assertEqual((booking.amount_total, booking.instalment_ids[0].amount), (1415, 707.5))
        self.assertEqual(booking.service_ids[-1].date, tour.date_from)

    def test_dialogs(self):
        env = self.env(user=self.consultant)
        booking = self.booking(self.service("hotel", 60, 100, nights=2), self.service("flight", 50, 70, basis="person"))
        self.person(booking, self.traveller())
        with Form(env["travel.visa.start"].with_context(default_booking_id=booking.id)) as form:
            form.type_id = self.env.ref("scidecs_travel.visa_type_tourist")
            form.user_id = self.desk
        form.record.action_start()
        self.assertEqual(booking.visa_count, 1)
        with Form(env["travel.payment"].with_context(default_booking_id=booking.id)) as form:
            self.assertAlmostEqual(form.amount, 102)
            form.journal_id = self.bank
        form.record.action_pay()
        self.assertAlmostEqual(booking.amount_paid, 102)
        with Form(env["travel.cancel"].browse(booking.action_cancel()["res_id"])) as form:
            self.assertEqual((len(form.line_ids), form.percent), (2, 10))
            self.assertAlmostEqual(form.charge, 20 + 140)
            with form.line_ids.edit(0) as line:
                line.charge = 50
            self.assertAlmostEqual(form.charge, 190)
            self.assertAlmostEqual(form.settle, 190 - 102)
        form.record.action_cancel()
        self.assertAlmostEqual(booking.amount_total, 190)

    def test_cancel_dialog_for_some(self):
        booking = self.booking(self.service("flight", 50, 70, basis="person"), adults=3)
        person = self.person(booking, self.traveller())
        with Form(self.env["travel.cancel"].with_user(self.consultant).browse(booking.action_cancel()["res_id"])) as form:
            form.who = "some"
            self.assertEqual(len(form.line_ids), 0)
            form.passenger_ids.add(person.with_user(self.consultant))
            self.assertEqual((form.adults, len(form.line_ids)), (1, 1))
        form.record.action_cancel()
        self.assertEqual((booking.adults, booking.amount_total), (2, 210))

    def test_visa_and_traveller_forms(self):
        env = self.env(user=self.desk)
        with Form(env["travel.traveller"]) as form:
            form.name = "Ana Silva"
            with form.passport_ids.new() as line:
                line.number = "Z1"
                line.valid_until = self.day(900)
        booking = self.booking(self.service())
        visa = self.env["travel.visa"].create({"booking_id": booking.id, "traveller_id": form.record.id, "type_id": self.env.ref("scidecs_travel.visa_type_tourist").id})
        with Form(visa.with_user(self.desk)) as form:
            form.reference = "C-1"
            self.assertEqual(form.booking_ref, booking.name)
        with Form(self.env(user=self.consultant)["travel.traveller"]) as form:
            form.name = "Ben"

    def test_departure_form(self):
        package = self.departure().package_id
        with Form(self.env(user=self.manager)["travel.departure"]) as form:
            form.package_id = package
            form.date_from = self.day(10)
            self.assertEqual(form.date_to, self.day(13))
            form.price_adult = 400
        self.assertEqual((form.record.type_id, form.record.seats_left), (self.type["package"], 20))

    def test_open_from_the_list_of_dates(self):
        booking = self.booking(self.service("hotel", 10, 20, balance_by=self.day(5)))
        self.env.flush_all()
        row = self.env["travel.deadline"].with_user(self.consultant).search([("booking_id", "=", booking.id)], limit=1)
        self.assertEqual(row.action_open()["res_id"], booking.id)


@tagged("post_install", "-at_install")
class TestDemo(TransactionCase):

    def test_demo(self):
        if self.env["travel.booking"].search_count([]):
            self.skipTest("Needs an empty agency.")
        convert_file(self.env, "scidecs_travel", "demo/travel_demo.xml", {}, "init", noupdate=True)
        self.env.flush_all()
        self.assertGreaterEqual(self.env["travel.booking"].search_count([]), 7)
        self.assertGreaterEqual(self.env["travel.deadline"].search_count([]), 10)
        self.env["travel.booking"]._cron_daily()

    def test_scheduled_actions_repeat(self):
        for name in ("cron_scidecs_usage", "cron_travel_daily"):
            cron = self.env.ref("scidecs_travel." + name)
            self.assertTrue(cron.active)
            if "numbercall" in cron._fields:
                self.assertEqual(cron.numbercall, -1)
