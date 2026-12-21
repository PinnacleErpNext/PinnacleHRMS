import frappe


def get_employee(from_date, to_date, company=None):
    """
    Fetch employees who were employed during the given payroll period.

    An employee is considered eligible if:
    1. Date of Joining is on or before the payroll end date.
    2. Relieving Date is empty OR on/after the payroll start date.
    3. If company is provided, only employees belonging to that
       company are returned.

    Returns:
        {
            "HR-EMP-00001": "Employee One",
            "HR-EMP-00002": "Employee Two"
        }
    """

    filters = {
        "date_of_joining": ["<=", to_date],
    }

    if company:
        filters["company"] = company

    employees = frappe.get_all(
        "Employee",
        filters=filters,
        or_filters=[
            ["relieving_date", "is", "not set"],
            ["relieving_date", ">=", from_date],
        ],
        fields=[
            "name",
            "employee_name",
        ],
    )

    return {employee.name: employee.employee_name for employee in employees}


def get_employee_name(employee):
    """
    Fetch employee name.
    """
    if not employee:
        return None

    return frappe.db.get_value(
        "Employee",
        employee,
        "employee_name",
    )


def get_employee_shift_map(employees):
    """
    Fetch default_shift for all employees in one query.

    Returns:

        {
            "HR-EMP-00001": "Manager",
            "HR-EMP-00002": "Developer"
        }
    """

    if not employees:
        return {}

    employees = list(set(employees))

    rows = frappe.get_all(
        "Employee",
        filters={"name": ["in", employees]},
        fields=[
            "name",
            "default_shift",
        ],
    )

    return {row.name: row.default_shift for row in rows}


def get_employee_id_from_device(device, device_id):
    """
    Resolve Employee from biometric device + device ID.
    """

    if not device or not device_id:
        return None

    return frappe.db.get_value(
        "Attendance Device ID Allotment",
        {
            "device": device,
            "device_id": device_id,
        },
        "parent",
    )
