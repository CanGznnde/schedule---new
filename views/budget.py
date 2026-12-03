from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QSpinBox,
    QVBoxLayout,
)

import database as db

HIGHLIGHT_DAILY = "background: #2ecc71; color: #10301c; font-weight: bold; padding: 2px 6px; border-radius: 4px;"
HIGHLIGHT_LEFTOVER = "background: #f1c40f; color: #3a2f00; font-weight: bold; padding: 2px 6px; border-radius: 4px;"


def _double_spin(minimum, maximum, decimals, suffix, step=1.0):
    spin = QDoubleSpinBox()
    spin.setRange(minimum, maximum)
    spin.setDecimals(decimals)
    spin.setSingleStep(step)
    spin.setSuffix(suffix)
    return spin


class ProjectBudgetDialog(QDialog):
    """Man-month budget of a project and the per-person timesheet allocation it implies."""

    def __init__(self, project_id, parent=None):
        super().__init__(parent)
        self.project_id = project_id
        self.cleared = False
        project = db.get_project(project_id)
        self.setWindowTitle(f"Man-Month Budget - {project[1] if project else ''}")
        self.resize(480, 520)

        budget = db.get_project_budget(project_id) or {}
        layout = QVBoxLayout(self)

        inputs_box = QGroupBox("Inputs")
        inputs = QFormLayout(inputs_box)

        self.budget_input = _double_spin(0, 100000, 2, " person-months", 0.5)
        self.budget_input.setToolTip("Total person-months of the project (e.g. from the workbook's WP months data).")
        self.budget_input.setValue(budget.get("budget_pm") or 0)
        inputs.addRow("Total project workload:", self.budget_input)

        self.duration_input = _double_spin(0, 1200, 2, " months")
        duration = budget.get("duration_months")
        if not duration and project:
            duration = db.months_between(project[2], project[3])
        self.duration_input.setValue(duration or 0)
        self.duration_input.setToolTip("Project duration (as in the JRP). Pre-filled from the project dates.")
        inputs.addRow("Project duration:", self.duration_input)

        self.staff_input = QSpinBox()
        self.staff_input.setRange(0, 10000)
        self.staff_input.setSuffix(" people")
        self.staff_input.setValue(int(budget.get("staff_count") or 0))
        inputs.addRow("People on the project:", self.staff_input)

        self.hours_input = _double_spin(0.5, 24, 2, " hours", 0.5)
        self.hours_input.setValue(budget.get("hours_per_day") or db.WORK_HOURS_PER_DAY)
        inputs.addRow("Working hours per day:", self.hours_input)

        self.workdays_input = _double_spin(1, 31, 1, " days")
        self.workdays_input.setValue(budget.get("workdays_per_month") or db.DEFAULT_WORKDAYS_PER_MONTH)
        inputs.addRow("Workdays per month:", self.workdays_input)
        layout.addWidget(inputs_box)

        results_box = QGroupBox("Project")
        results = QFormLayout(results_box)
        self.pm_month_label = QLabel()
        results.addRow("Workload per month:", self.pm_month_label)
        self.pm_person_label = QLabel()
        self.pm_person_label.setWordWrap(True)
        results.addRow("Per person per month:", self.pm_person_label)
        note = QLabel(f"{db.MGA_DAYS_PER_YEAR} days = 12 months, in accordance with the MGA "
                      f"(1 person-month = {db.MAN_DAYS_PER_MONTH:.2f} days)")
        note.setObjectName("pageSubtitle")
        results.addRow(note)
        layout.addWidget(results_box)

        timesheet_box = QGroupBox("Result")
        timesheet = QFormLayout(timesheet_box)
        self.daily_label = QLabel()
        self.daily_label.setStyleSheet(HIGHLIGHT_DAILY)
        timesheet.addRow("Per person per workday:", self.daily_label)
        self.leftover_label = QLabel()
        self.leftover_label.setStyleSheet(HIGHLIGHT_LEFTOVER)
        timesheet.addRow("Left over per person per month:", self.leftover_label)
        hint = QLabel("When booking time, enter the daily amount on every workday and spread the "
                      "left-over minutes by hand over other days of the month.")
        hint.setWordWrap(True)
        hint.setObjectName("pageSubtitle")
        timesheet.addRow(hint)
        self.check1_label = QLabel()
        timesheet.addRow("Check 1 (hours/person/month):", self.check1_label)
        self.check2_label = QLabel()
        timesheet.addRow("Check 2 (total person-months):", self.check2_label)
        layout.addWidget(timesheet_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        clear_btn = buttons.addButton("Clear Budget", QDialogButtonBox.ButtonRole.ResetRole)
        clear_btn.clicked.connect(self.clear_budget)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for spin in (self.budget_input, self.duration_input, self.staff_input, self.hours_input, self.workdays_input):
            spin.valueChanged.connect(self.recalculate)
        self.recalculate()

    def values(self):
        return (self.budget_input.value(), self.duration_input.value(), self.staff_input.value(),
                self.hours_input.value(), self.workdays_input.value())

    def recalculate(self):
        result = db.calculate_allocation(*self.values())
        labels = (self.pm_month_label, self.pm_person_label, self.daily_label, self.leftover_label,
                  self.check1_label, self.check2_label)
        if result is None:
            for label in labels:
                label.setText("-")
            self.daily_label.setText("Enter workload, duration and people")
            return
        self.pm_month_label.setText(f"{result['pm_per_month']:.5f} person-months")
        self.pm_person_label.setText(
            f"{result['pm_per_person_month']:.5f} person-months  =  {result['days_per_person_month']:.5f} days"
            f"  =  {result['hours_per_person_month']:.4f} hours"
        )
        self.daily_label.setText(f"{result['daily_hours']} h {result['daily_minutes']} min")
        self.leftover_label.setText(f"{result['leftover_minutes']:.5f} min")
        self.check1_label.setText(f"{result['check_hours']:.4f} hours")
        self.check2_label.setText(f"{result['check_pm']:g} person-months")

    def save(self):
        budget_pm, duration, staff, hours, workdays = self.values()
        db.set_project_budget(self.project_id, budget_pm or None, duration or None, staff or None, hours, workdays)
        self.accept()

    def clear_budget(self):
        db.set_project_budget(self.project_id)
        self.cleared = True
        self.accept()
