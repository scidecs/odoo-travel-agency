# -*- coding: utf-8 -*-
from odoo import api, models

from .compat import OWN_GROUPS_FIELD


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _travel_group_headings(self):
        """Two headings on the user form: the job, and apart from it who may see passports.
        A heading is a category up to Odoo 18 and a privilege from 19."""
        ref = lambda name: self.browse(self.env.ref("scidecs_travel.group_travel_" + name).id)
        jobs, papers = ref("consultant") | ref("manager"), ref("documents")
        field, model = (("privilege_id", "res.groups.privilege") if "privilege_id" in self._fields
                        else ("category_id", "ir.module.category"))
        if jobs[0][field]:
            return
        # First install: the administrator runs the agency until roles are given out.
        self.env.ref("base.user_admin").write({OWN_GROUPS_FIELD: [(4, ref("manager").id)]})
        for name, key, groups in (("Travel Agency", "travel_role_heading", jobs), ("Passports and Visas", "travel_papers_heading", papers)):
            heading = self.env[model].create({"name": name})
            self.env["ir.model.data"].create({"module": "scidecs_travel", "name": key, "model": model, "res_id": heading.id, "noupdate": True})
            groups.write({field: heading.id})
