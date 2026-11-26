import logging
import random
import string
import aiosqlite
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

import db
from config import SUPER_ADMIN_ID
from utils import set_state, get_state, clear_state, premium

logger = logging.getLogger(__name__)

# Single source of truth for support contact (group + ticket flow).
SUPPORT_GROUP = '@PesarkhandeGroup'
SUPPORT_HANDLE = '@MafiosoSupport'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS support_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    user_id INTEGER,
    username TEXT,
    first_name TEXT,
    content TEXT,
    media_file_id TEXT,
    media_type TEXT,
    status TEXT DEFAULT 'pending',
    reply TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    answered_at TIMESTAMP
);
'''


async def ensure_support_schema():
    async with aiosqlite.connect(db.DB_PATH) as d:
        await d.executescript(SCHEMA)
        await d.commit()


def _gen_code():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))


async def _unique_code():
    while True:
        code = _gen_code()
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute('SELECT 1 FROM support_tickets WHERE code=?', (code,)) as cur:
                if not await cur.fetchone():
                    return code


async def _create_ticket(user_id, username, first_name, content, media_file_id, media_type):
    code = await _unique_code()
    async with aiosqlite.connect(db.DB_PATH) as d:
        await d.execute(
            'INSERT INTO support_tickets(code, user_id, username, first_name, content, media_file_id, media_type) VALUES(?,?,?,?,?,?,?)',
            (code, user_id, username, first_name, content, media_file_id, media_type),
        )
        await d.commit()
    return code


async def _list_pending():
    async with aiosqlite.connect(db.DB_PATH) as d:
        async with d.execute("SELECT code, user_id, username, first_name, content, media_file_id, media_type, created_at FROM support_tickets WHERE status='pending' ORDER BY id") as cur:
            return await cur.fetchall()


async def _get_ticket(code):
    async with aiosqlite.connect(db.DB_PATH) as d:
        async with d.execute('SELECT * FROM support_tickets WHERE code=?', (code,)) as cur:
            return await cur.fetchone()


async def _mark_answered(code, reply_text):
    async with aiosqlite.connect(db.DB_PATH) as d:
        await d.execute("UPDATE support_tickets SET status='answered', reply=?, answered_at=CURRENT_TIMESTAMP WHERE code=?", (reply_text, code))
        await d.commit()


def support_entry_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('❓ جوابم رو پیدا نکردم', callback_data='support:new', api_kwargs={'style': 'danger'})],
    ])


async def show_support_screen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        '👋 سلام!\n'
        'جهت ادامه برقراری ارتباط با پشتیبانی ابتدا اطمینان حاصل کنید که پاسخ سوال شما وجود ندارد؛\n\n'
        '🎫 برای ارسال تیکت جدید دکمه زیر را بزنید. پاسخ مدیران مستقیماً در همین چت خصوصی برای شما ارسال می‌شود.\n\n'
        f'📢 گروه اطلاع‌رسانی: {SUPPORT_GROUP}\n'
        f'☎️ پشتیبانی: {SUPPORT_HANDLE}'
    )
    await update.message.reply_text(text, reply_markup=support_entry_kb())


async def _require_support_perm(uid: int) -> bool:
    if uid == SUPER_ADMIN_ID:
        return True
    if not await db.is_admin(uid):
        return False
    perms = await db.get_admin_permissions(uid)
    if perms == 'all':
        return True
    return 'support' in (perms or '').split(',')


async def handle_support_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts = q.data.split(':')
    action = parts[1] if len(parts) > 1 else ''

    if action == 'new':
        await q.answer()
        set_state(q.from_user.id, q.message.chat_id, 'support_wait_content')
        await q.edit_message_text('پیام - عکس - ویدیو و محتوای خود را همینجا جهت برقراری ارتباط با پشتیبانی بفرستید:')
        return

    if action == 'admin_list':
        if not await _require_support_perm(q.from_user.id):
            await q.answer('دسترسی پشتیبانی ندارید.', show_alert=True)
            return
        await q.answer()
        tickets = await _list_pending()
        if not tickets:
            await q.edit_message_text('هیچ تیکت در انتظاری وجود ندارد.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings', api_kwargs={'style': 'danger'})]]))
            return
        rows = []
        for t in tickets:
            code = t[0]
            rows.append([InlineKeyboardButton(f'🎫 {code}', callback_data=f'support:admin_view:{code}', api_kwargs={'style': 'primary'})])
        rows.append([InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings', api_kwargs={'style': 'danger'})])
        await q.edit_message_text(f'تیکت‌های در انتظار پاسخ ({len(tickets)}):', reply_markup=InlineKeyboardMarkup(rows))
        return

    if action == 'admin_view':
        if not await _require_support_perm(q.from_user.id):
            await q.answer('دسترسی پشتیبانی ندارید.', show_alert=True)
            return
        await q.answer()
        code = parts[2]
        t = await _get_ticket(code)
        if not t or t[8] != 'pending':
            await q.answer('تیکت یافت نشد یا قبلاً پاسخ داده شده.', show_alert=True)
            return
        import html as _html
        uname = f'@{t[3]}' if t[3] else '-'
        safe_name = _html.escape(t[4] or '-')
        safe_uname = _html.escape(uname)
        safe_content = _html.escape(t[5] or '(بدون متن)')
        text = (
            '🎫 <b>جزئیات تیکت</b>\n\n'
            f'{premium("👤")} <b>نام کاربر:</b> {safe_name}\n'
            f'ℹ️ <b>یوزرنیم کاربر:</b> {safe_uname}\n'
            f'🆔 <b>آیدی عددی:</b> <code>{t[2]}</code>\n\n'
            f'💬 <b>پیام شخص:</b>\n{safe_content}\n\n'
            f'🔖 <b>کد پیگیری:</b> <code>{code}</code>\n\n'
            f'{premium("📱")} پاسخ خود را وارد کنید:'
        )
        kb = InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت به لیست', callback_data='support:admin_list', api_kwargs={'style': 'danger'})]])
        try:
            await q.edit_message_text(text, parse_mode='HTML', reply_markup=kb)
        except Exception:
            # Fallback to plain text if HTML rendering fails.
            plain = (
                '🎫 جزئیات تیکت\n\n'
                f'{premium("👤")} نام کاربر: {t[4] or "-"}\n'
                f'ℹ️ یوزرنیم: {uname}\n'
                f'🆔 {t[2]}\n\n'
                f'💬 پیام شخص:\n{t[5] or "(بدون متن)"}\n\n'
                f'🔖 کد پیگیری: {code}\n\n'
                '✍️ پاسخ خود را وارد کنید:'
            )
            await q.edit_message_text(plain, reply_markup=kb)
        if t[6] and t[7]:
            try:
                if t[7] == 'photo':
                    await context.bot.send_photo(q.message.chat_id, photo=t[6], caption=f'📎 محتوای تیکت {code}')
                elif t[7] == 'video':
                    await context.bot.send_video(q.message.chat_id, video=t[6], caption=f'📎 محتوای تیکت {code}')
                else:
                    await context.bot.send_document(q.message.chat_id, document=t[6], caption=f'📎 محتوای تیکت {code}')
            except Exception:
                pass
        set_state(q.from_user.id, q.message.chat_id, 'support_admin_reply', code=code)
        return


async def handle_support_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    uid, chat_id = update.effective_user.id, update.message.chat_id
    st = get_state(uid, chat_id)
    if not st:
        return
    state = st.get('state')

    if state == 'support_wait_content':
        msg = update.message
        content = msg.text or msg.caption or ''
        media_file_id, media_type = None, None
        if msg.photo:
            media_file_id = msg.photo[-1].file_id
            media_type = 'photo'
        elif msg.video:
            media_file_id = msg.video.file_id
            media_type = 'video'
        elif msg.animation:
            media_file_id = msg.animation.file_id
            media_type = 'video'
        elif msg.document:
            media_file_id = msg.document.file_id
            media_type = 'document'
        elif msg.text:
            media_type = 'text'
        if not content and not media_file_id:
            await msg.reply_text('لطفا پیام، عکس، ویدیو یا محتوای خود را ارسال کنید.')
            return
        code = await _create_ticket(uid, update.effective_user.username or '', update.effective_user.first_name or '', content, media_file_id, media_type)
        clear_state(uid, chat_id)
        await msg.reply_text(
            '✅ محتوای شما برای پشتیبانی ارسال شد ، طی ساعات آتی پاسخ شما همینجا نمایش داده می‌شود.\n\n'
            f'کد پیگیری شما: {code}'
        )
        return

    if state == 'support_admin_reply':
        if not await _require_support_perm(uid):
            clear_state(uid, chat_id)
            return
        code = st['code']
        t = await _get_ticket(code)
        if not t or t[8] != 'pending':
            await update.message.reply_text('تیکت یافت نشد یا قبلاً پاسخ داده شده.')
            clear_state(uid, chat_id)
            return
        reply_text = update.message.text or update.message.caption or ''
        if not reply_text:
            await update.message.reply_text('لطفا پاسخ را به صورت متن ارسال کنید.')
            return
        user_text = (
            '✅ پاسخ شما توسط پشتیبانی داده شد.\n\n'
            f'🎫 کد پیگیری: {code}\n\n'
            f'پیام شما:\n{t[5] or "(بدون متن)"}\n\n'
            f'پاسخ پشتیبانی:\n{reply_text}'
        )
        # Deliver FIRST; only mark answered if delivery succeeded. Otherwise ticket
        # must remain pending so admin can retry.
        delivered = True
        try:
            await context.bot.send_message(t[2], user_text)
        except Exception:
            logger = __import__('logging').getLogger(__name__)
            logger.exception('Failed to deliver support reply to user')
            delivered = False
        if not delivered:
            await update.message.reply_text(
                '⚠️ ارسال پاسخ به کاربر ناموفق بود. تیکت همچنان در انتظار باقی می‌ماند. لطفاً دوباره تلاش کنید.'
            )
            return
        await _mark_answered(code, reply_text)
        clear_state(uid, chat_id)
        await update.message.reply_text('✅ پاسخ تایید شد و به کاربر ارسال شد.')
        try:
            tickets = await _list_pending()
            rows = [[InlineKeyboardButton(f'🎫 {x[0]}', callback_data=f'support:admin_view:{x[0]}', api_kwargs={'style': 'primary'})] for x in tickets]
            rows.append([InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings', api_kwargs={'style': 'danger'})])
            await context.bot.send_message(chat_id, f'لیست تیکت‌های در انتظار ({len(tickets)}):', reply_markup=InlineKeyboardMarkup(rows))
        except Exception:
            pass
        return
