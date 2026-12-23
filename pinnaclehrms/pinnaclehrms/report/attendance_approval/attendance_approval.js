frappe.query_reports["Attendance Approval"] = {
  filters: [
    {
      fieldname: "year",
      label: "Year",
      fieldtype: "Int",
      default: new Date().getFullYear(),
    },
    {
      fieldname: "month",
      label: "Month",
      fieldtype: "Select",
      options:
        "\nJanuary\nFebruary\nMarch\nApril\nMay\nJune\nJuly\nAugust\nSeptember\nOctober\nNovember\nDecember",
      default: new Intl.DateTimeFormat("en", { month: "long" }).format(
        new Date(),
      ),
    },
    {
      fieldname: "shift",
      label: "Shift",
      fieldtype: "Link",
      options: "Shift Type",
    },
    {
      fieldname: "employee",
      label: "Employee",
      fieldtype: "Link",
      options: "Employee",
    },
    {
      fieldname: "date",
      label: "Date",
      fieldtype: "Date",
    },
  ],

  onload: function (report) {
    if (report.page._attendance_approval_initialized) return;

    report.page._attendance_approval_initialized = true;

    frappe.breadcrumbs.clear();

    frappe.breadcrumbs.set_custom_breadcrumbs({
      label: "PinnacleHRMS",
      route: "/app/pinnaclehrms",
    });

    // ---------------------------------------------------------
    // SELECTION MANAGEMENT
    // ---------------------------------------------------------

    const selectedAttendance = new Map();

    const getKey = (record) =>
      `${record.employee}::${record.date}::${record.shift || ""}`;

    let activeJobId = null;
    let approvalRunning = false;

    // Buffer realtime events received before the API response
    // provides the corresponding job ID.
    const pendingEvents = new Map();

    // ---------------------------------------------------------
    // DOWNLOAD EXCEL
    // ---------------------------------------------------------

    report.page.add_menu_item(__("Download Excel"), function () {
      const filters = report.get_values();

      if (!filters) return;

      open_url_post(
        "/api/method/pinnaclehrms.pinnaclehrms.report.attendance_approval.attendance_approval.download_final_attendance_excel",
        {
          filters: JSON.stringify(filters),
        },
      );
    });

    // ---------------------------------------------------------
    // APPROVE BUTTON
    // ---------------------------------------------------------

    const approveBtn = report.page
      .add_inner_button("Approve Selected", function () {
        if (approvalRunning) {
          frappe.msgprint("An attendance approval process is already running.");
          return;
        }

        const records = Array.from(selectedAttendance.values());

        if (!records.length) {
          frappe.msgprint("Please select at least one row to approve.");
          return;
        }

        frappe.confirm(
          `Are you sure you want to approve ${records.length} attendance groups?`,
          function () {
            approvalRunning = true;

            approveBtn.prop("disabled", true);

            frappe.show_progress(
              __("Attendance Approval"),
              0,
              records.length,
              __("Submitting approval request..."),
            );

            frappe.call({
              method:
                "pinnaclehrms.pinnaclehrms.report.attendance_approval.attendance_approval.bulk_approve_attendance",

              args: {
                records: records,
              },

              callback: function (r) {
                if (r.exc || !r.message) {
                  approvalRunning = false;

                  approveBtn.prop("disabled", false);

                  frappe.hide_progress();

                  frappe.msgprint({
                    title: __("Approval Request Failed"),
                    indicator: "red",
                    message: __(
                      "Unable to start attendance approval. Please try again.",
                    ),
                  });

                  return;
                }

                if (r.message.status !== "queued") {
                  approvalRunning = false;

                  approveBtn.prop("disabled", false);

                  frappe.hide_progress();

                  frappe.msgprint(
                    r.message.message || __("Unable to queue approval."),
                  );

                  return;
                }

                activeJobId = r.message.job_id;

                frappe.show_progress(
                  __("Attendance Approval"),
                  0,
                  r.message.total_groups,
                  __("Waiting for background worker..."),
                );

                // Process realtime events that may have arrived
                // before the API returned the job ID.
                const bufferedEvents = pendingEvents.get(activeJobId) || [];

                pendingEvents.delete(activeJobId);

                bufferedEvents.forEach(handleAttendanceProgress);
              },

              error: function () {
                approvalRunning = false;

                approveBtn.prop("disabled", false);

                frappe.hide_progress();

                frappe.msgprint({
                  title: __("Approval Request Failed"),
                  indicator: "red",
                  message: __("Unable to submit attendance approval."),
                });
              },
            });
          },
        );
      })
      .addClass("btn-primary");

    approveBtn.hide();

    // ---------------------------------------------------------
    // BUTTON VISIBILITY
    // ---------------------------------------------------------

    const updateApproveButton = () => {
      approveBtn.toggle(selectedAttendance.size > 0);

      approveBtn.prop("disabled", approvalRunning);
    };

    // ---------------------------------------------------------
    // RESTORE CHECKBOX STATES
    // ---------------------------------------------------------

    const restoreSelections = () => {
      report.page.wrapper.find(".approve-checkbox").each(function () {
        const record = {
          employee: $(this).attr("data-employee"),
          date: $(this).attr("data-date"),
          shift: $(this).attr("data-shift") || "",
        };

        const key = getKey(record);

        $(this).prop("checked", selectedAttendance.has(key));
      });

      updateApproveButton();
    };

    // ---------------------------------------------------------
    // INDIVIDUAL CHECKBOX SELECTION
    // ---------------------------------------------------------

    $(document)
      .off("change.attendance_approval", ".approve-checkbox")
      .on("change.attendance_approval", ".approve-checkbox", function () {
        if (approvalRunning) {
          $(this).prop("checked", !this.checked);
          return;
        }

        const record = {
          employee: $(this).attr("data-employee"),
          date: $(this).attr("data-date"),
          shift: $(this).attr("data-shift") || "",
        };

        const key = getKey(record);

        if (this.checked) {
          selectedAttendance.set(key, record);
        } else {
          selectedAttendance.delete(key);
        }

        updateApproveButton();
      });

    // ---------------------------------------------------------
    // SELECT ALL
    // ---------------------------------------------------------

    $(document)
      .off("change.attendance_approval", "#select-all-checkbox")
      .on("change.attendance_approval", "#select-all-checkbox", function () {
        if (approvalRunning) return;

        const checked = this.checked;

        // Use complete report data instead of rendered DOM rows.
        const allRows = report.data || frappe.query_report.data || [];

        if (checked) {
          allRows.forEach((row) => {
            if (row.raw_status !== "Pending") return;

            const record = {
              employee: row.employee,
              date: row.date,
              shift: row.shift || "",
            };

            const key = getKey(record);

            selectedAttendance.set(key, record);
          });
        } else {
          selectedAttendance.clear();
        }

        restoreSelections();
      });

    // ---------------------------------------------------------
    // REALTIME PROGRESS HANDLER
    // ---------------------------------------------------------

    function handleAttendanceProgress(data) {
      if (!data || !data.job_id) return;

      // Wait until the API response identifies our job.
      if (!activeJobId) {
        if (!pendingEvents.has(data.job_id)) {
          pendingEvents.set(data.job_id, []);
        }

        pendingEvents.get(data.job_id).push(data);

        return;
      }

      // Ignore events belonging to other jobs.
      if (data.job_id !== activeJobId) return;

      if (data.status === "processing") {
        frappe.show_progress(
          __("Attendance Approval"),
          data.processed_groups || 0,
          data.total_groups || 0,
          `
            ${data.message || "Processing attendance..."}
            | Approved: ${data.approved_count || 0}
            | Skipped: ${data.skipped_count || 0}
            | Failed: ${data.failed_count || 0}
        `,
        );

        return;
      }

      if (data.status === "completed") {
        frappe.hide_progress();

        activeJobId = null;
        approvalRunning = false;

        selectedAttendance.clear();

        approveBtn.prop("disabled", false);

        frappe.msgprint({
          title: __("Attendance Approval Completed"),
          indicator: data.failed_count > 0 ? "orange" : "green",

          message: `
            <div>
              <p><b>${__("Total Attendance Groups")}:</b>
                ${data.total_groups || 0}
              </p>

              <p><b>${__("Approved Check-ins")}:</b>
                ${data.approved_count || 0}
              </p>

              <p><b>${__("Skipped")}:</b>
                ${data.skipped_count || 0}
              </p>

              <p><b>${__("Failed")}:</b>
                ${data.failed_count || 0}
              </p>
            </div>
          `,
        });

        // Refresh report after completion.
        report.refresh();

        return;
      }

      if (data.status === "failed") {
        frappe.hide_progress();

        activeJobId = null;
        approvalRunning = false;

        approveBtn.prop("disabled", false);

        frappe.msgprint({
          title: __("Attendance Approval Failed"),
          indicator: "red",
          message: __(data.message || "Attendance approval process failed."),
        });
      }
    }

    // ---------------------------------------------------------
    // REALTIME SUBSCRIPTION
    // ---------------------------------------------------------

    frappe.realtime.on("attendance_approval_update", handleAttendanceProgress);

    // ---------------------------------------------------------
    // OBSERVE DATATABLE DOM CHANGES
    // ---------------------------------------------------------

    const observer = new MutationObserver(() => {
      requestAnimationFrame(restoreSelections);
    });

    observer.observe(report.page.wrapper[0], {
      childList: true,
      subtree: true,
    });

    report.page._attendance_selection_observer = observer;

    // Initial checkbox restoration.
    restoreSelections();
  },
};
