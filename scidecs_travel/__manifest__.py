# -*- coding: utf-8 -*-
{
    "name": "Travel Agency",
    "summary": "Quotations, group tours, visas, and the money dates of both sides",
    "description": """
Travel Agency
=============
Enquiries, quotations with several options, packages, group departures with seats, bookings, visas, supplier dates and bills,
customer payment plans, cancellations and profit per booking for travel agencies and tour operators. Free, for Odoo 17, 18, 19
and 20, Community and Enterprise.
""",
    "version": "18.0.1.0.0",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-travel-agency",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "product", "account"],
    "data": [
        "security/groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/travel_data.xml",
        "report/travel_reports.xml",
        "data/travel_mail.xml",
        "views/travel_wizard_views.xml",
        "views/travel_service_views.xml",
        "views/travel_traveller_views.xml",
        "views/travel_enquiry_views.xml",
        "views/travel_quote_views.xml",
        "views/travel_booking_views.xml",
        "views/travel_package_views.xml",
        "views/travel_deadline_views.xml",
        "views/travel_setup_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "demo": ["demo/travel_demo.xml"],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
