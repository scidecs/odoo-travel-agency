# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import TravelCommon


@tagged("post_install", "-at_install")
class TestDeparture(TravelCommon):

    def test_fares(self):
        """T7: the price lines follow the number of people."""
        tour = self.departure()
        booking = self.booking(departure_id=tour.id, adults=2, children=1, infants=1, single_rooms=1, confirm=False)
        self.assertEqual(booking.amount_total, 2 * 500 + 300 + 50 + 100)
        self.assertEqual((booking.date_from, booking.date_to, booking.title, booking.day_ids.name), (tour.date_from, tour.date_to, "Test Tour", "Arrival"))
        booking.write({"adults": 3, "children": 0, "infants": 0, "single_rooms": 0})
        self.assertEqual(booking.amount_total, 1500)
        booking.action_confirm()
        self.assertEqual((tour.people, tour.seats_left), (3, 17))
        booking.children = 2
        self.assertEqual((booking.amount_total, tour.seats_left), (2100, 15))
        booking.departure_id = False
        self.assertEqual((booking.amount_total, tour.seats_left), (0, 20))

    def test_infants_take_no_seat(self):
        tour = self.departure(seats=2)
        self.booking(departure_id=tour.id, adults=2, infants=1)
        self.assertEqual(tour.seats_left, 0)

    def test_hold(self):
        """T8: seats on hold come back by themselves."""
        tour = self.departure(seats=3)
        held = self.booking(departure_id=tour.id, adults=2, hold_until=self.day(0), confirm=False)
        self.assertEqual((tour.held, tour.seats_left), (2, 1))
        with self.assertRaises(ValidationError):
            self.booking(departure_id=tour.id, adults=2, hold_until=self.day(2), confirm=False)
        held.hold_until = self.day(-1)
        tour.invalidate_recordset()
        self.assertEqual((tour.held, tour.seats_left), (0, 3))
        self.assertIn("free again", held.warnings)
        self.booking(departure_id=tour.id, adults=3)
        with self.assertRaises(ValidationError):  # too late
            held.action_confirm()

    def test_last_seat(self):
        """T9"""
        tour = self.departure(seats=2)
        first = self.booking(departure_id=tour.id, adults=1)
        with self.assertRaises(ValidationError):
            self.booking(departure_id=tour.id, adults=2)
        with self.assertRaises(ValidationError):
            first.adults = 3
        with self.assertRaises(ValidationError):
            tour.seats = 0
        first.adults = 2
        with self.assertRaises(ValidationError):
            tour.seats = 1

    def test_shared_cost(self):
        """T10: the coach is divided over the travellers."""
        tour = self.departure(services=[self.service("transfer", 900), self.service("activity", 10, basis="person")])
        self.assertEqual(tour.service_ids.mapped("price_unit"), [0, 0])
        one, two = self.booking(departure_id=tour.id, adults=2), self.booking(departure_id=tour.id, adults=4)
        self.assertEqual(tour.cost, 900 + 60)
        self.assertEqual((one.group_cost, two.group_cost), (320, 640))
        self.assertEqual(one.profit, 1000 - 320)
        self.assertEqual(tour.profit, 3000 - 960)
        self.booking(self.service("hotel", 40, 50), departure_id=tour.id, adults=2)  # an extra night
        self.assertEqual(tour.profit, 4000 + 50 - 40 - 900 - 80)

    def test_too_few_people(self):
        """T11"""
        tour = self.departure(min_people=5, services=[self.service("transfer", 900)])
        booking = self.booking(departure_id=tour.id, adults=2)
        self.assertIn("2 of the 5 travellers", booking.warnings)
        for user in (self.consultant, self.outsider):
            with self.assertRaises(AccessError):
                tour.with_user(user).action_cancel()
        tour.with_user(self.manager).action_cancel()
        self.assertEqual((tour.state, booking.state, booking.amount_total), ("cancelled", "cancelled", 0))
        self.assertEqual(tour.cost, 900)  # the coach company gives nothing back
        with self.assertRaises(UserError):
            self.booking(departure_id=tour.id)

    def test_dates_come_from_the_group(self):
        tour = self.departure()
        booking = self.booking(departure_id=tour.id)
        with self.assertRaises(UserError):
            booking.date_from = self.day(10)
        tour.write({"date_from": self.day(61), "date_to": self.day(64)})
        self.assertEqual((booking.date_from, booking.date_to), (self.day(61), self.day(64)))

    def test_closed(self):
        tour = self.departure()
        with self.assertRaises(AccessError):
            tour.with_user(self.consultant).action_close()
        waiting = self.booking(departure_id=tour.id, confirm=False)
        tour.with_user(self.manager).action_close()
        with self.assertRaises(UserError):
            self.booking(departure_id=tour.id)
        with self.assertRaises(UserError):
            waiting.action_confirm()
        with self.assertRaises(UserError):
            tour.unlink()
        with self.assertRaises(UserError):
            tour.package_id = tour.package_id.copy()

    def test_copy_booking_of_a_group(self):
        tour = self.departure()
        booking = self.booking(departure_id=tour.id, adults=2, children=1)
        again = booking.copy()
        self.assertEqual((again.amount_total, len(again.service_ids)), (1300, 2))

    def test_group_bill(self):
        tour = self.departure(services=[self.service("transfer", 900)])
        booking = self.booking(departure_id=tour.id)
        self.post_bills(tour.service_ids, 1.1)
        self.assertEqual((tour.cost, booking.group_cost), (990, 990))
        self.assertEqual(tour.action_open_bills()["res_model"], "account.move")
