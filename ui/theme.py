"""Qt style sheets (dark / light)."""

from pathlib import Path

_ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()

PALETTES = {
    "dark": {
        "bg": "#0f1115", "panel": "#161a22", "card": "#1d2230", "border": "#2a3142", "text": "#e6e9ef",
        "muted": "#8b93a7", "accent": "#7c5cff", "accent2": "#22c3a6", "user": "#2b2f6b", "bot": "#1d2230",
        "danger": "#ff5c7a", "warn": "#ffb547", "input": "#11141b", "code": "#0b0d12",
    },
    "light": {
        "bg": "#f5f6fa", "panel": "#ffffff", "card": "#ffffff", "border": "#dfe3ec", "text": "#1b1f2a",
        "muted": "#6b7385", "accent": "#5b3df5", "accent2": "#0e9f85", "user": "#e7e3ff", "bot": "#ffffff",
        "danger": "#d93654", "warn": "#c77c00", "input": "#ffffff", "code": "#eceef5",
    },
}


def stylesheet(theme: str = "dark") -> str:
    c = PALETTES.get(theme, PALETTES["dark"])
    return f"""
* {{ font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', Arial, sans-serif; font-size: 10.5pt; color: {c['text']}; }}
QMainWindow, QWidget#root {{ background: {c['bg']}; }}
QFrame#sidebar {{ background: {c['panel']}; border-right: 1px solid {c['border']}; }}
QLabel#brand {{ font-size: 17pt; font-weight: 700; color: {c['text']}; }}
QLabel#subtitle {{ color: {c['muted']}; font-size: 8.5pt; }}
QLabel#section {{ color: {c['muted']}; font-size: 8pt; font-weight: 700; letter-spacing: 1px; margin-top: 10px; }}
QLabel#muted {{ color: {c['muted']}; font-size: 9pt; }}
QLabel#modelBadge {{ background: {c['card']}; border: 1px solid {c['border']}; border-radius: 8px; padding: 6px 8px;
                     color: {c['accent2']}; font-size: 9pt; }}
QLabel#statusPill {{ border-radius: 11px; padding: 3px 12px; font-weight: 600; font-size: 9pt; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QTabWidget::pane {{ border: none; background: {c['bg']}; }}
QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 9px 16px; border: none; font-weight: 600; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
QTabBar::tab:hover {{ color: {c['text']}; }}
QTextBrowser#chat {{ background: {c['bg']}; border: none; padding: 6px 14px; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
    background: {c['input']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 7px 10px;
    selection-background-color: {c['accent']}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 1px solid {c['accent']}; }}
QLineEdit#prompt {{ font-size: 11.5pt; padding: 11px 14px; border-radius: 12px; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url("{_ASSETS}/down.svg"); width: 12px; height: 12px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; background: transparent; width: 24px; }}
QSpinBox::up-arrow {{ image: url("{_ASSETS}/up.svg"); width: 11px; height: 11px; }}
QSpinBox::down-arrow {{ image: url("{_ASSETS}/down.svg"); width: 11px; height: 11px; }}
QComboBox QAbstractItemView {{ background: {c['card']}; border: 1px solid {c['border']}; selection-background-color: {c['accent']}; }}
QPushButton {{ background: {c['card']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 7px 14px; font-weight: 600; }}
QPushButton:hover {{ border-color: {c['accent']}; }}
QPushButton:pressed {{ background: {c['border']}; }}
QPushButton#primary {{ background: {c['accent']}; border: none; color: white; }}
QPushButton#primary:hover {{ background: {c['accent']}; border: 1px solid white; }}
QPushButton#danger {{ color: {c['danger']}; }}
QFrame#confirmBar {{ background: {c['card']}; border: 1px solid {c['warn']}; border-radius: 10px; }}
QFrame#confirmBar QLabel {{ font-weight: 600; }}
QPushButton#mic {{ border-radius: 22px; min-width: 44px; max-width: 44px; min-height: 44px; max-height: 44px;
                   font-size: 15pt; padding: 0; background: {c['card']}; }}
QPushButton#mic[active="true"] {{ background: {c['danger']}; border: none; }}
QPushButton#chip {{ background: transparent; border: 1px solid {c['border']}; border-radius: 13px; padding: 4px 11px;
                    font-weight: 500; color: {c['muted']}; font-size: 9pt; }}
QPushButton#chip:hover {{ color: {c['text']}; border-color: {c['accent']}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {c['border']}; background: {c['input']}; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border: 1px solid {c['accent']}; image: url("{_ASSETS}/check.svg"); }}
QListWidget::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {c['muted']}; background: {c['input']}; }}
QListWidget::indicator:checked {{ background: {c['accent']}; border: 1px solid {c['accent']}; image: url("{_ASSETS}/check.svg"); }}
QTableWidget, QListWidget {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px;
                             gridline-color: {c['border']}; alternate-background-color: {c['card']}; }}
QTableWidget::item, QListWidget::item {{ padding: 6px; }}
QTableWidget::item:selected, QListWidget::item:selected {{ background: {c['accent']}; color: white; }}
QHeaderView {{ background: {c['card']}; border: none; }}
QTableCornerButton::section {{ background: {c['card']}; border: none; }}
QHeaderView::section {{ background: {c['card']}; color: {c['muted']}; border: none; padding: 6px; font-weight: 700; }}
QGroupBox {{ border: 1px solid {c['border']}; border-radius: 10px; margin-top: 14px; padding: 12px 10px 10px 10px; background: {c['panel']}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {c['muted']}; font-weight: 700; }}
QScrollBar:vertical {{ background: transparent; width: 9px; }}
QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {c['card']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 5px; }}
QStatusBar {{ background: {c['panel']}; color: {c['muted']}; border-top: 1px solid {c['border']}; }}
"""
