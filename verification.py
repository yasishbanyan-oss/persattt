"""Game-photo verification captcha + points cap system.

Flow:
1. User finishes force-join -> bot asks for a game profile screenshot.
2. User sends photo -> AI pre-checks -> forwarded to the review channel with
   inline Approve/Reject buttons.
3. Admin clicks Approve -> user verified & gets access.
   Admin clicks Reject -> user gets DM and is blocked until /verify again.

Points cap:
- First 100 hours after contest start = unlimited.
- After that, max 100 points/day. Hitting the cap sends a notice and points
  to /number for phone verification to remove the cap.
"""
import logging
from datetime import datetime, timedelta

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

import ai
import db
import points
from utils import premium

logger = logging.getLogger(__name__)

# Shared application handle, set by bot.post_init, so background notifications
# (e.g. cap-hit /number prompt) can reach users even when triggered from points.py.
APPLICATION_REF = None

POINTS_CAP = 100
UNLIMITED_HOURS = 100

REVIEW_CHANNEL_KEY = 'game_photo_channel'
CONTEST_START_KEY = 'contest_started_at'


# ---------------------------------------------------------------- settings
async def get_review_channel() -> int:
    raw = await db.get_game_setting(REVIEW_CHANNEL_KEY, '0')
    try:
        return int(raw)
    except Exception:
        return 0


async def get_contest_start() -> datetime | None:
    raw = await db.get_game_setting(CONTEST_START_KEY, '')
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except Exception:
        return None


# ------------------------------------------------------------- AI pre-check
async def ai_check_game_photo(image_url: str, caption: str = '') -> dict:
    """Ask the AI whether the screenshot looks like a real game profile."""
    prompt = (
        'This is a screenshot supposedly of a user game profile. Decide if it '
        'plausibly looks like a real game account profile (level, stats, avatar, '
        'etc.) and not obviously fake/blank/unrelated. Reply strict JSON: '
        '{"ok": true|false, "reason": "<short Persian reason>"}.\n'
        f'CAPTION: {caption[:300]}'
    )
    try:
        raw = await ai.chat_with_system('You output strict JSON only.', prompt, image_url=image_url or None)
    except Exception:
        logger.exception('ai_check_game_photo failed')
        raw = None
    if not raw:
        # AI unavailable: do NOT auto-approve. Route to manual review by returning uncertain.
        return {'ok': False, 'pending_review': True, 'reason': 'بررسی خودکار در دسترس نیست؛ در انتظار بررسی مدیر.'}
    import json as _json
    try:
        s = raw.find('{')
        e = raw.rfind('}')
        data = _json.loads(raw[s:e + 1])
        return {'ok': bool(data.get('ok')), 'reason': str(data.get('reason') or '')}
    except Exception:
        return {'ok': False, 'pending_review': True, 'reason': 'پاسخ هوش مصنوعی نامعتبر بود؛ در انتظار بررسی مدیر.'}


# ------------------------------------------------------------- submission
VERIFY_PROMPT_KEY = 'verify_prompt_ts'


async def should_send_verify_prompt(user_id: int) -> bool:
    """Return True at most once per 12 hours per user (anti-spam)."""
    import aiosqlite
    key = f'{VERIFY_PROMPT_KEY}_{user_id}'
    now = datetime.now()
    async with aiosqlite.connect(points.DB_PATH) as d:
        async with d.execute('SELECT value FROM game_settings WHERE key=?', (key,)) as cur:
            row = await cur.fetchone()
        if row:
            try:
                last = datetime.fromisoformat(row[0])
                if now - last < timedelta(hours=12):
                    return False
            except Exception:
                pass
        await d.execute(
            'INSERT OR REPLACE INTO game_settings(key, value) VALUES(?,?)',
            (key, now.isoformat()),
        )
        await d.commit()
    return True


VERIFY_PROMPT_TEXT = (
    f'{premium("💎")} لطفا وارد بازی بشید و از پروفایل خودتون اسکرین شات بگیرید و همینجا ارسال کنید؛\n\n'
    'این عملیات جهت اثبات اینکه فیک نیستید انجام می‌شود. ابتدا هوش مصنوعی ربات بررسی اولیه می‌کند و سپس تیم بررسی، نتیجه نهایی را تایید یا رد می‌کند.'
)


