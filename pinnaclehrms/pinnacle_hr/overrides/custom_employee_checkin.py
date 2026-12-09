import frappe


def set_default_approval_status(doc, method=None):
    """
    Employee Checkin:
    - Data Import: Approved
    - Normal creation: Keep existing default (Pending)
    """

    if frappe.flags.in_import:
        doc.approval_status = "Approved"
