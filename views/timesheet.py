from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import database as db
from .theme import is_dark


def minutes_spinbox(value=0):
    spin = QSpinBox()
    spin.setRange(0, 24 * 60)
    spin.setSingleStep(5)
    spin.setSuffix(" min")
    spin.setSpecialValueText("-")
    spin.setValue(int(round(value or 0)))
    return spin


def _readonly_item(text, align_right=False):
    item = QTableWidgetItem(text)
    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
    if align_right:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return item


class TimesheetTab(QWidget):
    """Minutes actually worked on one project, entered per day, summed per month."""

    def __init__(self, project_id, on_change=None):
        super().__init__()
        self.project_id = project_id
        self.on_change = on_change
        self.loading = False

        root = QVBoxLayout(self)

        header = QHBoxLayout()
        prev_btn = QPushButton("<")
        prev_btn.setFixedWidth(30)
        prev_btn.clicked.connect(lambda: self.month_picker.setDate(self.month_picker.date().addMonths(-1)))
        header.addWidget(prev_btn)
        self.month_picker = QDateEdit()
        self.month_picker.setDisplayFormat("MMMM yyyy")
        self.month_picker.setCalendarPopup(True)
        self.month_picker.setDate(QDate.currentDate())
        self.month_picker.dateChanged.connect(self.load_month)
        header.addWidget(self.month_picker)
        next_btn = QPushButton(">")
        next_btn.setFixedWidth(30)
        next_btn.clicked.connect(lambda: self.month_picker.setDate(self.month_picker.date().addMonths(1)))
        header.addWidget(next_btn)
        this_month = QPushButton("This Month")
        this_month.clicked.connect(lambda: self.month_picker.setDate(QDate.currentDate()))
        header.addWidget(this_month)
        header.addStretch()
        root.addLayout(header)

        self.month_summary = QLabel()
        self.month_summary.setWordWrap(True)
        root.addWidget(self.month_summary)

        body = QHBoxLayout()
        self.days_table = QTableWidget(0, 3)
        self.days_table.setHorizontalHeaderLabels(["Date", "Day", "Minutes worked"])
        self.days_table.verticalHeader().setVisible(False)
        self.days_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.days_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        body.addWidget(self.days_table, 3)

        history = QVBoxLayout()
        history.addWidget(QLabel("Monthly workload"))
        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["Month", "Booked", "PM", "Target", "Difference"])
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        history.addWidget(self.history_table)
        self.total_label = QLabel()
        self.total_label.setWordWrap(True)
        history.addWidget(self.total_label)
        body.addLayout(history, 4)
        root.addLayout(body)

        self.load_month()

    def showEvent(self, event):
        super().showEvent(event)
        self.load_month()  # entries may have been made on the Daily Log page

    def _year_month(self):
        d = self.month_picker.date()
        return d.year(), d.month()

    def load_month(self):
        self.loading = True
        year, month = self._year_month()
        entries = db.get_time_entries_for_month(self.project_id, year, month)
        first = QDate(year, month, 1)
        weekend_color = QColor("#2b3138" if is_dark() else "#f1f3f5")

        self.days_table.setRowCount(first.daysInMonth())
        for row in range(first.daysInMonth()):
            day = first.addDays(row)
            iso = day.toString(Qt.DateFormat.ISODate)
            date_item = _readonly_item(iso)
            day_item = _readonly_item(day.toString("ddd"))
            if day.dayOfWeek() >= 6:
                date_item.setBackground(weekend_color)
                day_item.setBackground(weekend_color)
            if day == QDate.currentDate():
                font = date_item.font()
                font.setBold(True)
                date_item.setFont(font)
                day_item.setFont(font)
            self.days_table.setItem(row, 0, date_item)
            self.days_table.setItem(row, 1, day_item)
            spin = minutes_spinbox(entries.get(iso, 0))
            spin.valueChanged.connect(lambda value, d=iso: self.save_entry(d, value))
            self.days_table.setCellWidget(row, 2, spin)
        self.loading = False
        self.update_summaries()

    def save_entry(self, date_str, minutes):
        if self.loading:
            return
        db.set_time_entry(self.project_id, date_str, minutes)
        self.update_summaries()
        if self.on_change:
            self.on_change()

    def update_summaries(self):
        year, month = self._year_month()
        summary = db.get_time_summary(self.project_id, year, month)
        budget = db.get_project_budget(self.project_id) or {}
        allocation = db.get_project_allocation(self.project_id)

        days_booked = len(db.get_time_entries_for_month(self.project_id, year, month))
        text = (f"<b>{self.month_picker.date().toString('MMMM yyyy')}:</b> "
                f"{db.format_minutes(summary['month_minutes'])} on {days_booked} day(s) "
                f"= {summary['month_pm']:.4f} PM")
        target = summary["target_minutes"]
        if target:
            diff = round(summary["month_minutes"] - target)
            status = ("target reached" if diff == 0 else
                      f"{db.format_minutes(diff)} over" if diff > 0 else f"{db.format_minutes(-diff)} still to book")
            text += (f"  ·  target {db.format_minutes(target)} ({allocation['daily_hours']} h "
                     f"{allocation['daily_minutes']} min per workday)  ·  {status}")
        else:
            text += "  ·  set a Man-Month Budget to see the monthly target"
        self.month_summary.setText(text)

        current = f"{year:04d}-{month:02d}"
        months = dict(db.get_monthly_time(self.project_id))
        months.setdefault(current, 0)
        hours_per_day = budget.get("hours_per_day")
        self.history_table.setRowCount(len(months))
        for row, key in enumerate(sorted(months, reverse=True)):
            minutes = months[key]
            label = QDate.fromString(key + "-01", Qt.DateFormat.ISODate).toString("MMM yyyy")
            self.history_table.setItem(row, 0, _readonly_item(label))
            self.history_table.setItem(row, 1, _readonly_item(db.format_minutes(minutes), True))
            self.history_table.setItem(row, 2, _readonly_item(f"{db.minutes_to_pm(minutes, hours_per_day):.4f}", True))
            if target:
                diff = round(minutes - target)
                self.history_table.setItem(row, 3, _readonly_item(db.format_minutes(target), True))
                sign = "+" if diff > 0 else "-" if diff < 0 else ""
                diff_item = _readonly_item(sign + db.format_minutes(abs(diff)), True)
                diff_item.setForeground(QColor("#27ae60" if diff >= 0 else "#d64545"))
                self.history_table.setItem(row, 4, diff_item)
            else:
                self.history_table.setItem(row, 3, _readonly_item("-", True))
                self.history_table.setItem(row, 4, _readonly_item("-", True))

        total = f"<b>Total booked:</b> {db.format_minutes(summary['total_minutes'])} = {summary['total_pm']:.4f} PM"
        if summary["personal_share_pm"]:
            percent = summary["total_pm"] / summary["personal_share_pm"] * 100
            total += (f" of your {summary['personal_share_pm']:.3f} PM share "
                      f"({budget['budget_pm']:g} PM / {budget['staff_count']:g} people) - {percent:.1f}%")
        self.total_label.setText(total)
