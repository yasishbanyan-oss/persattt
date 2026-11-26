import asyncio
import logging
import sys

# Windows consoles often default to cp1252, which cannot encode Persian text
# written to the log and crashes the bot at startup. Force UTF-8 if possible.
try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except Exception:
    pass

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ChatJoinRequestHandler, ChatMemberHandler, TypeHandler, filters,
    ContextTypes, ApplicationHandlerStop, PreCheckoutQueryHandler,
    ChatBoostHandler,
)

from config import BOT_TOKEN, SUPER_ADMIN_ID
from utils import premium
import db
import points
from db import init_db
from handlers import (
    start, admin_panel, handle_admin_callbacks, handle_admin_messages,
    handle_channel_callbacks, handle_channel_messages, handle_post_callbacks,
    handle_post_messages, handle_contest_callbacks, handle_contest_messages,
    handle_join_callbacks, handle_join_messages, handle_lottery_callbacks,
    handle_join_request, handle_force_join_callbacks, handle_chat_member_update,
    handle_usermgmt_callbacks, handle_usermgmt_messages,
)
from handlers_menu import handle_menu_button
from handlers_activity import handle_group_message, handle_channel_comment, handle_group_sticker, daily_leaderboard_job
from handlers_missions import handle_mission_screenshot, handle_message_reaction, handle_mission_review_callback
from verification import (
    handle_verify_command, handle_number_command, handle_verification_photo,
    handle_review_callback, handle_contact,
)
from handlers_stars import handle_pre_checkout, handle_successful_payment, handle_chat_boost
from handlers_ai_chat import handle_ai_chat
from handlers_support import handle_support_callbacks, handle_support_messages, ensure_support_schema

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def handle_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Notify group when the bot is added as admin/member (one-time friendly note)."""
    cm = update.my_chat_member
    if not cm:
        return
    if cm.chat.type not in ('group', 'supergroup'):
        return
    if cm.new_chat_member.status in ('administrator', 'member') and cm.old_chat_member.status in ('left', 'kicked', None):
        try:
            await context.bot.send_message(
                cm.chat.id,
                '🤩 ربات با موفقیت به گروه اضافه شد.\n\n'
                '✅ جهت فعال شدن هوش مصنوعی مخصوص و آنالیز پیام کاربران ربات را مدیر گروه کنید.\n\n'
                f'{premium("📱")} برای مشاهده جدول آمار روزانه مسابقه از دستور آمار مسابقه استفاده کنید.'
            )
        except Exception:
            pass


BAN_NOTIFIED = {}

async def global_ban_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user:
        return
    uid = update.effective_user.id
    # Verification gate: block unverified users when review channel is configured
    try:
        import verification
        # Verification gate only applies in PRIVATE chats; never spam groups.
        chat = update.effective_chat
        is_private = bool(chat and chat.type == 'private')
        review_channel = await verification.get_review_channel() if is_private else 0
        if review_channel and await db.is_admin(uid) is False and uid != SUPER_ADMIN_ID:
            if not await db.is_user_verified(uid):
                msg = update.effective_message
                text = (msg.text or '') if msg else ''
                allowed_cmds = ('/start', '/verify', '/number')
                is_allowed_cmd = any(text.startswith(c) for c in allowed_cmds)
                is_photo = bool(update.message and update.message.photo)
                is_contact = bool(update.message and update.message.contact)
                cb = update.callback_query
                # Allow verification review callbacks for admins in channel
                if not (is_allowed_cmd or is_photo or is_contact):
                    if cb:
                        await cb.answer('ابتدا احراز هویت کنید. /verify', show_alert=True)
                    elif msg:
                        try:
                            await msg.reply_text('❓ ابتدا احراز هویت را انجام دهید.\n\nاحراز هویت مجدد با /verify')
                        except Exception:
                            pass
                    raise ApplicationHandlerStop
    except ApplicationHandlerStop:
        raise
    except Exception:
        pass
    if await db.is_user_banned(uid):
        from datetime import datetime
        today = datetime.now().strftime('%Y-%m-%d')
        # Only notify in private chats so the bot stays silent in groups.
        chat = update.effective_chat
        is_private = bool(chat and chat.type == 'private')
        if is_private and BAN_NOTIFIED.get(uid) != today:
            BAN_NOTIFIED[uid] = today
            msg = 'شما از ربات مسدود شده‌اید.'
            if update.callback_query:
                await update.callback_query.answer(msg, show_alert=True)
            elif update.message:
                await update.message.reply_text(msg)
        raise ApplicationHandlerStop


async def post_init(app: Application):
    # Expose the live application to background helpers (cap notifications etc.)
    try:
        import verification as _ver
        _ver.APPLICATION_REF = app
    except Exception:
        logger.exception('failed to expose application reference')
    await init_db()
    # Populate custom emoji sticker set cache from getStickerSet if needed.
    # (No-op if unreachable; premium helper gracefully falls back to plain emoji.)
    try:
        import missions
        await missions.init_missions_schema()
    except Exception:
        logger.exception('missions schema init failed')

    try:
        # Ensure game_settings / verification / points_cap tables exist
        await init_db()
    except Exception:
        logger.exception('verification schema init failed')
    try:
        await ensure_support_schema()
    except Exception:
        logger.exception('support schema init failed')
    logger.info('DB initialized')
    # Recover pending contests (Bug 6)
    try:
        from handlers_contest import _schedule_end
        due = await db.list_due_contests()
        for cid, end_time in due:
            _schedule_end(app, cid, end_time)
        logger.info(f'Recovered {len(due)} pending contests')
    except Exception:
        logger.exception('Contest recovery failed')
    try:
        import ai
        logger.info('AI status: %s', ai.status_summary())
        if not ai.is_enabled():
            logger.warning('GROK_API_KEY is empty — AI features disabled (bot still runs).')
    except Exception:
        logger.exception('AI status check failed')
    # Schedule daily leaderboard payout at 23:55 UTC (explicit tz to match _today).
    try:
        import datetime as _dt
        jq = app.job_queue
        if jq is not None:
            jq.run_daily(
                daily_leaderboard_job,
                time=_dt.time(hour=23, minute=55, tzinfo=_dt.timezone.utc),
                name='daily_leaderboard',
            )
            logger.info('Daily leaderboard job scheduled at 23:55 UTC')
    except Exception:
        logger.exception('Failed to schedule daily leaderboard job')


def build_application() -> Application:
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    # Global ban check (group -99 ensures it runs before everything)
    app.add_handler(TypeHandler(Update, global_ban_check), group=-99)

    async def cmd_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
        # Only respond in private chats; group stays silent except 'آمار مسابقه'.
        if update.effective_chat.type != 'private':
            return
        from handlers_menu import _build_top10_leaderboard
        text = await _build_top10_leaderboard(update.effective_user.id)
        await update.message.reply_text(text, parse_mode='HTML')

    # All ordinary commands are private-only. Group chat stays silent.
    PV = filters.ChatType.PRIVATE
    app.add_handler(CommandHandler('start', start, filters=PV))
    app.add_handler(CommandHandler('leaderboard', cmd_leaderboard, filters=PV))
    app.add_handler(CommandHandler('verify', handle_verify_command, filters=PV))
    app.add_handler(CommandHandler('number', handle_number_command, filters=PV))
    try:
        from verification import handle_number_callback
        app.add_handler(CallbackQueryHandler(handle_number_callback, pattern=r'^num:'))
    except Exception:
        logger.exception('Failed to register handle_number_callback')

    async def cmd_pay_daily(update: Update, context: ContextTypes.DEFAULT_TYPE):
        from config import SUPER_ADMIN_ID
        if update.effective_user.id != SUPER_ADMIN_ID:
            await update.message.reply_text('فقط ادمین کل.')
            return
        from handlers_activity import daily_leaderboard_job
        await daily_leaderboard_job(context)
        await update.message.reply_text('پاداش‌های روزانه پرداخت شد.')

    app.add_handler(CommandHandler('pay_daily', cmd_pay_daily, filters=PV))

    async def cmd_activate_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.type not in ('group', 'supergroup'):
            return
        # Check if bot is admin
        try:
            member = await context.bot.get_chat_member(update.effective_chat.id, context.bot.id)
            if member.status not in ('administrator', 'creator'):
                await update.message.reply_text('ربات باید ادمین گروه باشد.')
                return
        except Exception:
            return
        await update.message.reply_text('✅ بخش امتیازدهی به کامنت و آمار روزانه ربات فعال شد.')

    async def cmd_stats_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
        from handlers_activity import format_leaderboard, _today
        from datetime import datetime
        day = _today()
        leaders = await points.group_daily_leaderboard(day, limit=5)
        text = await format_leaderboard(leaders, day, is_global=False)
        await update.message.reply_text(text, parse_mode='HTML')

    app.add_handler(MessageHandler(filters.Regex(r'^------ ثبت کامنت و آمار -------$'), cmd_activate_stats))
    app.add_handler(MessageHandler(filters.Regex(r'^آمار مسابقه$'), cmd_stats_text))
    app.add_handler(CommandHandler('admin', admin_panel, filters=PV))
    app.add_handler(ChatJoinRequestHandler(handle_join_request))
    app.add_handler(ChatMemberHandler(handle_chat_member_update, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(handle_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    # Main reply-keyboard menu router — must run before generic message handlers
    app.add_handler(MessageHandler(filters.TEXT, handle_menu_button), group=-1)

    # Central verification gate for private chats. Unverified users (when a
    # review channel is configured) can only interact with /start, /verify,
    # /number, photos, and contacts; everything else is blocked silently.
    async def verification_gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat = update.effective_chat
        user = update.effective_user
        if not chat or chat.type != 'private' or not user:
            return
        try:
            import verification
            import db as _db
            review_channel = await verification.get_review_channel()
            if not review_channel:
                return
            if user.id == SUPER_ADMIN_ID:
                return
            if await _db.is_admin(user.id):
                return
            if await _db.is_user_verified(user.id):
                return
            msg = update.message
            text = (msg.text or '') if msg else ''
            allowed = ('/start', '/verify', '/number')
            if any(text.startswith(c) for c in allowed):
                return
            if msg and (msg.photo or msg.contact):
                return
            # Block everything else silently (callback queries get a callback answer)
            if update.callback_query:
                await update.callback_query.answer('ابتدا احراز هویت را کامل کنید.', show_alert=True)
                raise ApplicationHandlerStop
            if msg:
                await msg.reply_text('برای استفاده از ربات ابتدا /start را بزنید و مراحل احراز هویت را کامل کنید.')
                raise ApplicationHandlerStop
        except ApplicationHandlerStop:
            raise
        except Exception:
            logger.exception('verification_gate error')

    app.add_handler(TypeHandler(Update, verification_gate), group=-97)

    # Telegram Stars + chat boosts
    app.add_handler(PreCheckoutQueryHandler(handle_pre_checkout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, handle_successful_payment))
    app.add_handler(ChatBoostHandler(handle_chat_boost))
    # Note: Telegram Bot API does not provide updates for native channel star donations.
    # The only reliable method is the bot's own invoice (handled in handle_successful_payment).

    # Central gate: any callback query that arrives in a group/supergroup is
    # dropped silently (no reply, no operation). Only PV callbacks are allowed.
    async def group_callback_gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat = update.effective_chat
        if chat and chat.type in ('group', 'supergroup'):
            try:
                await update.callback_query.answer()
            except Exception:
                pass
            raise ApplicationHandlerStop

    app.add_handler(CallbackQueryHandler(group_callback_gate), group=-98)

    # Callback routers — reached only in private chats (group gate above blocks others).
    app.add_handler(CallbackQueryHandler(handle_admin_callbacks, pattern=r'^admin:'))
    app.add_handler(CallbackQueryHandler(handle_channel_callbacks, pattern=r'^chan:'))
    app.add_handler(CallbackQueryHandler(handle_post_callbacks, pattern=r'^post:'))
    app.add_handler(CallbackQueryHandler(handle_contest_callbacks, pattern=r'^contest:'))
    app.add_handler(CallbackQueryHandler(handle_join_callbacks, pattern=r'^join:'))
    app.add_handler(CallbackQueryHandler(handle_force_join_callbacks, pattern=r'^check_join$'))
    app.add_handler(CallbackQueryHandler(handle_lottery_callbacks, pattern=r'^lot:'))
    app.add_handler(CallbackQueryHandler(handle_usermgmt_callbacks, pattern=r'^usermgmt:'))
    app.add_handler(CallbackQueryHandler(handle_support_callbacks, pattern=r'^support:'))
    app.add_handler(CallbackQueryHandler(handle_review_callback, pattern=r'^verify:'))
    app.add_handler(CallbackQueryHandler(handle_mission_review_callback, pattern=r'^mreview:'))
    # Phone contact verification (removes points cap)
    app.add_handler(MessageHandler(filters.CONTACT & filters.ChatType.PRIVATE, handle_contact), group=8)

    # AI Chat in groups (replies/mentions)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & (filters.TEXT | filters.PHOTO), handle_ai_chat), group=9)

    # Channel reaction updates (auto-advance reaction missions)
    try:
        from telegram.ext import MessageReactionHandler
        app.add_handler(MessageReactionHandler(handle_message_reaction), group=9)
    except Exception:
        logger.warning('MessageReactionHandler unavailable; reaction missions rely on screenshots')

    # Game-profile verification photos (private chat)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.PHOTO, handle_verification_photo), group=8)

    # Mission screenshot submission (private chat photos)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.PHOTO, handle_mission_screenshot), group=10)

    # Activity tracking (group messages + channel comments)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND, handle_group_message), group=10)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND, handle_channel_comment), group=11)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.Sticker.ALL, handle_group_sticker), group=12)

    # Message routers (stateful conversations) — private-only.
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_admin_messages), group=0)
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_channel_messages), group=1)
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_post_messages), group=2)
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_contest_messages), group=3)
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_join_messages), group=4)
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_usermgmt_messages), group=5)
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & PV, handle_support_messages), group=6)
    return app


def main():
    app = build_application()
    logger.info('Bot starting...')

    # Python 3.14 no longer creates a default event loop on the main thread,
    # but PTB's run_polling() internally calls asyncio.get_event_loop().
    # Create and register one explicitly before calling run_polling().
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except (RuntimeError, DeprecationWarning):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    try:
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
            close_loop=False,
        )
    except Exception:
        logger.exception('Bot crashed')
        raise
    finally:
        try:
            if not loop.is_closed():
                loop.close()
        finally:
            asyncio.set_event_loop(None)


if __name__ == '__main__':
    main()
