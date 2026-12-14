"""
Small AppliCE inside the Telegram chat (integrations.telegram.applice_widgets, off by default; Bot API 10.4 widgets):

  limits.py    the documented limits, checked before sending (32768 bytes, 4096 after zlib at level 9, 1024 of state)
  formula.py   the form kind's formulas read into trees (its page's grammar), so the widget only walks them
  compiler.py  an AppliCE -> one self-contained widget: a prebuilt runtime per kind (assets/) + the AppliCE's data
  sender.py    when the widgets are offered and what is sent instead (a PNG / PDF snapshot, else a short text)
"""

from engine.integrations.channels.telegram_widgets.sender import TelegramWidgets

__all__ = ["TelegramWidgets"]