async def handle_verify_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 5 of flow: user runs /verify after submitting the photo.

    Only proceeds when the user has already submitted a photo (flow_state=
    await_verify_cmd) OR is already verified. Otherwise it politely redirects
    them to the correct step.
    """
    uid = update.effective_user.id
    chat_id = update.message.chat_id
    from utils import set_state, clear_state
    import db as _db
    # If already verified, nothing to do.
    if await _db.is_user_verified(uid):
        await update.message.reply_text(
            '🎉 <b>حساب شما قبلاً تایید شده است.</b>\n\n'
            'از تمام امکانات ربات می‌توانید استفاده کنید.',
            parse_mode='HTML',
        )
        return
    # Must be in flow — photo sent first.
    flow = await _db.get_flow_state(uid)
    if flow != 'await_verify_cmd':
        # If previously rejected, reset state and allow re-verification.
        existing = await _db.get_verification(uid)
        if existing and existing[0] == 'rejected':
            await _db.set_verification(uid, 'pending')
            await _db.set_flow_state(uid, 'await_photo')
        # Not yet at this step: prompt for photo (unless admin bypass).
        from config import SUPER_ADMIN_ID
        if uid == SUPER_ADMIN_ID or await _db.is_admin(uid):
            await update.message.reply_text('مدیر گرامی، نیازی به احراز هویت نیست.')
            return
        from utils import premium
        set_state(uid, chat_id, 'wait_game_photo')
        await _db.set_flow_state(uid, 'await_photo')
        await update.message.reply_text(
            f'{premium("📱")} <b>ابتدا عکس پروفایل بازی‌تان را ارسال کنید.</b>\n\n'
            'بعد از دریافت عکس، دستور /verify را بزنید.',
            parse_mode='HTML',
        )
        return
    # Ready — forward the stored photo to review channel.
    existing = await _db.get_verification(uid)
    if not existing or not existing[1]:
        await update.message.reply_text('⚠️ عکسی یافت نشد. لطفاً دوباره عکس بفرستید.')
        set_state(uid, chat_id, 'wait_game_photo')
        await _db.set_flow_state(uid, 'await_photo')
        return
    file_id = existing[1]
    # Submit to review channel and wait for admin decision.
    review_channel = await get_review_channel()
    if not review_channel:
        await update.message.reply_text('⚠️ چنل بررسی عکس بازی توسط ادمین تنظیم نشده است. لطفاً بعداً تلاش کنید.')
        return
    try:
        uname = f'@{update.effective_user.username}' if update.effective_user.username else (update.effective_user.first_name or str(uid))
        sent = await context.bot.send_photo(
            review_channel,
            photo=file_id,
            caption=(
                f'عکس ارسالی توسط کاربر {uname}\n'
                f'🆔 {uid}\n\n'
                'آیا این کاربر را تایید می‌کنید؟'
            ),
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton('✅ بله', callback_data=f'verify:yes:{uid}'),
                    InlineKeyboardButton('❌ خیر', callback_data=f'verify:no:{uid}'),
                ]
            ]),
        )
        await _db.set_verification(uid, 'pending', file_id=file_id, review_msg_id=sent.message_id, review_chat_id=review_channel)
        clear_state(uid, chat_id)
        await update.message.reply_text(
            f'{premium("📱")} <b>درخواست شما ثبت شد.</b>\n\n'
            'پس از بررسی تیم مدیریت، نتیجه به شما اعلام می‌شود.',
            parse_mode='HTML',
        )
    except Exception:
        logger.exception('send to review channel failed')
        await update.message.reply_text('⚠️ خطا در ارسال به چنل بررسی. لطفاً بعداً تلاش کنید.')


async def handle_verification_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 3-4 of flow: user submitted the photo. We only SAVE it and ask
    the user to /verify. The actual review-channel submission happens in
    handle_verify_command (step 5), so photo alone never bypasses review."""
    msg = update.message
    if not msg or not msg.photo or not msg.from_user:
        return
    chat = update.effective_chat
    if chat is None or chat.type != 'private':
        return
    uid = msg.from_user.id
    await points.ensure_user(uid)

    from utils import get_state, clear_state, set_state
    import db as _db

    st = get_state(uid, msg.chat_id)
    in_flow = bool(st and st.get('state') == 'wait_game_photo')
    # Also accept if DB flow_state says await_photo (post-restart)
    if not in_flow:
        try:
            flow = await _db.get_flow_state(uid)
            in_flow = (flow == 'await_photo')
        except Exception:
            in_flow = False
    if not in_flow:
        return  # normal photo, not part of verification
    review_channel = await get_review_channel()
    if not review_channel:
        await msg.reply_text('⚠️ چنل بررسی عکس بازی توسط ادمین تنظیم نشده است. لطفاً بعداً تلاش کنید.')
        from telegram.ext import ApplicationHandlerStop
        raise ApplicationHandlerStop

    # Save file_id, mark flow as 'await_verify_cmd', and prompt /verify.
    file_id = msg.photo[-1].file_id
    await _db.set_verification(uid, 'uploaded', file_id=file_id)
    await _db.set_flow_state(uid, 'await_verify_cmd')
    clear_state(uid, msg.chat_id)
    from utils import premium as _prem
    await msg.reply_text(
        f'{_prem("⚡️")} <b>عکس دریافت شد!</b>\n\n'
        'برای ادامه، حساب خودت رو با ارسال دستور زیر تأیید کن:\n\n'
        '<code>/verify</code>\n\n'
        f'بعد از تأیید موفق، تمام امکانات ربات برات فعال می‌شه. {premium("💎")}',
        parse_mode='HTML',
    )
    from telegram.ext import ApplicationHandlerStop
    raise ApplicationHandlerStop


