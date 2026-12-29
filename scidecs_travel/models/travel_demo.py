# -*- coding: utf-8 -*-
from odoo import api, fields, models


class TravelBooking(models.Model):
    _inherit = "travel.booking"

    @api.model
    def _load_demo(self):
        """An invented agency: every person, hotel and number is made up. Dates follow the day of the installation."""
        env, today = self.env, fields.Date.context_today(self)
        ref = lambda name: env.ref("scidecs_travel." + name)
        day = lambda number: fields.Date.add(today, days=number)
        types = {name: ref("type_" + name).id for name in ("flight", "hotel", "transfer", "activity", "visa", "insurance")}
        team = env.ref("base.user_admin", raise_if_not_found=False) or env.user
        Partner = env["res.partner"]
        country = lambda code: env["res.country"].search([("code", "=", code)], limit=1).id
        bali, istanbul, lisbon, zanzibar = env["travel.destination"].create([
            {"name": "Bali", "country_id": country("ID"), "passport_months": 6}, {"name": "Istanbul", "country_id": country("TR"), "passport_months": 5},
            {"name": "Lisbon", "country_id": country("PT"), "passport_months": 3}, {"name": "Zanzibar", "country_id": country("TZ"), "passport_months": 6}])
        palm, garden, wings, drive, guide, harbour, coach = Partner.create([{"name": name, "is_company": True, "email": "%s@example.com" % name.split()[0].lower()} for name in (
            "Palm Cove Resort (Demo)", "Garden Lane Hotel (Demo)", "Blue Heron Air (Demo)", "Island Drivers (Demo)", "Kite Tours (Demo)", "Harbour House Hotel (Demo)", "Red Fox Coaches (Demo)")])
        carter, okafor, lindqvist, mehta, rossi, haddad, novak = Partner.create([{"name": name, "phone": phone, "email": "%s@example.com" % name.split()[0].lower()} for name, phone in (
            ("Emma Carter", "555 0101"), ("Daniel Okafor", "555 0102"), ("Sara Lindqvist", "555 0103"), ("Anil Mehta", "555 0104"), ("Giulia Rossi", "555 0105"), ("Omar Haddad", "555 0106"),
            ("Petra Novak", "555 0107"))])

        def service(kind, name, supplier, cost, **vals):
            return (0, 0, dict({"type_id": types[kind], "name": name, "supplier_id": supplier.id, "cost_unit": cost}, **vals))

        def days(*rows):
            return [(0, 0, {"number": number, "name": name, "text": text, "overnight": night, "breakfast": number > 1, "dinner": "dinner" in text.lower()})
                    for number, (name, text, night) in enumerate(rows, 1)]

        # Two packages, one of them sold as a group tour
        bali_days = (("Arrival in Bali", "A driver meets you at the airport and takes you to the hotel.", "Sanur"), ("At the Beach", "A free day to rest.", "Sanur"),
                     ("Ubud and the Rice Fields", "Day trip with a guide: the monkey forest, the rice terraces and lunch in Ubud.", "Sanur"),
                     ("Free Day", "Your consultant can add a boat trip or a cooking class.", "Sanur"), ("Temple by the Sea", "Afternoon trip to a temple by the sea, and dinner on the beach.", "Sanur"),
                     ("Free Day", "Time for the beach or the shops.", "Sanur"), ("Flight Home", "A driver takes you to the airport.", False))
        week = env["travel.package"].create({
            "name": "A Week in Bali", "destination_id": bali.id, "days": 7, "terms_id": ref("terms_standard").id, "day_ids": days(*bali_days),
            "includes": "Flights with 23 kg luggage\n6 nights with breakfast\nAirport transfers\nDay trip to Ubud", "excludes": "Travel insurance\nVisa on arrival\nLunch and dinner unless written",
            "service_ids": [service("flight", "Flights to Bali and back", wings, 620, basis="person"), service("hotel", "Garden Lane Hotel", garden, 78, nights=6, quantity=1, details="Double room, breakfast"),
                            service("transfer", "Airport transfers", drive, 40, quantity=1), service("activity", "Day trip to Ubud", guide, 55, basis="person", day=3)]})
        weekend = env["travel.package"].create({
            "name": "Istanbul Long Weekend", "destination_id": istanbul.id, "days": 4, "terms_id": ref("terms_group").id,
            "day_ids": days(("Arrival", "Coach to the hotel and a walk through the old town. Welcome dinner.", "Istanbul"), ("Old Town", "Palaces and mosques with a guide.", "Istanbul"),
                            ("Bosphorus", "Boat trip and a free afternoon at the bazaar.", "Istanbul"), ("Flight Home", "Coach to the airport.", False)),
            "includes": "Flights\n3 nights with breakfast\nCoach and guide\nBoat trip", "excludes": "Museum tickets\nTips",
            "service_ids": [service("flight", "Group flights to Istanbul", wings, 210, basis="person"), service("hotel", "Harbour House Hotel", harbour, 45, nights=3, basis="person", details="Half a double room, breakfast"),
                            service("transfer", "Coach for the group", coach, 900, quantity=1, markup=0), service("activity", "Guide and boat trip", guide, 38, basis="person", day=3)]})

        # The family trip: two versions, the better hotel was chosen
        enquiry = env["travel.enquiry"].create({"partner_id": carter.id, "destination_id": bali.id, "date_from": day(48), "date_to": day(54), "adults": 2, "children": 1, "budget": 6000, "source": "referral",
                                                "request": "Quiet hotel at the beach, one day trip, no very early flights.", "user_id": team.id})
        quote = env["travel.quote"].create(dict(enquiry._trip_values(), title="A Week in Bali", day_ids=week.day_ids._copies(), includes=week.includes, excludes=week.excludes,
                                                note="Thank you for your call. Here are two versions of the same trip, with different hotels."))
        shared = lambda: [
            service("flight", "Flights to Bali and back", wings, 620, basis="person", details="Economy, 23 kg luggage", place_from="Home", place_to="Denpasar", time_from=10.5, time_to=22.25,
                    confirm_by=day(2), balance_by=day(3), sequence=1),
            service("transfer", "Airport transfers", drive, 40, quantity=1, balance_by=day(48), sequence=3, time_from=22.75, place_from="Airport", place_to="Hotel"),
            service("activity", "Day trip to Ubud", guide, 55, basis="person", day=3, balance_by=day(48), sequence=4, time_from=8.5, cancel_policy="until", free_until=day(46), late_percent=50)]
        simple, better = env["travel.option"].create([
            {"quote_id": quote.id, "name": "Garden Hotel", "note": "Small hotel, ten minutes from the beach", "service_ids": shared() + [
                service("hotel", "Garden Lane Hotel", garden, 78, nights=6, quantity=1, details="Family room, breakfast", sequence=2, cancel_policy="until", free_until=day(41), balance_by=day(34))]},
            {"quote_id": quote.id, "name": "Beach Resort", "note": "On the beach, with pool and kids club", "sequence": 20, "service_ids": shared() + [
                service("hotel", "Palm Cove Resort", palm, 165, nights=6, quantity=1, details="Family room, sea view, breakfast", sequence=2, cancel_policy="until", free_until=day(20), deposit=200,
                        deposit_by=day(5), balance_by=day(14))]}])
        better.action_accept()
        booking = quote.booking_ids
        booking.write({"emergency": "Your consultant, 555 0199", "internal_note": "Second trip with us."})
        booking.action_confirm()
        services = {line.kind: line for line in booking.service_ids}
        services["hotel"].write({"supplier_ref": "PC-20418"})
        services["transfer"].write({"supplier_ref": "ID-771"})
        (services["hotel"] | services["transfer"]).action_confirm()
        family = self._demo_people(booking, ("Emma Carter", "adult", "X0000001", 1600), ("James Carter", "adult", "X0000002", 160), ("Lily Carter", "child", "X0000003", 900), room="Family")
        family[2].wishes = "Child meal"
        visas = env["travel.visa"].create([{"booking_id": booking.id, "traveller_id": person.id, "type_id": ref("visa_type_tourist").id, "user_id": team.id} for person in family])
        for visa, number in zip(visas, (5, 3, 1)):
            visa.document_ids[:number].action_received()
        visas[0].write({"passport_place": "agency"})
        visas[0].action_ready()

        # A group with several bookings and seats on hold
        tour = env["travel.departure"].create({"package_id": weekend.id, "date_from": day(35), "seats": 20, "min_people": 12, "price_adult": 590, "price_child": 440, "price_infant": 60, "price_single": 120,
                                               "guide_id": guide.id, "user_id": team.id})
        for line in tour.service_ids:
            line.write({"balance_by": day(15), "cancel_policy": "until", "free_until": day(12), "late_percent": 80})
        env["travel.departure"].create({"package_id": weekend.id, "date_from": day(77), "seats": 24, "min_people": 12, "price_adult": 610, "price_child": 455, "price_single": 120, "user_id": team.id})
        for partner, adults, children, single, state in ((okafor, 2, 0, 0, "confirmed"), (lindqvist, 4, 1, 0, "confirmed"), (rossi, 1, 0, 1, "confirmed"), (haddad, 2, 2, 0, "draft")):
            one = self.create({"departure_id": tour.id, "partner_id": partner.id, "adults": adults, "children": children, "single_rooms": single, "user_id": team.id, "hold_until": day(3)})
            if state == "confirmed":
                one.action_confirm()
            self._demo_people(one, (partner.name, "adult", "X00000%02d" % one.id, 1500), room="Single 1" if single else "Double 1")

        # A trip that is over, a cancelled one, and work of today
        for partner, start, nights, title in ((lindqvist, -40, 5, "Beach Days on Zanzibar"), (novak, -18, 4, "City Break in Lisbon")):
            past = self.create({"partner_id": partner.id, "title": title, "destination_id": (zanzibar if start == -40 else lisbon).id, "date_from": day(start), "date_to": day(start + nights), "adults": 2,
                                "user_id": team.id, "service_ids": [
                                    service("flight", "Flights", wings, 380, basis="person"), service("hotel", "Hotel with breakfast", harbour, 95, nights=nights, quantity=1),
                                    service("transfer", "Airport transfers", drive, 35, quantity=1)]})
            past.action_confirm()
            past.service_ids.action_confirm()
            past.action_done()
        gone = self.create({"partner_id": mehta.id, "title": "Lisbon with Friends", "destination_id": lisbon.id, "date_from": day(25), "date_to": day(29), "adults": 2, "user_id": team.id, "service_ids": [
            service("flight", "Flights to Lisbon", wings, 190, basis="person"), service("hotel", "Harbour House Hotel", harbour, 88, nights=4, quantity=1, cancel_policy="until", free_until=day(10))]})
        gone.action_confirm()
        env["travel.cancel"].create({"booking_id": gone.id, "reason": "Illness in the family"}).action_cancel()
        for name, place, when, people, step, wait, source, state in (
                ("Omar Haddad", zanzibar, 90, 2, "Call about the hotels", 0, "phone", "new"), ("Nadia Rahman", lisbon, 60, 4, "Send dates of the flights", 1, "web", "new"),
                ("Lucas Weber", bali, 120, 2, "Ask for the passport copies", 3, "social", "new"), ("Anna Kowalska", istanbul, 35, 2, "Offer the group tour", -1, "message", "new"),
                ("Petra Novak", zanzibar, 100, 3, False, 0, "repeat", "quoted")):
            lead = env["travel.enquiry"].create({"contact_name": name, "destination_id": place.id, "date_from": day(when), "date_to": day(when + 6), "adults": people, "next_step": step,
                                                 "next_step_on": day(wait), "source": source, "user_id": team.id, "partner_id": novak.id if state == "quoted" else False})
            if state == "quoted":
                other = env["travel.quote"].create(dict(lead._trip_values(), title="Beach Days on Zanzibar", valid_until=day(4), option_ids=[
                    (0, 0, {"name": name, "service_ids": [service("flight", "Flights to Zanzibar", wings, 410, basis="person"), service("hotel", name, harbour, cost, nights=6, quantity=2)]})
                    for name, cost in (("Harbour House Hotel", 70), ("Beach Villas", 125))]))
                lead._set_state("quoted")
                other.action_mark_sent()

        journal = env["account.journal"].search([("type", "=", "bank"), ("company_id", "=", env.company.id)], limit=1)
        if journal and carter.property_account_receivable_id:
            for paid, amount in ((booking, booking.instalment_ids[:1].amount), *((one, one.balance) for one in self.search([("state", "=", "done")])), *((one, one.instalment_ids[:1].amount) for one in tour.booking_ids if one.state == "confirmed")):
                paid._pay(amount, journal, today, paid.name)

    def _demo_people(self, booking, *people, room):
        """Travellers with invented passports."""
        result = self.env["travel.traveller"]
        for name, kind, number, days in people:
            person = self.env["travel.traveller"].create({
                "name": name, "partner_id": booking.partner_id.id, "passport_ids": [(0, 0, {"number": number, "valid_until": fields.Date.add(fields.Date.context_today(self), days=days)})]})
            self.env["travel.passenger"].create({"booking_id": booking.id, "traveller_id": person.id, "kind": kind, "room": room})
            result |= person
        return result
