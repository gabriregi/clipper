"""Wiring reale con `python-telegram-bot` (PLAN §8): l'app Telegram che gira in polling.

Poco testato di suo, di proposito: è collante attorno a una libreria esterna che richiede un
token e una rete vera. La logica sta in `handlers.py`, testata senza toccare Telegram
(l'AC di WP-12, "test con client Telegram finto"). `python-telegram-bot` è importato solo
qui, mai da `handlers.py`/`formatting.py`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from clipper.db.engine import make_engine, make_session_factory
from clipper.review_bot import handlers
from clipper.review_bot.client import PTBAdapter
from clipper.settings import get_settings

if TYPE_CHECKING:
    from telegram import Update
    from telegram.ext import ContextTypes


def build_application() -> Any:
    from telegram import Message
    from telegram.ext import (
        Application,
        CallbackQueryHandler,
        MessageHandler,
        filters,
    )

    settings = get_settings()
    session_factory = make_session_factory(make_engine(settings.database_url))
    review_config = handlers.ReviewConfig.from_config(settings.config_dir)
    chat_id = settings.telegram_review_chat_id

    async def on_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None or query.data is None or not isinstance(query.message, Message):
            return  # messaggio troppo vecchio/inaccessibile: non c'è nulla da modificare
        reviewer = query.from_user.username if query.from_user else None
        client = PTBAdapter(context.bot)
        with session_factory() as session, session.begin():
            await handlers.handle_callback(
                client,
                session,
                callback_query_id=query.id,
                chat_id=query.message.chat_id,
                message_id=query.message.message_id,
                callback_data=query.data,
                reviewer=reviewer,
            )

    async def on_text_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.message
        if message is None or message.reply_to_message is None:
            return
        # Il messaggio a cui si risponde è il prompt di "Modifica titolo": il clip_id sta lì
        # (format_title_prompt lo scrive esplicitamente), non serve tenerlo altrove.
        prompt_text = message.reply_to_message.text or ""
        match = re.search(r"per (\S+)\.$", prompt_text)
        if not match:
            return
        client = PTBAdapter(context.bot)
        reviewer = message.from_user.username if message.from_user else None
        with session_factory() as session, session.begin():
            await handlers.apply_title_edit(
                client,
                session,
                chat_id=message.chat_id,
                message_id=message.reply_to_message.message_id,
                clip_id=match.group(1),
                new_title=message.text or "",
                reviewer=reviewer,
            )

    async def on_check_timeouts(context: ContextTypes.DEFAULT_TYPE) -> None:
        client = PTBAdapter(context.bot)
        with session_factory() as session, session.begin():
            await handlers.apply_timeout_defaults(client, session, chat_id, review_config)

    application = Application.builder().token(settings.telegram_bot_token).build()
    application.add_handler(CallbackQueryHandler(on_callback_query))
    application.add_handler(MessageHandler(filters.TEXT & filters.REPLY, on_text_reply))
    if application.job_queue is not None:
        application.job_queue.run_repeating(on_check_timeouts, interval=review_config.timeout_s / 4)
    return application


def run() -> None:
    """Avvia il bot in polling (PLAN §8). Ferma con Ctrl+C."""
    build_application().run_polling()
