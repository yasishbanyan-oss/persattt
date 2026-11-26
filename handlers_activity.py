"""Group & channel activity tracking, leaderboard, and daily rewards."""
import asyncio
import hashlib
import logging
from datetime import datetime, timezone

from telegram import Update
from telegram.ext import ContextTypes

import ai
import points
import missions
from config import MAIN_GROUP_ID
from utils import premium

logger = logging.getLogger(__name__)

MIN_TEXT_LEN = 1
SPAM_KEYWORDS = {'spam', 'test', 'salam', 'سلام', 'hi', 'testt'}
DAILY_REWARDS = [15, 12, 10, 8, 6]


def _today() -> str:
    """Single source of 'today' key. Uses UTC to match the daily job at 23:55 UTC."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


def _looks_like_spam(text: str) -> bool:
    t = (text or '').strip()
    if not t:
        return True
    if len(t) < MIN_TEXT_LEN:
        return True
    stripped = t.lower().strip('!?.، ')
    if stripped in SPAM_KEYWORDS:
        return True
    # Only treat as spam if it's very long and extremely repetitive
    if len(t) > 20 and len(set(t.replace(' ', ''))) <= 2:
        return True
    if t.count('http') > 2 or t.count('@') > 3:
        return True
    return False


async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.text or not msg.from_user:
        return
    logger.info(f'Group message received from {msg.from_user.id} in {update.effective_chat.id}: {msg.text[:20]}')
    if msg.from_user.is_bot:
        return
    chat = update.effective_chat
    if not chat or chat.type not in ('group', 'supergroup'):
        return
    # Banned users' messages are never counted.
    try:
        import db as _db
        if await _db.is_user_banned(msg.from_user.id):
            return
    except Exception:
        logger.exception('ban check failed in handle_group_message')
    # Unverified users' messages are never counted while a review channel is set.
    try:
        import db as _db2
        import verification as _ver
        review_channel = await _ver.get_review_channel()
        if review_channel and not await _db2.is_admin(msg.from_user.id):
            from config import SUPER_ADMIN_ID as _SA
            if msg.from_user.id != _SA and not await _db2.is_user_verified(msg.from_user.id):
                return
    except Exception:
        logger.exception('verification gate failed in handle_group_message')
    # Only filter if MAIN_GROUP_ID is explicitly set and non-zero
    if MAIN_GROUP_ID != 0 and chat.id != MAIN_GROUP_ID:
        return

    # Skip channel comments: they are processed by handle_channel_comment, not
    # counted as group activity. Detection: a reply to a channel post.
    _reply = msg.reply_to_message
    if _reply is not None:
        _origin = getattr(_reply, 'sender_chat', None)
        if _origin is not None and getattr(_origin, 'type', None) == 'channel':
            return

    user_id = msg.from_user.id
    text = msg.text

    await points.ensure_user(user_id)

    if _looks_like_spam(text):
        await points.record_group_message(chat.id, user_id, msg.message_id, text, _today(), accepted=False)
        return

    text_hash = hashlib.sha256(text.strip().lower().encode('utf-8')).hexdigest()
    if await points.has_recent_duplicate_text(user_id, text_hash, _today()):
        await points.record_group_message(chat.id, user_id, msg.message_id, text, _today(), accepted=False)
        return

    # AI quality check (fail-soft): only reject very low-quality messages when
    # the model is actually available; otherwise record normally.
    try:
        quality = await ai.classify_message_quality(text)
    except Exception:
        quality = None
    if quality is not None and quality < 0.1:
        await points.record_group_message(chat.id, user_id, msg.message_id, text, _today(), accepted=False)
        return

    accepted = await points.record_group_message(chat.id, user_id, msg.message_id, text, _today(), accepted=True)
    if not accepted:
        logger.warning(f'Failed to record message for {user_id}')
        return
    logger.info(f'Message counted for {user_id}')

    # Notify if the user just hit the daily points cap
    try:
        import verification
        await verification.maybe_notify_cap(context, user_id)
    except Exception:
        pass

    # Advance mission progress for group-chat missions
    try:
        completed_title = await missions.on_group_message(user_id, chat.id, msg.message_id, text)
        if completed_title:
            uid = user_id
            context.application.create_task(_send_mission_completion(context, uid, completed_title))
    except Exception:
        logger.exception('missions.on_group_message failed')


async def _send_mission_completion(context, user_id, mission_key):
    try:
        import missions
        text = await missions.render_completion_message(mission_key)
        await context.bot.send_message(user_id, text, parse_mode='HTML')
        card = await missions.render_mission_text(user_id)
        await context.bot.send_message(user_id, card, parse_mode='HTML')
    except Exception:
        logger.exception('Failed to send mission completion notice')





async def handle_group_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Advance the sticker mission when a user sends a sticker in the target group."""
    msg = update.message
    if not msg or not msg.sticker or not msg.from_user or msg.from_user.is_bot:
        return
    chat = update.effective_chat
    if not chat or chat.type not in ('group', 'supergroup'):
        return
    try:
        completed_title = await missions.on_sticker(msg.from_user.id, chat.id, msg.message_id)
        if completed_title:
            context.application.create_task(_send_mission_completion(context, msg.from_user.id, completed_title))
    except Exception:
        logger.exception('missions.on_sticker failed')