async def _reviewer_authorized(reviewer_id: int) -> bool:
    from config import SUPER_ADMIN_ID
    if reviewer_id == SUPER_ADMIN_ID:
        return True
    if not await db.is_admin(reviewer_id):
        return False
    perms = await db.get_admin_permissions(reviewer_id)
    if perms == 'all':
        return True
    return 'verify' in (perms or '').split(',') or 'user' in (perms or '').split(',')


async def handle_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Approve/Reject buttons pressed in the review channel."""
    q = update.callback_query
    await q.answer()
    if not q.data or not q.data.startswith('verify:'):
        return
    parts = q.data.split(':')
    if len(parts) < 3:
        return
    decision = parts[1]
    uid = int(parts[2])

    # Admin permission check (super admin OR admin with user perm OR any admin since this is
    # review channel work; keep narrow: any admin of the bot).
    try:
        from config import SUPER_ADMIN_ID
        reviewer_id = q.from_user.id if q.from_user else 0
        is_authorized = (reviewer_id == SUPER_ADMIN_ID) or await db.is_admin(reviewer_id)
    except Exception:
        is_authorized = False
    if not is_authorized:
        await q.answer('دسترسی ندارید.', show_alert=True)
        return

    # Only allow pending -> decide once. Prevent re-deciding already-decided requests.
    current = await db.get_verification(uid)
    if not current or current[0] != 'pending':
        await q.answer('این درخواست قبلاً بررسی شده یا وجود ندارد.', show_alert=True)
        return

    if decision == 'yes':
        await db.set_user_verified(uid, True)
        await db.set_verification(uid, 'approved')
        # Remove buttons so the request cannot be decided again.
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        try:
            await q.edit_message_caption(
                caption=(q.message.caption or '') + '\n\n✅ تایید شد.',
            )
        except Exception:
            pass
        try:
            from utils import premium
            await context.bot.send_message(
                uid,
                f'{premium("🎁")} <b>حسابت با موفقیت تأیید شد!</b>\n\n'
                'از این لحظه می‌تونی از تمام امکانات ربات استفاده کنی.\n\n'
                f'خوش اومدی! {premium("✨")}',
                parse_mode='HTML',
            )
        except Exception:
            pass
    elif decision == 'no':
        await db.set_user_verified(uid, False)
        await db.set_verification(uid, 'rejected')
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        try:
            await q.edit_message_caption(
                caption=(q.message.caption or '') + '\n\n❌ رد شد.',
            )
        except Exception:
            pass
        try:
            from utils import premium
            await db.set_flow_state(uid, 'await_photo')
            await context.bot.send_message(
                uid,
                '❌ <b>عکس شما توسط هوش مصنوعی رد شد.</b>\n'
                'لطفا دوباره با دستور /verify حساب خود را تایید کنید.',
                parse_mode='HTML',
            )
        except Exception:
            pass


# ----------------------------------------------------------- points cap
async def is_within_unlimited_window() -> bool:
    start = await get_contest_start()
    if not start:
        return False  # contest not started -> cap inactive only via no-points-earned path
    return datetime.now() < start + timedelta(hours=UNLIMITED_HOURS)


async def can_earn_points(user_id: int) -> tuple[bool, int]:
    """Return (allowed, points_today). Enforces 100/day after the unlimited window
    unless the user removed the cap via /number."""
    from datetime import timezone as _tz
    if await is_within_unlimited_window():
        return True, 0
    import aiosqlite
    async with aiosqlite.connect(points.DB_PATH) as d:
        async with d.execute('SELECT cap_removed, day, day_points FROM points_cap WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
    if not row:
        return True, 0
    cap_removed, day, day_points = row
    if cap_removed:
        return True, int(day_points or 0)
    today = datetime.now(_tz.utc).strftime('%Y-%m-%d')
    if day != today:
        return True, 0
    return int(day_points or 0) < POINTS_CAP, int(day_points or 0)


async def record_capped_point(user_id: int, amount: int):
    """Track points earned today for the cap."""
    import aiosqlite
    today = datetime.now().strftime('%Y-%m-%d')
    async with aiosqlite.connect(points.DB_PATH) as d:
        async with d.execute('SELECT day, day_points, cap_removed FROM points_cap WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            await d.execute('INSERT INTO points_cap(user_id, cap_removed, day, day_points) VALUES(?,0,?,?)', (user_id, today, amount))
        else:
            _day, dp, _cr = row
            if _day != today:
                await d.execute('UPDATE points_cap SET day=?, day_points=? WHERE user_id=?', (today, amount, user_id))
            else:
                await d.execute('UPDATE points_cap SET day_points=day_points+? WHERE user_id=?', (amount, user_id))
        await d.commit()


async def remove_cap(user_id: int):
    import aiosqlite
    async with aiosqlite.connect(points.DB_PATH) as d:
        await d.execute(
            'INSERT INTO points_cap(user_id, cap_removed, removed_at) VALUES(?,1,CURRENT_TIMESTAMP) '
            'ON CONFLICT(user_id) DO UPDATE SET cap_removed=1, removed_at=CURRENT_TIMESTAMP',
            (user_id,),
        )
        await d.commit()


async def is_cap_removed(user_id: int) -> bool:
    import aiosqlite
    async with aiosqlite.connect(points.DB_PATH) as d:
        async with d.execute('SELECT cap_removed FROM points_cap WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return bool(row and row[0])


async def maybe_notify_cap(context, user_id: int):
    """Send the cap-hit notice once per day when the user reaches 100 points."""
    import aiosqlite
    try:
        if await is_within_unlimited_window():
            return
        if await is_cap_removed(user_id):
            return
        from datetime import timezone as _tz
        today = datetime.now(_tz.utc).strftime('%Y-%m-%d')
        async with aiosqlite.connect(points.DB_PATH) as d:
            async with d.execute('SELECT day, day_points FROM points_cap WHERE user_id=?', (user_id,)) as cur:
                row = await cur.fetchone()
        if not row:
            return
        day, dp = row
        if day == today and int(dp or 0) >= POINTS_CAP:
            # avoid spamming: mark a per-day notice flag
            async with aiosqlite.connect(points.DB_PATH) as d:
                async with d.execute('SELECT value FROM game_settings WHERE key=?', (f'cap_notice_{user_id}_{today}',)) as cur:
                    already = await cur.fetchone()
                if already:
                    return
                await d.execute(
                    'INSERT OR REPLACE INTO game_settings(key, value) VALUES(?,?)',
                    (f'cap_notice_{user_id}_{today}', '1'),
                )
                await d.commit()
            try:
                await context.bot.send_message(
                    user_id,
                    '✅ شما 100 امتیاز امروز را جمع‌آوری کرده‌اید.\n'
                    'محدودیت امتیاز برای شما فعال شد.\n\n'
                    'جهت غیرفعال سازی محدودیت از طریق دستور /number حساب خود را تایید کنید.',
                )
            except Exception:
                pass
    except Exception:
        logger.exception('maybe_notify_cap failed')


async def send_cap_notice(user_id: int):
    """Fire the /number prompt to a user once per day, from any earning path.

    Uses the shared application reference set in bot.post_init(). No-op if the
    application is not available (e.g. unit tests).
    """
    import aiosqlite
    from datetime import timezone as _tz
    if APPLICATION_REF is None:
        return
    try:
        today = datetime.now(_tz.utc).strftime('%Y-%m-%d')
        key = f'cap_notice_{user_id}_{today}'
        async with aiosqlite.connect(points.DB_PATH) as d:
            async with d.execute('SELECT value FROM game_settings WHERE key=?', (key,)) as cur:
                if await cur.fetchone():
                    return
            await d.execute(
                'INSERT OR REPLACE INTO game_settings(key, value) VALUES(?,?)',
                (key, '1'),
            )
            await d.commit()
        await APPLICATION_REF.bot.send_message(
            user_id,
            '✅ شما 100 امتیاز امروز را جمع‌آوری کرده‌اید.\n'
            'محدودیت امتیاز برای شما فعال شد.\n\n'
            'جهت غیرفعال سازی محدودیت از طریق دستور /number حساب خود را تایید کنید.',
        )
    except Exception:
        logger.exception('send_cap_notice failed')


async def cap_notice_text() -> str:
    return (
        '✅ شما 100 امتیاز امروز را جمع‌آوری کرده‌اید.\n'
        'محدودیت امتیاز برای شما فعال شد.\n\n'
        'جهت غیرفعال سازی محدودیت از طریق دستور /number حساب خود را تایید کنید.'
    )


# ------------------------------------------------------ /number verification
async def handle_number_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from telegram import KeyboardButton, ReplyKeyboardMarkup
    contact_kb = ReplyKeyboardMarkup(
        [[KeyboardButton('تایید هویت حساب', request_contact=True)]],
        resize_keyboard=True, one_time_keyboard=True,
    )
    # Also arm the /number flow state so handle_contact only acts within a valid session.
    from utils import set_state
    set_state(update.effective_user.id, update.message.chat_id, 'number_wait_contact')
    await update.message.reply_text(
        f'{premium("💎")} جهت تایید اینکه شما ربات نیستید و رفع محدودیت ۱۰۰ ساعته اکانت خود روی دکمه زیر کلیک کنید و حساب خود را تایید کنید:',
        reply_markup=contact_kb,
    )


async def handle_number_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q.data or not q.data.startswith('num:'):
        await q.answer()
        return
    await q.answer()
    if q.data == 'num:share':
        from telegram import KeyboardButton, ReplyKeyboardMarkup
        contact_kb = ReplyKeyboardMarkup(
            [[KeyboardButton('تایید هویت حساب', request_contact=True)]],
            resize_keyboard=True, one_time_keyboard=True,
        )
        from utils import set_state
        set_state(q.from_user.id, q.message.chat_id, 'number_wait_contact')
        await q.message.reply_text(
            'لطفاً با دکمه زیر حساب خود را تایید کنید:',
            reply_markup=contact_kb,
        )


async def handle_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle shared contact -> forward to review channel, remove cap ONLY in a valid
    /number flow with the user's own contact. Never trust arbitrary contact forwards."""
    msg = update.message
    if not msg or not msg.contact or not msg.from_user:
        return
    uid = msg.from_user.id
    from utils import get_state, clear_state
    st = get_state(uid, msg.chat_id)
    if not st or st.get('state') != 'number_wait_contact':
        # No active /number flow -> ignore entirely (do NOT silently lift the cap).
        return
    contact = msg.contact
    if contact.user_id and contact.user_id != uid:
        await msg.reply_text('❌ لطفاً فقط شماره/حساب متعلق به خودتان را ارسال کنید.')
        return
    review_channel = await get_review_channel()
    from telegram import ReplyKeyboardRemove
    forward_ok = True
    if review_channel:
        try:
            uname = f'@{msg.from_user.username}' if msg.from_user.username else (msg.from_user.first_name or str(uid))
            await context.bot.forward_message(
                chat_id=review_channel,
                from_chat_id=msg.chat_id,
                message_id=msg.message_id,
            )
            await context.bot.send_message(
                review_channel,
                f'📱 حساب تایید شده توسط کاربر {uname} (ID: {uid})',
            )
        except Exception:
            logger.exception('forward contact to review channel failed')
            forward_ok = False
    if not forward_ok:
        await msg.reply_text(
            '⚠️ ارسال اطلاعات به کانال بررسی ناموفق بود. لطفاً بعداً دوباره تلاش کنید.',
            reply_markup=ReplyKeyboardRemove(),
        )
        return
    await remove_cap(uid)
    clear_state(uid, msg.chat_id)
    await msg.reply_text(
        '✅ حساب شما تایید شد.\nسقف محدودیت برای شما برداشته شد.',
        reply_markup=ReplyKeyboardRemove(),
    )
