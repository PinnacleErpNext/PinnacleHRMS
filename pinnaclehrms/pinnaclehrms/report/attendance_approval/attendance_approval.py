import calendar
import json

import frappe

from frappe.utils import (
    add_days,
    escape_html,
    format_datetime,
    getdate,
)
from frappe.utils.xlsxutils import make_xlsx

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


# Configuration
ALLOWED_ROLES = ["HR User", "HR Manager", "System Manager"]

HR_EMAIL = frappe.conf.get(
    "attendance_approval_hr_email",
    "hr@mygstcafe.in",
)

BATCH_SIZE = 100
MAX_APPROVAL_GROUPS = 2000


# ---------------------------------------------------------------------
# COMMON HELPERS
# ---------------------------------------------------------------------


def validate_user_access(permission="read"):
    """Validate access to Attendance Approval operations."""

    user = frappe.session.user

    # Administrator has unrestricted access.
    if user == "Administrator":
        return

    # Fetch current user's roles.
    user_roles = set(frappe.get_roles(user))

    # Check whether the user has an allowed role.
    if not user_roles.intersection(ALLOWED_ROLES):
        frappe.throw(
            "You are not authorized to access Attendance Approval.",
            frappe.PermissionError,
        )

    # Validate Employee Checkin DocType permissions.
    if not frappe.has_permission(
        "Employee Checkin",
        ptype=permission,
        user=user,
    ):
        frappe.throw(
            f"You do not have {permission} permission for Employee Checkin.",
            frappe.PermissionError,
        )


def parse_filters(filters):
    """Normalize and validate report filters."""

    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except (ValueError, TypeError):
            frappe.throw("Invalid report filters.")

    if filters is None:
        filters = {}

    if not isinstance(filters, dict):
        frappe.throw("Invalid report filters.")

    return filters


def get_attendance_conditions(filters):
    """
    Build parameterized attendance conditions.

    Uses date ranges instead of applying DATE(), YEAR()
    and MONTH() functions to the time column wherever possible.
    """

    conditions = []
    values = []

    if filters.get("shift"):
        conditions.append("shift = %s")
        values.append(filters["shift"])

    if filters.get("employee"):
        conditions.append("employee = %s")
        values.append(filters["employee"])

    # Specific date takes priority over year/month.
    if filters.get("date"):

        try:
            selected_date = getdate(filters["date"])
        except (ValueError, TypeError):
            frappe.throw("Invalid attendance date.")

        conditions.append("""
            `time` >= %s
            AND `time` < %s
        """)

        values.extend(
            [
                selected_date,
                add_days(selected_date, 1),
            ]
        )

    else:

        year = filters.get("year")
        month = filters.get("month")

        if year:

            try:
                year = int(year)
            except (ValueError, TypeError):
                frappe.throw("Invalid year.")

            if not 1900 <= year <= 2100:
                frappe.throw("Please enter a valid year.")

        month_num = None

        if month:

            month_num = MONTH_MAP.get(month)

            if not month_num:
                frappe.throw("Invalid attendance month.")

        if year and month_num:

            last_day = calendar.monthrange(year, month_num)[1]

            start_date = getdate(f"{year}-{month_num:02d}-01")

            end_date = add_days(start_date, last_day)

            conditions.append("""
                `time` >= %s
                AND `time` < %s
            """)

            values.extend([start_date, end_date])

        elif year:

            start_date = getdate(f"{year}-01-01")
            end_date = getdate(f"{year + 1}-01-01")

            conditions.append("""
                `time` >= %s
                AND `time` < %s
            """)

            values.extend([start_date, end_date])

        elif month_num:

            # Month-only fallback when year is not provided.
            conditions.append("MONTH(`time`) = %s")
            values.append(month_num)

    condition_str = " AND ".join(conditions)

    if condition_str:
        condition_str = f"WHERE {condition_str}"

    return condition_str, values


# ---------------------------------------------------------------------
# ATTENDANCE QUERY
# ---------------------------------------------------------------------


def get_attendance_query(condition_str="", approved_only=False):
    """
    Fetch attendance grouped by employee, date and shift.

    Status priority:

    Pending > Rejected > Invalid > Approved

    Empty approval_status is treated as Pending.
    """

    pending_condition = """
        COALESCE(
            NULLIF(approval_status, ''),
            'Pending'
        ) = 'Pending'
    """

    rejected_condition = """
        approval_status = 'Rejected'
    """

    invalid_condition = """
        approval_status IS NOT NULL
        AND approval_status != ''
        AND approval_status NOT IN (
            'Pending',
            'Approved',
            'Rejected'
        )
    """

    query = f"""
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
                        WHEN {pending_condition}
                        THEN 1 ELSE 0
                    END
                ) > 0
                THEN 'Pending'

                WHEN SUM(
                    CASE
                        WHEN {rejected_condition}
                        THEN 1 ELSE 0
                    END
                ) > 0
                THEN 'Rejected'

                WHEN SUM(
                    CASE
                        WHEN {invalid_condition}
                        THEN 1 ELSE 0
                    END
                ) > 0
                THEN 'Invalid'

                ELSE 'Approved'

            END AS raw_status

        FROM `tabEmployee Checkin`

        {condition_str}

        GROUP BY
            employee,
            employee_name,
            shift,
            DATE(`time`)
    """

    if approved_only:

        query += f"""
            HAVING
                SUM(
                    CASE
                        WHEN {pending_condition}
                        THEN 1 ELSE 0
                    END
                ) = 0

                AND

                SUM(
                    CASE
                        WHEN {rejected_condition}
                        THEN 1 ELSE 0
                    END
                ) = 0

                AND

                SUM(
                    CASE
                        WHEN {invalid_condition}
                        THEN 1 ELSE 0
                    END
                ) = 0
        """

    query += """
        ORDER BY
            employee,
            date,
            shift
    """

    return query


