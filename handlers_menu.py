"""Main menu (Reply Keyboard) and the six user-facing sections."""
import logging
from datetime import datetime

from telegram import (
    Update, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove, InlineKeyboardMarkup,
)
from telegram.ext import ContextTypes

import db
import points
from config import SUPER_ADMIN_ID

logger = logging.getLogger(__name__)

from utils import premium

BTN_CONTEST = 'وضعیت مسابقه'
BTN_ACCOUNT = 'حساب من'
BTN_MISSIONS = 'مأموریت‌ها'
BTN_BOOST = 'افزایش امتیاز'
BTN_HELP = 'راهنما'
BTN_SHOP = 'پشتیبانی'
BTN_BACK = 'بازگشت به منوی اصلی'

ALL_MENU_BUTTONS = {BTN_CONTEST, BTN_ACCOUNT, BTN_MISSIONS, BTN_BOOST, BTN_HELP, BTN_SHOP, BTN_BACK}

# Strip emojis if needed for robust matching
def _normalize(text):
    return ''.join(c for c in text if c.isalnum() or c.isspace() or c in 'آابپتثجچحخدذرزژسشصضطظعغفقکگلمنوهی').strip()

ALL_MENU_BUTTONS_NORM = {_normalize(b): b for b in ALL_MENU_BUTTONS}