async def handle_channel_comment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Track comments in the discussion group attached to a channel."""
    msg = update.message
    if not msg or not msg.text or not msg.from_user or msg.from_user.is_bot:
        return
    chat = update.effective_chat
    if not chat or chat.type not in ('group', 'supergroup'):
        return
    reply = msg.reply_to_message
    if not reply:
        return
    origin_chat = getattr(reply, 'sender_chat', None)
    if not origin_chat or origin_chat.type != 'channel':
        return
    if _looks_like_spam(msg.text):
        return
    # Banned / unverified users' comments are never counted.
    try:
        import db as _db
        if await _db.is_user_banned(msg.from_user.id):
            return
        import verification as _ver
        review_channel = await _ver.get_review_channel()
        if review_channel and not await _db.is_admin(msg.from_user.id):
            from config import SUPER_ADMIN_ID as _SA
            if msg.from_user.id != _SA and not await _db.is_user_verified(msg.from_user.id):
                return
    except Exception:
        logger.exception('gate check failed in handle_channel_comment')
    user_id = msg.from_user.id
    text_hash = hashlib.sha256(msg.text.strip().lower().encode('utf-8')).hexdigest()
    # Use a comment-specific dedupe (channel + user + hash) so a short duplicate
    # comment in two different channels isn't wrongly merged and group_messages
    # isn't abused as a comment store.
    if not await points.record_valid_comment_once(user_id, origin_chat.id, msg.message_id, text_hash):
        return

    quality = await ai.classify_message_quality(msg.text)
    if quality is not None and quality < 0.2:
        return
    ok = await points.record_valid_comment(user_id, origin_chat.id, msg.message_id, 1)
    if not ok:
        return

    # Advance mission progress for comment missions
    try:
        completed_title = await missions.on_channel_comment(user_id, origin_chat.id, msg.message_id, msg.text)
        if completed_title:
            context.application.create_task(_send_mission_completion(context, user_id, completed_title))
    except Exception:
        logger.exception('missions.on_channel_comment failed')
    
    # Notify about points cap if reached (anti-spam, once per day)
    try:
        import verification
        await verification.maybe_notify_cap(context, user_id)
    except Exception:
        pass


async def daily_leaderboard_job(context: ContextTypes.DEFAULT_TYPE):
    """Job to run at 23:55 UTC each day: pay top 5 of today and send message to group.

    Idempotent: pay_daily_tops skips already-paid (day,user) pairs, so running
    twice (job + admin trigger) never double-pays.
    """
    day = _today()
    leaders = await points.group_daily_leaderboard(day, limit=5)
    if not leaders:
        logger.info('daily_leaderboard_job: no leaders for %s', day)
        return
    paid = await points.pay_daily_tops(day, leaders)
    logger.info('daily_leaderboard_job: paid %s users for %s', len(paid), day)
    
    # Reset today's messages so the next day starts fresh (even if triggered manually)
    import aiosqlite
    async with aiosqlite.connect(points.DB_PATH) as d:
        await d.execute('DELETE FROM group_messages WHERE day=?', (day,))
        await d.commit()
        
    # Notify users
    for user_id, rank, amount in paid:
        try:
            await context.bot.send_message(
                user_id,
                f'{premium("👑")} تبریک! شما در رتبه {rank} فعالیت امروز گروه قرار گرفتید.\n'
                f'{premium("💎")} امتیاز دریافتی: {amount}',
            )
        except Exception:
            pass

    # Broadcast leaderboard to MAIN_GROUP_ID if set
    if MAIN_GROUP_ID != 0:
        text = await format_leaderboard(leaders, day, is_global=False)
        try:
            await context.bot.send_message(MAIN_GROUP_ID, text, parse_mode='HTML')
        except Exception:
            pass


async def format_leaderboard(leaders, day=None, is_global=False):
    if is_global:
        lines = [f'{premium("💎")} <b>لیدربورد مسابقه بزرگ پسرخوانده!</b>\n']
        medals = [premium('👑'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️')]
        for i, (uid, pts) in enumerate(leaders):
            lines.append(f'{medals[i]}) <a href="tg://user?id={uid}">کاربر</a> - <code>{uid}</code>\n\n')
            lines.append(f'🎖 امتیاز در مسابقه: <b>{pts}</b>\n')
            lines.append(f'🏅 رتبه در بین پلیرها: <b>{i+1}</b>\n')
        return '\n'.join(lines)
    else:
        lines = [f'{premium("👑")} <b>جدول برترین کاربران امروز</b>', '']
        if not leaders:
            lines.append('هنوز فعالیتی امروز ثبت نشده است.')
        else:
            medals = ['🥇', '🥈', '🥉', '🏅', '🏅']
            names = ['رتبه اول', 'رتبه دوم', 'رتبه سوم', 'رتبه چهارم', 'رتبه پنجم']
            rewards = DAILY_REWARDS
            import aiosqlite
            from db import DB_PATH
            async with aiosqlite.connect(DB_PATH) as d:
                for i, (uid, cnt) in enumerate(leaders):
                    async with d.execute('SELECT username, first_name FROM all_users WHERE user_id=?', (uid,)) as cur:
                        u = await cur.fetchone()
                        uname = f'@{u[0]}' if u and u[0] else 'بدون یوزرنیم'
                        fname = u[1] if u and u[1] else 'ناشناس'
                    lines.append(f'{medals[i]} {names[i]}: {uname} (ID: <code>{uid}</code>)')
                    lines.append(f'💬 تعداد پیام: {cnt} | {premium("💎")} امتیاز روزانه: {rewards[i]}')
                    lines.append('')
        lines.append(f'{premium("📊")} اطلاعات از دیتابیس ربات استخراج شده است.')
        return '\n'.join(lines)
