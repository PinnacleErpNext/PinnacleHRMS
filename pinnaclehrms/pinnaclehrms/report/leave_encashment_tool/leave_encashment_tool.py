# Copyright (c) 2025, OTPL and contributors
# For license information, please see license.txt

import frappe, json, calendar
from frappe import _
from datetime import datetime, timedelta, date
from dateutil.relativedelta import relativedelta


def execute(filters=None):
    if not filters:
        filters = {}

    year = int(filters.get("year", datetime.today().year))
    month = filters.get("month")
    month_code = _get_month_code(month)
    company = filters.get("company")
    data = eligible_employee_for_leave_encashment(
        json.dumps({"year": year, "month": month_code, "company": company})
    )

    columns = get_columns()

    return columns, data


def get_columns():
    return [
        {
            "label": "Employee",
            "fieldname": "employee",
            "fieldtype": "Link",
            "options": "Employee",
            "width": 300,
        },
        {
            "label": "Date Of Joining",
            "fieldname": "date_of_joining",
            "fieldtype": "Date",
            "width": 150,
        },
        {
            "label": "Last Encashment Date",
            "fieldname": "last_encashment_date",
            "fieldtype": "Date",
            "width": 150,
        },
        {
            "label": "Next Encashment Date",
            "fieldname": "next_encashment_date",
            "fieldtype": "Date",
            "width": 150,
        },
        {
            "label": "Eligible",
            "fieldname": "eligible",
            "fieldtype": "Data",
            "width": 100,
        },
        {
            "label": "Encashment",
            "fieldname": "encashment",
            "fieldtype": "HTML",
            "width": 200,
        },
    ]


def _get_month_code(month_name):
    """
    Returns the numerical code for a given month name.
    Args:
        month_name (str): The full name of the month (e.g., "January", "February").
    Returns:
        int: The corresponding month number (1 for January, 2 for February, ..., 12 for December).
             Returns 0 if the month name is not recognized.
    """

    month_map = {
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
    return month_map.get(month_name, 0)


def eligible_employee_for_leave_encashment(data):
    """
    Determines the list of employees eligible for leave encashment
    based on the provided year, month, and optional company.

    Active employees and employees whose relieving date falls within
    the selected month are considered.
    """
    data = json.loads(data)

    year = int(data.get("year"))
    month = int(data.get("month"))

    if not year or not month:
        frappe.throw("Year and Month are required!")

    reference_date = datetime(
        year,
        month,
        calendar.monthrange(year, month)[1],
    )

    period_start = date(year, month, 1)
    period_end = date(
        year,
        month,
        calendar.monthrange(year, month)[1],
    )

    eligible_employee_list = []

    # Query Builder DocTypes
    Employee = frappe.qb.DocType("Employee")
    LeaveEncashment = frappe.qb.DocType("Pinnacle Leave Encashment")

    # Fetch Active employees OR employees relieved during selected month
    employee_query = (
        frappe.qb.from_(Employee)
        .select(
            Employee.name,
            Employee.employee_name,
            Employee.date_of_joining,
            Employee.relieving_date,
        )
        .where(
            (Employee.status == "Active")
            | (
                (Employee.relieving_date >= period_start)
                & (Employee.relieving_date <= period_end)
            )
        )
    )

    if data.get("company"):
        employee_query = employee_query.where(Employee.company == data.get("company"))

    emp_list = employee_query.run(as_dict=True)

    for emp in emp_list:
        date_of_joining = emp.get("date_of_joining")

        if date_of_joining:

            # Calculate difference in years
            years_difference = relativedelta(
                reference_date,
                date_of_joining,
            ).years

            # Fetch latest leave encashment using Query Builder
            last_encashment = (
                frappe.qb.from_(LeaveEncashment)
                .select(
                    LeaveEncashment.encashment_date,
                    LeaveEncashment.next_encashment_date,
                )
                .where(LeaveEncashment.employee == emp.get("name"))
                .orderby(
                    LeaveEncashment.encashment_date,
                    order=frappe.qb.desc,
                )
                .limit(1)
                .run(as_dict=True)
            )

            last_encashment_date = (
                last_encashment[0]["encashment_date"] if last_encashment else None
            )

            next_encashment_date = (
                last_encashment[0]["next_encashment_date"] if last_encashment else None
            )

            eligibility = "Yes" if years_difference >= 1 else "No"

            if years_difference >= 1:
                if next_encashment_date:
                    if (
                        next_encashment_date.month == month
                        and next_encashment_date.year == year
                    ):
                        eligibility = "Yes"
                    else:
                        eligibility = "No"
                else:
                    eligibility = "Yes"
            else:
                eligibility = "No"

            # Check existing encashment for selected period
            encashment_data = (
                frappe.qb.from_(LeaveEncashment)
                .select(LeaveEncashment.name)
                .where(
                    (LeaveEncashment.employee == emp.get("name"))
                    & (LeaveEncashment.from_date <= period_end)
                    & (LeaveEncashment.to_date >= period_start)
                    & (LeaveEncashment.docstatus != 2)
                )
                .run(as_dict=True)
            )

            if encashment_data:
                docname = encashment_data[0]["name"]

                encashment = (
                    f'<a href="/app/pinnacle-leave-encashment/'
                    f'{docname}" target="_blank">{docname}</a>'
                )
            else:
                encashment = (
                    f"<button class='btn btn-sm btn-primary "
                    f"generate-encashment' "
                    f"data-emp='{emp.get('name')}' "
                    f"data-empname='{emp.get('employee_name')}' "
                    f"data-doj='{emp.get('date_of_joining')}' "
                    f"data-last='{last_encashment_date}' "
                    f"data-next='{next_encashment_date}'>"
                    f"Generate</button>"
                )

            eligible_employee_list.append(
                {
                    "employee": emp.get("name"),
                    "employee_name": emp.get("employee_name"),
                    "date_of_joining": date_of_joining,
                    "last_encashment_date": last_encashment_date,
                    "next_encashment_date": next_encashment_date,
                    "eligible": eligibility,
                    "encashment": encashment,
                }
            )

    return eligible_employee_list
