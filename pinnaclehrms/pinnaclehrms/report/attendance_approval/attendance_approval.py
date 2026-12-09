import frappe
import json

from frappe.utils.xlsxutils import make_xlsx
from frappe.utils import format_datetime, getdate, add_days


MONTH_MAP = {
    "January": 1,
    "February": 2,
    "March": 3,
    "April": 4,
    "May": 5,
    "June": 6,
    "July": 7,
    "August": 8,
    "September": 9,
    "October": 10,
    "November": 11,
    "December": 12,
}


def get_attendance_conditions(filters):
    """Build common filters for Employee Checkin queries."""

    conditions = []
    values = []

    if filters.get("shift"):
        conditions.append("shift = %s")
        values.append(filters.get("shift"))

    if filters.get("employee"):
        conditions.append("employee = %s")
        values.append(filters.get("employee"))

    if filters.get("date"):
        conditions.append("DATE(`time`) = %s")
        values.append(filters.get("date"))

    else:
        if filters.get("year"):
            conditions.append("YEAR(`time`) = %s")
            values.append(filters.get("year"))

        if filters.get("month"):
            month_num = MONTH_MAP.get(filters.get("month"))

            if month_num:
                conditions.append("MONTH(`time`) = %s")
                values.append(month_num)

    condition_str = " AND ".join(conditions)

    if condition_str:
        condition_str = "WHERE " + condition_str

    return condition_str, values


def get_attendance_query(condition_str):
    """
    Fetch attendance grouped by employee, date and shift.

    Status priority:
    Pending > Rejected > Approved
    """

    return f"""
        SELECT
            employee,
            employee_name,
            shift,
            DATE(`time`) AS date,

            MIN(
                CASE
                    WHEN log_type = 'IN' THEN `time`
                END
            ) AS in_time,

            MAX(
                CASE
                    WHEN log_type = 'OUT' THEN `time`
                END
            ) AS out_time,

            CASE
                WHEN SUM(
                    CASE
                        WHEN COALESCE(
                            NULLIF(approval_status, ''),
                            'Pending'
                        ) = 'Pending'
                        THEN 1 ELSE 0
                    END
                ) > 0
                THEN 'Pending'

                WHEN SUM(
                    CASE
                        WHEN approval_status = 'Rejected'
                        THEN 1 ELSE 0
                    END
                ) > 0
                THEN 'Rejected'

                ELSE 'Approved'
            END AS raw_status

        FROM `tabEmployee Checkin`

        {condition_str}

        GROUP BY
            employee,
            employee_name,
            shift,
            DATE(`time`)

        ORDER BY
            employee,
            date
    """


def execute(filters=None):

    filters = filters or {}

    columns = [
        {
            "label": "<input type='checkbox' id='select-all-checkbox'>",
            "fieldname": "select",
            "fieldtype": "HTML",
            "width": 40,
        },
        {
            "label": "Employee",
            "fieldname": "employee",
            "fieldtype": "Link",
            "options": "Employee",
            "width": 300,
        },
        {
            "label": "Shift",
            "fieldname": "shift",
            "fieldtype": "Data",
            "width": 120,
        },
        {
            "label": "Date",
            "fieldname": "date",
            "fieldtype": "Date",
            "width": 120,
        },
        {
            "label": "IN Time",
            "fieldname": "in_time",
            "fieldtype": "Datetime",
            "width": 300,
        },
        {
            "label": "OUT Time",
            "fieldname": "out_time",
            "fieldtype": "Datetime",
            "width": 300,
        },
        {
            "label": "Status",
            "fieldname": "status",
            "fieldtype": "HTML",
            "width": 120,
        },
    ]

    condition_str, values = get_attendance_conditions(filters)

    query = get_attendance_query(condition_str)

    data = frappe.db.sql(
        query,
        values,
        as_dict=True
    )

    for row in data:

        status = row["raw_status"]

        # Only Pending records can be selected.
        disabled_attr = "" if status == "Pending" else "disabled"

        row["select"] = f"""
            <input
                type="checkbox"
                class="approve-checkbox"
                data-employee="{frappe.utils.escape_html(row['employee'])}"
                data-date="{row['date']}"
                {disabled_attr}
            >
        """

        if status == "Pending":
            row["status"] = (
                "<span style='color:red;font-weight:bold;'>Pending</span>"
            )

        elif status == "Rejected":
            row["status"] = (
                "<span style='color:red;font-weight:bold;'>Rejected</span>"
            )

        else:
            row["status"] = (
                "<span style='color:green;font-weight:bold;'>Approved</span>"
            )

    return columns, data