def main_menu_kb() -> ReplyKeyboardMarkup:
    from utils import premium_button_kwargs
    def _btn(text, emoji, style):
        try:
            # PTB 22.0 supports api_kwargs for KeyboardButton
            kwargs = premium_button_kwargs(emoji, style)
            return KeyboardButton(text, **kwargs)
        except TypeError:
            return KeyboardButton(text)
    return ReplyKeyboardMarkup(
        [
            [_btn(BTN_CONTEST, '👑', 'primary'), _btn(BTN_ACCOUNT, '🙂', 'success')],
            [_btn(BTN_MISSIONS, '⭐️', 'primary'), _btn(BTN_BOOST, '💎', 'success')],
            [_btn(BTN_HELP, '⭐️', 'primary'), _btn(BTN_SHOP, '🙂', 'danger')],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


async def send_main_menu(update: Update, text: str = None):
    if text is None:
        text = f'{premium("🙂")} <b>منوی اصلی</b>\nاز دکمه‌های زیر یک بخش را انتخاب کنید.'
    msg = update.effective_message
    if msg:
        await msg.reply_text(text, parse_mode='HTML', reply_markup=main_menu_kb())


async def _build_top10_leaderboard(uid: int) -> str:
    """Build the exact TOP-10 leaderboard design with real DB data."""
    import aiosqlite
    from db import DB_PATH
    from utils import premium

    # Tie-break: highest points first, then earliest joined (stable).
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT p.user_id, p.total, u.username, u.first_name '
            'FROM user_points p LEFT JOIN all_users u ON u.user_id=p.user_id '
            'ORDER BY p.total DESC, p.user_id ASC LIMIT 10'
        ) as cur:
            top = await cur.fetchall()
        # Personal rank: number of users with strictly greater points (+1)
        async with db.execute(
            'SELECT total FROM user_points WHERE user_id=?', (uid,)
        ) as cur:
            row = await cur.fetchone()
        user_pts = int(row[0]) if row else 0
        async with db.execute(
            'SELECT COUNT(*) FROM user_points WHERE total > ?', (user_pts,)
        ) as cur:
            cnt = await cur.fetchone()
        my_rank = (int(cnt[0]) + 1) if cnt else 1

    medals = [premium('👑'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️'), premium('⭐️')]
    lines = [f"{premium('👑')} <b>TOP 10 USERS</b>", '━━━━━━━━━━━━━━', '']
    if not top:
        lines.append('هنوز کاربری امتیاز ندارد.')
    else:
        for i, (tu_id, total, uname, fname) in enumerate(top):
            display = f'@{uname}' if uname else (fname or f'کاربر {tu_id}')
            lines.append(f'{medals[i]} ┇ {display}')
            lines.append(f"┗ {premium('✨')} {int(total)} امتیاز")
            lines.append('')
    lines.append('━━━━━━━━━━━━━━')
    lines.append(f'{premium("👤")} <b>رتبه شما:</b> #{my_rank}')
    lines.append(f"{premium('💎')} <b>امتیاز:</b> {user_pts}")
    return '\n'.join(lines)


async def show_contest_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    text = await _build_top10_leaderboard(uid)
    await update.message.reply_text(text, parse_mode='HTML', reply_markup=main_menu_kb())


async def show_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    await points.ensure_user(u.id)
    balance = await points.get_balance(u.id)
    warnings = await points.get_warnings(u.id)
    
    # Get rank
    import aiosqlite
    from db import DB_PATH
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT COUNT(*) FROM user_points WHERE total > ?', (balance,)) as cur:
            row = await cur.fetchone()
            rank = (row[0] + 1) if row else 1
            
    text = (
        f'{premium("👤")} <b>حساب من</b>\n'
        '━━━━━━━━━━━━━━\n'
        f'📛 <b>نام شما:</b> {u.first_name or "-"}\n'
        f'🆔 <b>آیدی شما:</b> <code>{u.id}</code>\n'
        f'🔗 <b>یوزرنیم شما:</b> @{u.username if u.username else "-"}\n'
        f'{premium("👑")} <b>رتبه شما در مسابقه:</b> {rank}\n'
        f'{premium("⚠️")} <b>تعداد اخطار:</b> {warnings}\n'
        f'{premium("⭐️")} <b>تعداد امتیاز:</b> {balance}\n'
        '━━━━━━━━━━━━━━'
    )
    await update.message.reply_text(text, parse_mode='HTML', reply_markup=main_menu_kb())


async def show_missions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from handlers_missions import show_mission_card
    await show_mission_card(update, context)


async def show_increase_points(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    me = await context.bot.get_me()
    invite_link = f'https://t.me/{me.username}?start=ref_{uid}'
    
    text = (
        f'{premium("💎")} <b>افزایش امتیاز</b>\n'
        '━━━━━━━━━━━━━━\n'
        'برای افزایش امتیاز کافی است لینک زیر را برای دوستان خود بفرستید: بعد از ثبت نام آنها <b>۱۰ امتیاز</b> به شما داده می‌شود.\n\n'
        'در صورتی که کاربر دعوتی شما پرمیوم باشد <b>۱۵ امتیاز</b> و اگر کاربر پرمیوم دعوتی شما کانال را بوست کند <b>۵۰ امتیاز</b> هدیه می‌گیرید.\n\n'
        f'🔗 <b>لینک اختصاصی شما:</b>\n{invite_link}\n\n'
        f'{premium("💎")} درصورتی که خودتان نیز کانال را استارز تلگرام دونیت کنید <b>۴۰ امتیاز</b> می‌گیرید.\n'
        '━━━━━━━━━━━━━━'
    )
    await update.message.reply_text(text, parse_mode='HTML', reply_markup=main_menu_kb())


async def show_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        f'{premium("🙂")} <b>راهنمای جامع ربات پسرخوانده</b>\n\n'
        f'به ربات اختصاصی پسرخوانده خوش آمدید! {premium("✨")}\n'
        'اینجا می‌توانید در مسابقات شرکت کنید، امتیاز جمع کنید و فعالیت خود را در جدول کاربران دنبال کنید.\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'{premium("📱")} <b>معرفی بخش‌های منوی اصلی</b>\n\n'
        f'{premium("👑")} <b>وضعیت مسابقه</b>\n'
        'مشاهده جدول کلی کاربران بر اساس مجموع امتیازها و بررسی رتبه خودتان در میان کاربران.\n\n'
        f'{premium("👤")} <b>حساب من</b>\n'
        'مشاهده اطلاعات حساب، شناسه عددی، نام کاربری، رتبه، تعداد اخطارها و مجموع امتیازها.\n\n'
        f'{premium("⭐️")} <b>مأموریت‌ها</b>\n'
        'آشنایی با راه‌های کسب امتیاز؛ از جمله دعوت دوستان، بوست توسط کاربر دعوت‌شده، ثبت کامنت معتبر و فعالیت روزانه گروه.\n\n'
        f'{premium("💎")} <b>افزایش امتیاز</b>\n'
        'از این قسمت لینک دعوت اختصاصی خود را دریافت کنید و برای دوستانتان بفرستید.\n\n'
        f'{premium("⭐️")} <b>راهنما</b>\n'
        'همین صفحه! هر زمان برای استفاده از ربات به راهنمایی نیاز داشتید، این بخش را باز کنید.\n\n'
        f'{premium("🙂")} <b>پشتیبانی</b>\n'
        'برای گزارش مشکل یا دریافت راهنمایی از پشتیبانی انسانی، از طریق دکمه پشتیبانی در منوی ربات می‌توانید تیکت ثبت کنید.\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'{premium("🙂")} <b>چگونه امتیاز بگیریم؟</b>\n\n'
        f'{premium("👤")} دعوت کاربر عادی: <b>۱۰ امتیاز</b>\n'
        f'{premium("💎")} دعوت کاربر پریمیوم: <b>۱۵ امتیاز</b>\n'
        f'{premium("🔥")} بوست کانال توسط کاربر دعوت‌شده: <b>۵۰ امتیاز</b> برای دعوت‌کننده، در صورت ثبت رویداد توسط ربات\n'
        f'{premium("📱")} کامنت معتبر در گفت‌وگوی متصل به کانال: <b>۱ امتیاز</b>\n\n'
        f'{premium("👑")} <b>پاداش فعالیت روزانه گروه</b>\n'
        f'{premium("👑")} رتبه اول: ۱۵ امتیاز\n'
        f'{premium("⭐️")} رتبه دوم: ۱۲ امتیاز\n'
        f'{premium("⭐️")} رتبه سوم: ۱۰ امتیاز\n'
        f'{premium("⭐️")} رتبه چهارم: ۸ امتیاز\n'
        f'{premium("⭐️")} رتبه پنجم: ۶ امتیاز\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'{premium("🎁")} <b>روش شرکت در مسابقه</b>\n\n'
        '۱. پست مسابقه را در کانال باز کنید.\n'
        '۲. دکمه «پیوستن در مسابقه» را بزنید.\n'
        '۳. اگر عضویت اجباری فعال است، در تمام کانال‌های نمایش‌داده‌شده عضو شوید.\n'
        '۴. دکمه «عضو شدم» را انتخاب کنید تا عضویت شما بررسی شود.\n'
        '۵. پس از تأیید، دوباره دکمه «پیوستن در مسابقه» را بزنید.\n'
        '۶. با دکمه تعداد شرکت‌کنندگان می‌توانید تعداد ثبت‌نام‌شده‌ها را مشاهده کنید.\n\n'
        f'{premium("⚠️")} <b>توجه:</b> عضویت در کانال‌ها به‌تنهایی به معنی ثبت‌نام در مسابقه نیست؛ حتماً دکمه پیوستن در مسابقه را نیز انتخاب کنید.\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        '💬 <b>فعالیت گروه و کامنت</b>\n\n'
        'پیام‌های متنی گروه ممکن است برای جدول فعالیت روزانه ثبت شوند. پیام‌های تکراری یا برخی پیام‌های شبیه هرزنامه از شمارش کنار گذاشته می‌شوند.\n\n'
        'اگر کانال به گروه گفت‌وگو متصل باشد، کامنت متنی معتبر که در پاسخ به پست کانال ارسال شود می‌تواند امتیاز دریافت کند.\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'{premium("⚠️")} <b>عضویت اجباری و اخطارها</b>\n\n'
        'برای استفاده از ربات یا ثبت دعوت، ممکن است عضویت در کانال‌های مشخص‌شده الزامی باشد. پس از عضویت در همه کانال‌ها، دکمه «عضو شدم» را بزنید.\n\n'
        'ترک کانال‌های عضویت اجباری می‌تواند باعث مسدود شدن حساب و کسر پاداش دعوت از دعوت‌کننده شود. در صورت ثبت تخلف زیرمجموعه، برای دعوت‌کننده اخطار ثبت می‌شود و رسیدن به سه اخطار ممکن است باعث مسدودیت شود.\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'{premium("❓")} <b>پرسش‌های پرتکرار</b>\n\n'
        '<b>چرا امتیاز دعوت را نگرفتم؟</b>\n'
        'دوستتان باید از لینک اختصاصی شما وارد ربات شود، قبلاً معرف دیگری نداشته باشد و عضویت اجباری را کامل کند.\n\n'
        '<b>چرا بعد از عضویت، ربات هنوز عضویت را تأیید نمی‌کند؟</b>\n'
        'عضویت در تمام کانال‌ها را بررسی کنید و دوباره دکمه «عضو شدم» را بزنید. اگر مشکل ادامه داشت، به پشتیبانی پیام دهید.\n\n'
        '<b>چرا در مسابقه ثبت‌نام نشدم؟</b>\n'
        'پس از تکمیل عضویت اجباری، دکمه «پیوستن در مسابقه» را در پست مسابقه انتخاب کنید و پیام تأیید را بررسی کنید.\n\n'
        '<b>چرا امتیاز کامنت یا فعالیت گروه ثبت نشده؟</b>\n'
        'ممکن است پیام تکراری یا نامعتبر تشخیص داده شده باشد یا ربات پیام را دریافت نکرده باشد. برای بررسی بیشتر با پشتیبانی تماس بگیرید.\n\n'
        '<b>چطور با پشتیبانی ارتباط بگیرم؟</b>\n'
        'از طریق دکمه پشتیبانی در منوی ربات می‌توانید تیکت ثبت کنید و مشکل خود را با شناسه عددی و توضیحات ارسال کنید.\n\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'{premium("📱")} <b>دستورات کاربردی</b>\n'
        '/start — شروع ربات و نمایش منوی اصلی\n'
        '/leaderboard — جدول کلی امتیاز کاربران\n'
        'آمار مسابقه — جدول فعالیت روزانه گروه\n\n'
        f'{premium("✨")} از همراهی شما سپاسگزاریم. موفق باشید! {premium("🙂")}'
    )
    await update.message.reply_text(text, parse_mode='HTML', reply_markup=main_menu_kb())


async def show_shop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from handlers_support import show_support_screen
    await show_support_screen(update, context)


async def handle_menu_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Route reply-keyboard buttons. Must be registered before other message handlers.

    The reply keyboard belongs to the private chat menu; in groups the bot must
    stay silent (except the stats/leaderboard commands and AI mentions handled
    elsewhere). So we ignore group/supergroup chats here.
    """
    msg = update.message
    if not msg or not msg.text:
        return
    chat = update.effective_chat
    if chat is None or chat.type != 'private':
        return
    text = msg.text.strip()
    
    # Try exact match first
    matched = text if text in ALL_MENU_BUTTONS else None
    
    # Try normalized match (handles emoji variations)
    if not matched:
        norm = _normalize(text)
        if norm in ALL_MENU_BUTTONS_NORM:
            matched = ALL_MENU_BUTTONS_NORM[norm]
    
    if not matched:
        return
    text = matched
    
    try:
        if text == BTN_CONTEST:
            await show_contest_status(update, context)
        elif text == BTN_ACCOUNT:
            await show_account(update, context)
        elif text == BTN_MISSIONS:
            await show_missions(update, context)
        elif text == BTN_BOOST:
            await show_increase_points(update, context)
        elif text == BTN_HELP:
            await show_help(update, context)
        elif text == BTN_SHOP:
            await show_shop(update, context)
        elif text == BTN_BACK:
            await send_main_menu(update)
    except Exception as e:
        logger.exception(f'Error handling menu button {text}: {e}')
        try:
            await msg.reply_text(f'⚠️ خطا در پردازش: {e}')
        except Exception:
            pass
