# Travel Agency

Enquiries, quotations with several options, packages, group departures with seats, bookings, visas, supplier dates and bills,
customer payment plans, cancellations and profit per booking for travel agencies and tour operators, inside Odoo.
Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise. Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_travel` into your addons folder, restart Odoo, update the apps list and install **Travel Agency**.
Invoicing is installed with it. Set up a chart of accounts before you take money.
The user *Administrator* gets the role *Travel: Manager*; give roles to others in their user form.

## Set up

1. **Configuration > Booking Conditions.** Deposit, when the rest is due, cancellation charges and your terms. The percentages that come with the app are examples.
2. **Configuration > Kinds of Service.** Markup and the Odoo taxes for flights, hotels, transfers and so on. No tax is set by the app.
3. **Configuration > Destinations.** How many months a passport must be valid after the return.
4. **Configuration > Kinds of Visa.** The papers you need and the days it takes.
5. **Configuration > Packages.** Trips you sell often, with days and services.

## How it works

- **Enquiry.** Who called, where to, when, the budget and the next step.
- **Quotation.** One itinerary and one or more options, each with its services, cost, markup and price.
- **Booking.** Made from the option the customer chose, or directly. It holds services, travellers, itinerary and payment plan.
- **Departure.** A package on a date, with seats, prices and shared costs. Draft bookings can hold seats until a day.
- **Supplier dates.** Confirm by, deposit, rest and last free cancellation for every service.
- **Dates to Watch.** All dates of customers, suppliers, seats, visas and passports in one list.
- **Visas.** One application for each traveller, with a list of papers and the place where the passport is.
- **Money.** Payments, invoices and supplier bills are Odoo's own. A change after the invoice is invoiced as a difference.
- **Cancelling.** The window shows what the customer pays by your conditions and what each supplier keeps, before you press the button.

## Rules worth knowing

| Subject | Rule |
|---|---|
| Seats | Confirmed bookings and holds that have not passed take seats. Infants take none |
| Hold | The seats are free again on the day after the hold date |
| Payment plan | One payment at once when the date for the rest has already passed |
| Payments | Fill the oldest date of the plan first |
| Cost | The planned cost, until a supplier bill is posted. Then the bill counts, plus travellers added after it |
| Price | On a confirmed booking a new cost changes your profit, not the price. Type a new price if the customer agrees |
| Exchange rate | Today's Odoo rate when the service is entered. Type your own if you like |
| Shared cost | Costs of a departure are divided by adults and children on confirmed bookings |
| Cancellation | Charge by days before departure. Services marked *Never Refunded* are charged in full |
| Not confirmed | Cancelling a booking that was never confirmed costs the customer nothing |
| Waiving | Only a manager can charge less than the conditions, change a cancellation charge or cancel for an earlier day |
| Fewer travellers | On a confirmed booking consultants use *Cancel, Some travellers*, so that the charges are worked out |
| One traveller cancels | Prices per person go down and the charge is added as a line. Rooms are not changed |
| Passports | Consultants see *OK*, *Expires too soon* or *No passport*, not the passport |

## Who can do what

| | Passports and Visas | Consultant | Manager |
|---|---|---|---|
| Passports, birth dates, scans, visas | yes | no | yes |
| Enquiries, quotations, bookings | no | yes | yes |
| Invoices, supplier bills, payments | no | yes | yes |
| Start visas for a booking | no | yes | yes |
| Packages, departures, conditions | no | read | yes |
| Charge less than the conditions | no | no | yes |
| Profit report | no | no | yes |

The Consultant role includes Odoo's Invoicing rights. Give one person both roles if they sell and also handle passports.

## Limits to know about

- No connection to airlines, hotels, booking systems or visa portals. Your team types in what it booked.
- No online booking or online payment by customers.
- No commission statements for sales agents.
- Passport rules are the months you type for a destination. The app doesn't know the rules of any country.
- Shared rooms are a text for each traveller, not a room plan.
- No tax rate is built in, and no special margin scheme for tour operators. Ask your accountant.
- Odoo keeps scans as attachments in your database. Decide how long you keep them.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests need no demo data.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Travel Agency > Updates & Alerts*. The daily
report contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts
for this app and an alert contact if you entered one. Never customers, travellers, passports, visas, trips, suppliers, prices or amounts.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
