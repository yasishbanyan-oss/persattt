"""Mission UI and screenshot submission handlers."""
import logging

from telegram import Update
from telegram.ext import ContextTypes

import missions
import points

logger = logging.getLogger(__name__)

BTN_MISSIONS = '🎯 مأموریت‌ها'


async def show_mission_card(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Render the live mission card for the user and arm the screenshot flow."""
    uid = update.effective_user.id
    await points.ensure_user(uid)
    from handlers_menu import main_menu_kb
    from utils import set_state
    try:
        text = await missions.render_mission_text(uid)
    except Exception:
        logger.exception('render_mission_text failed')
        text = '⚠️ خطا در بارگذاری مأموریت. لطفاً بعداً تلاش کنید.'
    # Arm the screenshot submission flow (only in private chat).
    if update.effective_chat and update.effective_chat.type == 'private':
        set_state(uid, update.effective_chat.id, 'wait_mission_shot')
    await update.message.reply_text(text, parse_mode='HTML', reply_markup=main_menu_kb())


async def handle_mission_screenshot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle a photo (screenshot) submitted for the current mission.

    Only relevant when a user is in a private chat with the bot; group photos
    are ignored here.
    """
    msg = update.message
    if not msg or not msg.photo or not msg.from_user:
        return
    chat = update.effective_chat
    if chat is None or chat.type != 'private':
        return
    from utils import get_state, clear_state
    st = get_state(msg.from_user.id, chat.id)
    if st and st.get('state') == 'wait_game_photo':
        return  # handled by verification flow
    # Only treat the photo as a mission screenshot when the user explicitly
    # entered the mission-shot flow. Otherwise ignore (do not swallow the photo).
    if not (st and st.get('state') == 'wait_mission_shot'):
        return
    uid = msg.from_user.id
    await points.ensure_user(uid)
    file_id = msg.photo[-1].file_id
    caption = msg.caption or ''
    image_url = ''
    try:
        file = await context.bot.get_file(file_id)
        image_url = file.file_path or ''
    except Exception:
        logger.exception('get_file failed; AI will verify without image')
    try:
        result = await missions.submit_screenshot(uid, file_id, caption, image_url)
    except Exception:
        logger.exception('submit_screenshot failed')
        await msg.reply_text('⚠️ خطا در بررسی شات. لطفاً دوباره تلاش کنید.')
        return

    if result.get('completed'):
        clear_state(uid, chat.id)
        completion = await missions.render_completion_message(result.get('key', ''))
        await msg.reply_text(
            completion + '\n\n' + result.get('reason', ''),
            parse_mode='HTML',
        )
        try:
            card = await missions.render_mission_text(uid)
            await msg.reply_text(card, parse_mode='HTML')
        except Exception:
            pass
    elif result.get('pending_review'):
        clear_state(uid, chat.id)
        review_id = result.get('review_id')
        forwarded = await _forward_review_to_channel(
            context, uid, result.get('key', ''), result.get('file_id', ''), review_id
        )
        if forwarded:
            await msg.reply_text(
                f'{premium("📱")} شات شما ثبت شد و در صف بررسی مدیر قرار گرفت. نتیجه به شما اطلاع داده می‌شود.'
            )
        else:
            await msg.reply_text(
                f'{premium("📱")} شات شما ثبت شد؛ اما ارسال به کانال بررسی ناموفق بود. لطفاً بعداً تلاش کنید.'
            )
    else:
        reason = result.get('reason') or 'شات شما تأیید نشد.'
        await msg.reply_text(f'❌ {reason}\n\nدوباره تلاش کنید.')


async def handle_message_reaction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle Telegram message_reaction updates for channel reactions.

    Bot API delivers these to bots that are admins in the channel. We advance
    reaction missions when a user adds a reaction.
    """
    mr = getattr(update, 'message_reaction', None)
    if not mr:
        return
    user = getattr(mr, 'user', None)
    chat = getattr(mr, 'chat', None)
    if not user or user.is_bot or not chat:
        return
    new_reactions = getattr(mr, 'new_reaction', None) or []
    old_reactions = getattr(mr, 'old_reaction', None) or []
    if not new_reactions:
        # Reaction removed, not added
        return
    # Only count when a NEW reaction type was added (or old was empty). A pure
    # change from one type to another on the same post does NOT count again.
    new_types = set()
    for r in new_reactions:
        t = getattr(r, 'type', None)
        e = getattr(r, 'emoji', None)
        new_types.add((t, e))
    old_types = set()
    for r in old_reactions:
        t = getattr(r, 'type', None)
        e = getattr(r, 'emoji', None)
        old_types.add((t, e))
    added = new_types - old_types
    if not added:
        return
    uid = user.id
    message_id = getattr(mr, 'message_id', 0) or 0
    try:
        completed_title = await missions.on_reaction(uid, chat.id, message_id)
        if completed_title:
            context.application.create_task(
                _notify_completion(context, uid, completed_title)
            )
    except Exception:
        logger.exception('missions.on_reaction failed')


async def _notify_completion(context, user_id, mission_key):
    try:
        text = await missions.render_completion_message(mission_key)
        await context.bot.send_message(user_id, text, parse_mode='HTML')
        card = await missions.render_mission_text(user_id)
        await context.bot.send_message(user_id, card, parse_mode='HTML')
    except Exception:
        logger.exception('notify completion failed')


async def _forward_review_to_channel(context, user_id, mission_key, file_id, review_id):
    """Send the screenshot to the configured review channel with Approve/Reject buttons."""
    try:
        from verification import get_review_channel
        channel = await get_review_channel()
        if not channel:
            return False
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton('✅ تایید', callback_data=f'mreview:yes:{review_id}'),
            InlineKeyboardButton('❌ رد', callback_data=f'mreview:no:{review_id}'),
        ]])
        sent = await context.bot.send_photo(
            channel,
            photo=file_id,
            caption=(
                f'📸 شات مأموریت برای بررسی\n'
                f'{premium("👤")} کاربر: {user_id}\n'
                f'🎯 مأموریت: {mission_key}\n'
            ),
            reply_markup=kb,
        )
        if review_id:
            await missions.attach_review_message(review_id, channel, sent.message_id)
        return True
    except Exception:
        logger.exception('forward mission review failed')
        return False


async def handle_mission_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin approves/rejects a mission screenshot in the review channel."""
    q = update.callback_query
    await q.answer()
    data = q.data.split(':')
    if len(data) < 3:
        return
    decision = data[1]
    review_id = int(data[2])
    reviewer_id = q.from_user.id if q.from_user else 0
    # Authorization: SUPER_ADMIN or admin with 'verify' or 'user' or 'all' permission.
    from config import SUPER_ADMIN_ID
    import db
    authorized = reviewer_id == SUPER_ADMIN_ID
    if not authorized:
        try:
            authorized = await db.is_admin(reviewer_id)
        except Exception:
            authorized = False
    if not authorized:
        await q.answer('دسترسی ندارید.', show_alert=True)
        return
    result = await missions.decide_review(review_id, decision == 'yes', reviewer_id)
    if not result.get('ok'):
        await q.answer(result.get('reason', 'خطا'), show_alert=True)
        return
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    if result.get('approved'):
        try:
            completion = await missions.render_completion_message(result['mission_key'])
            await context.bot.send_message(result['user_id'], completion, parse_mode='HTML')
        except Exception:
            pass
    else:
        try:
            await context.bot.send_message(
                result['user_id'],
                '❌ شات مأموریت شما توسط مدیر رد شد. لطفاً دوباره تلاش کنید.'
            )
        except Exception:
            pass


async def periodic_mission_check(context: ContextTypes.DEFAULT_TYPE):
    """Background job: nothing to pay out (points are awarded on completion),
    but we rotate lazily on access. This job just logs to keep it simple.
    """
    logger.debug('periodic_mission_check tick')
