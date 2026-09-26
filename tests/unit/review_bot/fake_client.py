"""Client Telegram finto: registra le chiamate invece di fare rete (AC di WP-12)."""

from __future__ import annotations

from dataclasses import dataclass

from clipper.review_bot.formatting import InlineKeyboard


@dataclass
class SentMessage:
    chat_id: int
    text: str
    keyboard: InlineKeyboard | None


@dataclass
class EditedMessage:
    chat_id: int
    message_id: int
    text: str
    keyboard: InlineKeyboard | None


class FakeTelegramClient:
    def __init__(self) -> None:
        self.sent: list[SentMessage] = []
        self.edited: list[EditedMessage] = []
        self.answered_callbacks: list[tuple[str, str | None]] = []
        self._next_message_id = 1

    async def send_message(
        self, chat_id: int, text: str, reply_markup: InlineKeyboard | None = None
    ) -> int:
        self.sent.append(SentMessage(chat_id, text, reply_markup))
        message_id = self._next_message_id
        self._next_message_id += 1
        return message_id

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, reply_markup: InlineKeyboard | None = None
    ) -> None:
        self.edited.append(EditedMessage(chat_id, message_id, text, reply_markup))

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.answered_callbacks.append((callback_query_id, text))
