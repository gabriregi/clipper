"""Interfaccia minima verso l'API di Telegram: solo i metodi che il bot di review usa.

`TelegramClient` prende ed espone il layout della tastiera come `InlineKeyboard` (tuple
semplici, `formatting.py`): niente tipi di `python-telegram-bot`, così `handlers.py` si
testa con un `FakeTelegramClient` senza installare la libreria. `PTBAdapter` converte quel
layout nei tipi reali di PTB solo al bordo, quando si parla davvero con Telegram.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from clipper.review_bot.formatting import InlineKeyboard

if TYPE_CHECKING:
    import telegram


class TelegramClient(Protocol):
    async def send_message(
        self, chat_id: int, text: str, reply_markup: InlineKeyboard | None = None
    ) -> int:
        """Restituisce il `message_id` del messaggio inviato."""
        ...

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, reply_markup: InlineKeyboard | None = None
    ) -> None: ...

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> None: ...


def _to_ptb_markup(keyboard: InlineKeyboard | None) -> telegram.InlineKeyboardMarkup | None:
    import telegram

    if not keyboard:
        return None
    rows = [
        [telegram.InlineKeyboardButton(b.text, callback_data=b.callback_data) for b in row]
        for row in keyboard
    ]
    return telegram.InlineKeyboardMarkup(rows)


class PTBAdapter:
    """Avvolge `telegram.Bot` (importato lazy) dietro `TelegramClient`."""

    def __init__(self, bot: telegram.Bot) -> None:
        self._bot = bot

    async def send_message(
        self, chat_id: int, text: str, reply_markup: InlineKeyboard | None = None
    ) -> int:
        message = await self._bot.send_message(
            chat_id=chat_id, text=text, reply_markup=_to_ptb_markup(reply_markup)
        )
        return message.message_id

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, reply_markup: InlineKeyboard | None = None
    ) -> None:
        await self._bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=_to_ptb_markup(reply_markup),
        )

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        await self._bot.answer_callback_query(callback_query_id, text=text)
