"""Legacy callback bridge for previously sent welcome menus.

New users go straight to SIN DISTRICT. Old welcome buttons are redirected to
that same menu so existing Telegram messages do not leave dead callbacks.
"""
from telegram.ext import CallbackQueryHandler

import sin_fileshare_db as db


async def legacy_welcome_callback(update, context):
    query = update.callback_query
    if not query or not query.data:
        return
    if not query.message or query.message.chat_id != query.from_user.id:
        await query.answer(
            "Menu ini hanya dapat digunakan oleh pemilik chat.",
            show_alert=True,
        )
        return
    user = db.get_user(query.from_user.id)
    if user and user.get("is_banned"):
        await query.answer("Akun diblokir.", show_alert=True)
        return
    await query.answer("Menu telah diperbarui ke SIN DISTRICT.")
    import sin_district
    await sin_district.show_shop_menu(update, context, edit=True)


def register(app):
    # Compatibility only: catches old welcome buttons already present in chats.
    # No new welcome menu, File Share shortcut, or report workflow is exposed.
    app.add_handler(
        CallbackQueryHandler(legacy_welcome_callback, pattern=r"^welcome:")
    )