@frappe.whitelist()
def bulk_approve_attendance(records):

    if isinstance(records, str):
        records = json.loads(records)

    if not isinstance(records, list):
        frappe.throw("Invalid attendance records.")

    approved_count = 0

    for rec in records:

        employee = rec.get("employee")
        date = rec.get("date")

        if not employee or not date:
            continue

        date = getdate(date)

        # Fetch only Pending Employee Checkins.
        logs = frappe.db.sql(
            """
            SELECT name
            FROM `tabEmployee Checkin`
            WHERE
                employee = %s
                AND `time` >= %s
                AND `time` < %s
                AND COALESCE(
                    NULLIF(approval_status, ''),
                    'Pending'
                ) = 'Pending'
            """,
            (
                employee,
                date,
                add_days(date, 1),
            ),
            as_dict=True,
        )

        for log in logs:

            doc = frappe.get_doc(
                "Employee Checkin",
                log["name"]
            )

            # Check write permission.
            doc.check_permission("write")

            # Update approval status.
            doc.approval_status = "Approved"
            doc.save()

            # Send notification.
            attendance_notification(doc.name)

            approved_count += 1

    return {
        "status": "success",
        "approved_count": approved_count,
        "message": f"{approved_count} Employee Checkins approved."
    }


@frappe.whitelist()
def download_final_attendance_excel(filters):

    if isinstance(filters, str):
        filters = json.loads(filters)

    filters = filters or {}

    condition_str, values = get_attendance_conditions(filters)

    # Export only Approved Employee Checkins.
    if condition_str:
        condition_str += " AND approval_status = 'Approved'"
    else:
        condition_str = "WHERE approval_status = 'Approved'"

    query = get_attendance_query(condition_str)

    data = frappe.db.sql(
        query,
        values,
        as_dict=True
    )

    rows = [
        [
            "Employee",
            "Employee Name",
            "Shift",
            "Date",
            "In Time",
            "Out Time",
            "Status",
        ]
    ]

    for row in data:

        rows.append(
            [
                row.get("employee"),
                row.get("employee_name"),
                row.get("shift"),
                str(row.get("date") or ""),
                str(row.get("in_time") or ""),
                str(row.get("out_time") or ""),
                row.get("raw_status"),
            ]
        )

    xlsx_file = make_xlsx(
        rows,
        "Attendance Approval"
    )

    filename = (
        f"Attendance_Approval_"
        f"{filters.get('month') or ''}_"
        f"{filters.get('year') or ''}.xlsx"
    )

    frappe.response.filename = filename
    frappe.response.filecontent = xlsx_file.getvalue()
    frappe.response.type = "binary"


@frappe.whitelist()
def attendance_notification(log):

    try:

        doc = frappe.get_doc(
            "Employee Checkin",
            log
        )

        hr_email = "hr@mygstcafe.in"

        subject = (
            f"Attendance Approval – {doc.employee}: "
            f"{doc.employee_name} - "
            f"{format_datetime(doc.time)}"
        )

        status = "In" if doc.log_type == "IN" else "Out"

        message = f"""
            Dear HR Team,<br><br>

            This is to notify that the following employee's
            attendance has been approved:<br><br>

            <b>Employee ID:</b> {doc.employee}<br>
            <b>Name:</b> {doc.employee_name}<br>
            <b>Status:</b> Checked {status}<br>
            <b>Time:</b> {format_datetime(doc.time)}<br>
            <b>Approval Status:</b> {doc.approval_status}<br><br>

            Regards,<br>
            PinnacleHRMS
        """

        frappe.sendmail(
            recipients=[hr_email],
            subject=subject,
            message=message
        )

    except Exception:

        frappe.log_error(
            frappe.get_traceback(),
            "Attendance Notification Error"
        )