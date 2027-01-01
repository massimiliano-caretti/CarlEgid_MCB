"""
Former location of the Telegram bridge, now the Telegram adapter of the channel framework
(engine/integrations/channels/telegram.py). Importing this module gives that very module, so code
and tests that patch names of engine.integrations.telegram_bridge patch the adapter itself.
"""

from engine.core import moved_module
from engine.integrations.channels import telegram as _telegram

moved_module.stands_for(__name__, _telegram)