def get_attendance_data(filters, approved_only=False):
    """Fetch attendance using the common query."""

    condition_str, values = get_attendance_conditions(filters)

    query = get_attendance_query(
        condition_str,
        approved_only=approved_only,
    )

    return frappe.db.sql(
        query,
        values,
        as_dict=True,
    )


# ---------------------------------------------------------------------
# SCRIPT REPORT
# ---------------------------------------------------------------------


def execute(filters=None):

    filters = parse_filters(filters)

    validate_user_access("read")

    columns = [
        {
            "label": "<input type='checkbox' id='select-all-checkbox'>",
            "fieldname": "select",
            "fieldtype": "HTML",
            "width": 100,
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

    data = get_attendance_data(filters)

    for row in data:

        status = row["raw_status"]

        disabled_attr = "" if status == "Pending" else "disabled"

        employee = escape_html(row["employee"] or "")
        shift = escape_html(row["shift"] or "")
        attendance_date = escape_html(str(row["date"]))

        row["select"] = f"""
            <input
                type="checkbox"
                class="approve-checkbox"
                data-employee="{employee}"
                data-date="{attendance_date}"
                data-shift="{shift}"
                {disabled_attr}
            >
        """

        status_styles = {
            "Pending": "color:red;",
            "Rejected": "color:red;",
            "Invalid": "color:orange;",
            "Approved": "color:green;",
        }

        style = status_styles.get(
            status,
            "color:orange;",
        )

        row["status"] = (
            f"<span style='{style}font-weight:bold;'>"
            f"{escape_html(status)}"
            "</span>"
        )

    return columns, data


# ---------------------------------------------------------------------
# BULK ATTENDANCE APPROVAL
# ---------------------------------------------------------------------


def normalize_approval_records(records):
    """Validate and deduplicate selected attendance groups."""

    if isinstance(records, str):
        try:
            records = json.loads(records)
        except (ValueError, TypeError):
            frappe.throw("Invalid attendance records.")

    if not isinstance(records, list) or not records:
        frappe.throw("Please select attendance records to approve.")

    if len(records) > MAX_APPROVAL_GROUPS:
        frappe.throw(
            f"You can select a maximum of "
            f"{MAX_APPROVAL_GROUPS} attendance groups per request."
        )

    selected = {}

    for rec in records:

        if not isinstance(rec, dict):
            frappe.throw("Invalid attendance selection.")

        employee = rec.get("employee")
        date = rec.get("date")
        shift = rec.get("shift") or ""

        if not employee or not date:
            frappe.throw("Employee and Date are required for approval.")

        if not frappe.db.exists("Employee", employee):
            frappe.throw(f"Employee {escape_html(employee)} does not exist.")

        try:
            date = getdate(date)
        except (ValueError, TypeError):
            frappe.throw("Invalid attendance date.")

        key = (employee, date, shift)

        selected[key] = {
            "employee": employee,
            "date": date,
            "shift": shift,
        }

    return list(selected.values())


def get_pending_checkins(batch):
    """
    Fetch pending Employee Checkins for multiple
    employee/date/shift combinations in one query.
    """

    conditions = []
    values = []

    for rec in batch:

        conditions.append("""
            (
                employee = %s
                AND `time` >= %s
                AND `time` < %s
                AND COALESCE(shift, '') = %s
            )
        """)

        values.extend(
            [
                rec["employee"],
                rec["date"],
                add_days(rec["date"], 1),
                rec["shift"],
            ]
        )

    if not conditions:
        return []

    query = f"""
        SELECT name

        FROM `tabEmployee Checkin`

        WHERE
            (
                {" OR ".join(conditions)}
            )

            AND COALESCE(
                NULLIF(approval_status, ''),
                'Pending'
            ) = 'Pending'

        FOR UPDATE
    """

    return frappe.db.sql(
        query,
        values,
        as_dict=True,
    )


@frappe.whitelist()
def bulk_approve_attendance(records):

    validate_user_access("write")

    selected_records = normalize_approval_records(records)

    job_id = frappe.generate_hash(length=20)

    requested_by = frappe.session.user

    frappe.enqueue(
        "pinnaclehrms.pinnaclehrms.report.attendance_approval.attendance_approval.process_bulk_approval",
        queue="long",
        timeout=3600,
        enqueue_after_commit=True,
        # RQ job identifier.
        job_id=job_id,
        # Explicit application-level job identifier.
        approval_job_id=job_id,
        records=selected_records,
        requested_by=requested_by,
    )

    return {
        "status": "queued",
        "job_id": job_id,
        "total_groups": len(selected_records),
        "message": "Attendance approval process has started.",
    }


def process_bulk_approval(records, requested_by, approval_job_id):

    frappe.set_user(requested_by)

    job_id = approval_job_id

    total_groups = len(records)

    approved_count = 0
    skipped_count = 0
    failed_count = 0

    approved_employees = set()

    processed_groups = 0

    def publish_progress(status, message):

        percent = int((processed_groups / total_groups) * 100) if total_groups else 100

        frappe.publish_realtime(
            "attendance_approval_update",
            {
                "job_id": job_id,
                "status": status,
                "percent": percent,
                "processed_groups": processed_groups,
                "total_groups": total_groups,
                "approved_count": approved_count,
                "skipped_count": skipped_count,
                "failed_count": failed_count,
                "message": message,
            },
            user=requested_by,
        )

    try:

        validate_user_access("write")

        publish_progress(
            "processing",
            "Starting attendance approval...",
        )

        for start in range(0, total_groups, BATCH_SIZE):

            batch = records[start : start + BATCH_SIZE]

            logs = get_pending_checkins(batch)

            for log in logs:

                savepoint = f"attendance_approval_{approved_count}_{skipped_count}_{failed_count}"

                frappe.db.savepoint(savepoint)

                try:

                    doc = frappe.get_doc(
                        "Employee Checkin",
                        log.name,
                    )

                    doc.check_permission("write")

                    # Revalidate approval status.
                    if (doc.approval_status or "Pending") != "Pending":

                        skipped_count += 1
                        continue

                    doc.approval_status = "Approved"

                    # Preserve Frappe document lifecycle.
                    doc.save()

                    approved_count += 1

                    approved_employees.add(doc.employee)

                except Exception:

                    # Roll back only the failed document operation.
                    frappe.db.rollback(save_point=savepoint)

                    failed_count += 1

                    frappe.log_error(
                        frappe.get_traceback(),
                        f"Attendance Approval Failed: {log.name}",
                    )

            processed_groups += len(batch)

            # Commit successfully processed records in this batch.
            frappe.db.commit()

            publish_progress(
                "processing",
                (
                    f"Processed {processed_groups} "
                    f"of {total_groups} attendance groups."
                ),
            )

        # Send one consolidated notification.
        if approved_count:

            attendance_notification(
                approved_count=approved_count,
                employee_count=len(approved_employees),
                skipped_count=skipped_count,
            )

        frappe.db.commit()

        publish_progress(
            "completed",
            "Attendance approval completed successfully.",
        )

    except Exception:

        frappe.db.rollback()

        frappe.log_error(
            frappe.get_traceback(),
            "Bulk Attendance Approval Job Failed",
        )

        frappe.publish_realtime(
            "attendance_approval_update",
            {
                "job_id": job_id,
                "status": "failed",
                "message": (
                    "Attendance approval process failed. " "Please check the Error Log."
                ),
                "processed_groups": processed_groups,
                "total_groups": total_groups,
                "approved_count": approved_count,
                "skipped_count": skipped_count,
                "failed_count": failed_count,
            },
            user=requested_by,
        )


# ---------------------------------------------------------------------
# EXCEL EXPORT
# ---------------------------------------------------------------------


@frappe.whitelist()
def download_final_attendance_excel(filters):

    validate_user_access("read")

    filters = parse_filters(filters)

    # Only completely approved attendance groups.
    data = get_attendance_data(
        filters,
        approved_only=True,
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
        "Attendance Approval",
    )

    # Build a meaningful filename.
    date_filter = filters.get("date")

    if date_filter:

        filename = f"Attendance_Approval_" f"{getdate(date_filter)}.xlsx"

    else:

        filename = (
            f"Attendance_Approval_"
            f"{filters.get('month') or 'All'}_"
            f"{filters.get('year') or 'All'}.xlsx"
        )

    frappe.response.filename = filename
    frappe.response.filecontent = xlsx_file.getvalue()
    frappe.response.type = "binary"


# ---------------------------------------------------------------------
# CONSOLIDATED NOTIFICATION
# ---------------------------------------------------------------------


def attendance_notification(
    approved_count,
    employee_count,
    skipped_count=0,
):

    try:

        message = f"""
            Dear HR Team,<br><br>

            Bulk attendance approval has been completed.<br><br>

            <b>Total Check-ins Approved:</b>
            {approved_count}<br>

            <b>Total Employees:</b>
            {employee_count}<br>

            <b>Skipped Records:</b>
            {skipped_count}<br><br>

            Regards,<br>
            PinnacleHRMS
        """

        frappe.sendmail(
            recipients=[HR_EMAIL],
            subject="Bulk Attendance Approval Completed",
            message=message,
        )

    except Exception:

        frappe.log_error(
            frappe.get_traceback(),
            "Bulk Attendance Notification Error",
        )
