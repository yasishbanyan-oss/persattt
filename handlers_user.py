import asyncio
import aiosqlite
from telegram import Update
from telegram.ext import ContextTypes
from telegram.error import BadRequest, Forbidden

import db
import points
from config import SUPER_ADMIN_ID
from keyboards import boost_contest_select_kb, boost_confirm_kb, join_channel_kb, force_join_channels_kb, ad_list_channels_kb, user_manage_kb, unban_kb
from utils import set_state, get_state, clear_state, premium

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Entry point. Enforces strict flow: force-join → photo → /verify → menu.

    Uses DB-persisted flow state so restarts don't lose progress.
    Referral links still work: the referral is registered after force-join.
    """
    from handlers_menu import send_main_menu
    from utils import premium
    from utils import premium as _prem
    await db.add_admin(SUPER_ADMIN_ID)
    user = update.effective_user
    chat_id = update.message.chat_id
    await db.save_user(user.id, user.username, user.first_name)
    await points.ensure_user(user.id)
    args = context.args or []

    is_admin_user = (user.id == SUPER_ADMIN_ID) or await db.is_admin(user.id)

    # 1) Force-join gate (always first, even for referral).
    if not is_admin_user and not await _is_joined_force_channels(context, user.id):
        ad_lists = await db.list_ad_lists()
        channels = await db.list_force_join()
        await db.set_flow_state(user.id, 'await_join')
        # Persist referral args so the join-callback can complete the referral.
        if args and args[0].startswith('ref_'):
            try:
                parts = args[0].split('_')
                contest_id = int(parts[1]) if len(parts) == 3 else None
                referrer_id = int(parts[-1])
                set_state(user.id, chat_id, 'wait_force_join_ref',
                          contest_id=contest_id, referrer_id=referrer_id)
            except Exception:
                pass
        elif args and args[0].startswith('boost_'):
            set_state(user.id, chat_id, 'wait_force_join_start')
        else:
            set_state(user.id, chat_id, 'wait_force_join_start')
        text = (
            f'{premium("🔒")} <b>قبل از شروع، یک مرحله کوچیک مونده!</b>\n\n'
            'برای استفاده از امکانات ربات، ابتدا باید عضو کانال‌های زیر بشی.\n\n'
            f'بعد از عضویت روی دکمه «عضو شدم» بزن تا بررسی کنیم. {premium("✨")}'
        )
        kb = ad_list_channels_kb(ad_lists) if ad_lists else force_join_channels_kb(channels)
        await update.message.reply_text(
            text, parse_mode='HTML',
            reply_markup=kb,
        )
        return

    # If user already joined channels (or is admin), continue. Complete pending referral.
    if args and args[0].startswith('ref_'):
        await _handle_referral_start(update, context, args[0])
        return

    # 2) Verification gate (only for non-admin).
    try:
        import verification
        review_channel = await verification.get_review_channel()
        if review_channel and not is_admin_user:
            if await db.is_user_verified(user.id):
                await db.clear_flow_state(user.id)
            else:
                # Branch based on current DB flow state.
                flow = await db.get_flow_state(user.id)
                if flow == 'await_verify_cmd':
                    # Photo already submitted; ask for /verify
                    await update.message.reply_text(
                        f'{premium("⚡️")} <b>عکس دریافت شد!</b>\n\n'
                        'برای ادامه، حساب خودت رو با ارسال دستور زیر تأیید کن:\n\n'
                        '<code>/verify</code>\n\n'
                        f'بعد از تأیید موفق، تمام امکانات ربات برات فعال می‌شه. {premium("💎")}',
                        parse_mode='HTML',
                    )
                    return
                # Default: ask for photo
                set_state(user.id, chat_id, 'wait_game_photo')
                await db.set_flow_state(user.id, 'await_photo')
                await update.message.reply_text(
                    f'✅ <b>عضویت شما تایید شد.</b>\n\n'
                    f'💎 لطفا وارد بازی بشید و از پروفایل خودتون اسکرین شات بگیرید و همینجا ارسال کنید؛\n\n'
                    'این عملیات جهت اثبات اینکه فیک نیستید انجام می‌شود. ابتدا هوش مصنوعی ربات بررسی اولیه می‌کند و سپس تیم بررسی، نتیجه نهایی را تایید یا رد می‌کند.',
                    parse_mode='HTML',
                )
                return
    except Exception:
        import logging
        logging.getLogger(__name__).exception('start verification step failed')

    # 3) All gates passed — show menu.
    welcome = (
        f'{premium("🙂")} <b>به ربات اختصاصی پسرخوانده خوش آمدید.</b>\n'
        f'{user.first_name} عزیز {premium("✨")}\n\n'
        'از دکمه‌های زیر یک بخش را انتخاب کنید:'
    )
    await send_main_menu(update, welcome)

async def _handle_referral_start(update: Update, context: ContextTypes.DEFAULT_TYPE, payload: str):
    try:
        parts = payload.split('_')
        if len(parts) == 3:
            contest_id = int(parts[1])
            referrer_id = int(parts[2])
        else:
            contest_id = None
            referrer_id = int(parts[1])
    except Exception:
        await update.message.reply_text('لینک نامعتبر است.')
        return
    uid = update.effective_user.id
    if uid == referrer_id:
        await update.message.reply_text('نمی‌توانید خودتان را دعوت کنید.')
        return
    if contest_id:
        c = await db.get_contest(contest_id)
        if not c or c[12] != 'active':
            await update.message.reply_text('این مسابقه به پایان رسیده است.')
            return
    if not await _is_joined_force_channels(context, uid):
        channels = await db.list_force_join()
        set_state(uid, update.message.chat_id, 'wait_force_join_ref', contest_id=contest_id, referrer_id=referrer_id)
        await update.message.reply_text(
            'برای ثبت شدن رفرال برای دوست خود و فعال سازی ربات ابتدا در کانال های زیر عضو شوید:',
            reply_markup=force_join_channels_kb(channels)
        )
        return
    await _register_referral(update, context, contest_id, referrer_id)

async def _register_referral(update: Update, context: ContextTypes.DEFAULT_TYPE, contest_id, referrer_id):
    uid = update.effective_user.id
    if contest_id:
        c = await db.get_contest(contest_id)
        if c:
            await db.join_contest(contest_id, uid, update.effective_user.username or '', update.effective_user.first_name or '')
            ok = await db.add_referral(contest_id, referrer_id, uid, update.effective_user.first_name)
    else:
        ok = True
        c = None

    if ok:
        await points.ensure_user(uid)
        attached = await points.set_referrer(uid, referrer_id)
        if not attached:
            msg = 'شما قبلا توسط این کاربر دعوت شده‌اید.'
            if update.message:
                await update.message.reply_text(msg)
            elif update.callback_query:
                await update.callback_query.message.reply_text(msg)
            return
        
        is_premium = update.effective_user.is_premium
        amount = 15 if is_premium else 10
        reason = 'referral_premium' if is_premium else 'referral'
        await points.add_points(
            referrer_id, amount, reason,
            activity_type='referral', event_key=f'referral:{uid}', related_id=uid,
        )
        
        if c:
            ch = await db.get_channel(c[2])
            link_text = f'\n🧲 <b>لینک مسابقه:</b>\nhttps://t.me/{ch[2]}/{c[14]}' if ch else ''
            msg_text = f'✅ <b>رفرال شما با موفقیت ثبت شد.</b>{link_text}'
            n = await db.count_referrals(contest_id, referrer_id)
        else:
            msg_text = '✅ <b>دعوت شما با موفقیت ثبت شد.</b>'
            import aiosqlite
            async with aiosqlite.connect(db.DB_PATH) as d:
                async with d.execute('SELECT COUNT(*) FROM user_profiles WHERE referrer_id=?', (referrer_id,)) as cur:
                    n = (await cur.fetchone())[0]
            
        if update.message:
            await update.message.reply_text(msg_text, parse_mode='HTML')
        elif update.callback_query:
            await update.callback_query.message.reply_text(msg_text, parse_mode='HTML')
            
        try:
            await context.bot.send_message(
                referrer_id,
                f'{premium("📊")} <b>تبریک!</b>\nکاربر <b>{update.effective_user.first_name}</b> با لینک دعوت شما به ربات پیوست.\n'
                f'{premium("📊")} <b>تعداد اعضای دعوت شده توسط شما:</b> <b>{n}</b>',
                parse_mode='HTML'
            )
        except Exception:
            pass
    else:
        msg = 'شما قبلا توسط این کاربر دعوت شده‌اید.'
        if update.message:
            await update.message.reply_text(msg)
        elif update.callback_query:
            await update.callback_query.message.reply_text(msg)

async def _is_joined_force_channels(context, user_id) -> bool:
    """Return True if the user is a real member of ALL required channels.

    If ad_lists exist, the user must be a member of at least one channel from
    EACH ad list (grouped membership). Otherwise, fall back to the flat
    force_join table.
    """
    ad_lists = await db.list_ad_lists()
    if ad_lists:
        # Group channels by list name; user must join >=1 channel per list.
        from collections import defaultdict
        groups = defaultdict(list)
        for _, name, ch_id, _ in ad_lists:
            groups[name].append(ch_id)
        for name, ch_ids in groups.items():
            joined_any = False
            for ch_id in ch_ids:
                try:
                    member = await context.bot.get_chat_member(ch_id, user_id)
                except Exception:
                    continue
                status = getattr(member, 'status', None)
                if status in ('left', 'kicked'):
                    continue
                if status == 'restricted' and not getattr(member, 'is_member', False):
                    continue
                joined_any = True
                break
            if not joined_any:
                return False
        return True
    channels = await db.list_force_join()
    if not channels:
        return True
    for ch_id, _, _ in channels:
        try:
            member = await context.bot.get_chat_member(ch_id, user_id)
        except Exception:
            return False
        status = getattr(member, 'status', None)
        if status in ('left', 'kicked'):
            return False
        if status == 'restricted':
            if not getattr(member, 'is_member', False):
                return False
    return True

async def _check_force_join(update: Update, context: ContextTypes.DEFAULT_TYPE, is_ref=False) -> bool:
    channels = await db.list_force_join()
    if not channels:
        return True
    if await _is_joined_force_channels(context, update.effective_user.id):
        return True
    
    # Set state for normal start if not already in a referral state
    if not is_ref:
        set_state(update.effective_user.id, update.message.chat_id, 'wait_force_join_start')
        
    await update.message.reply_text(
        'لطفا ابتدا در کانال های زیر عضو شوید و سپس دکمه عضو شدم را بزنید:',
        reply_markup=force_join_channels_kb(channels)
    )
    return False

DEFAULT_FORCE_JOIN = [
    {'username': 'PesarkhandeGroup', 'title': 'گروه پسرخوانده'},
    {'username': 'IR_Mafioso', 'title': 'کانال IR Mafioso'},
    {'username': 'DarktorMafioso', 'title': 'کانال Darktor Mafioso'},
]


async def seed_default_force_join(context) -> None:
    """Ensure the three required public channels exist in force_join exactly once.

    The fourth (Mafioso TV) is intentionally left for admin configuration to avoid
    fabricating an identifier. Uses chat_id uniqueness to prevent duplicates.
    """
    try:
        for spec in DEFAULT_FORCE_JOIN:
            uname = spec['username']
            try:
                chat = await context.bot.get_chat(f'@{uname}')
            except Exception:
                # Skip seeding entries we can't resolve (bot not in channel, or channel
                # renamed). Admin can still add manually.
                continue
            try:
                link_obj = await context.bot.create_chat_invite_link(chat.id, name='ForceJoin')
                invite_link = link_obj.invite_link
            except Exception:
                invite_link = f'https://t.me/{uname}'
            await db.add_force_join(chat.id, chat.title or spec['title'], invite_link)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('seed_default_force_join failed')


async def handle_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    req = update.chat_join_request
    if not req:
        return
    try:
        await context.bot.approve_chat_join_request(req.chat.id, req.from_user.id)
    except Exception:
        pass

async def handle_force_join_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data == 'check_join':
        uid = q.from_user.id
        chat_id = q.message.chat_id
        st = get_state(uid, chat_id)
        if not await _is_joined_force_channels(context, uid):
            await q.answer('شما هنوز در همه کانال‌ها عضو نشده‌اید!', show_alert=True)
            return
        try:
            await q.message.delete()
        except Exception:
            pass
        # Referral completion path
        if st and st.get('state') == 'wait_force_join_ref':
            clear_state(uid, chat_id)
            await db.set_flow_state(uid, 'await_verify')
            await _register_referral(update, context, st.get('contest_id'), st.get('referrer_id'))
            return
        # Normal start flow — advance to verification step
        clear_state(uid, chat_id)
        try:
            import verification
            review_channel = await verification.get_review_channel()
            is_admin_user = (uid == SUPER_ADMIN_ID) or await db.is_admin(uid)
            if review_channel and not is_admin_user and not await db.is_user_verified(uid):
                set_state(uid, chat_id, 'wait_game_photo')
                await db.set_flow_state(uid, 'await_photo')
                await q.message.reply_text(
                    f'✅ <b>عضویت شما تایید شد.</b>\n\n'
                    f'💎 لطفا وارد بازی بشید و از پروفایل خودتون اسکرین شات بگیرید و همینجا ارسال کنید؛\n\n'
                    'این عملیات جهت اثبات اینکه فیک نیستید انجام می‌شود. ابتدا هوش مصنوعی ربات بررسی اولیه می‌کند و سپس تیم بررسی، نتیجه نهایی را تایید یا رد می‌کند.',
                    parse_mode='HTML',
                )
                return
        except Exception:
            import logging
            logging.getLogger(__name__).exception('force-join post-check failed')
        from handlers_menu import send_main_menu
        await send_main_menu(update)

async def handle_join_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts = q.data.split(':')
    action = parts[1]
    contest_id = int(parts[2])
    c = await db.get_contest(contest_id)
    if not c:
        await q.answer('مسابقه یافت نشد.', show_alert=True)
        return
    if c[12] != 'active':
        await q.answer('این مسابقه به پایان رسید.', show_alert=True)
        return

    if action == 'count':
        n = await db.count_participants(contest_id)
        await q.answer(f'تعداد شرکت‌کنندگان: {n}', show_alert=True)
        return

    if action == 'join':
        if not await _is_joined_force_channels(context, q.from_user.id):
            await q.answer('ابتدا عضو کانال های مشخص شده شوید.', show_alert=True)
            return
        u = q.from_user
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute('SELECT 1 FROM participants WHERE contest_id=? AND user_id=?', (contest_id, u.id)) as cur:
                is_p = await cur.fetchone()
        if is_p:
            await q.answer('شما قبلا به مسابقه پیوستید.', show_alert=True)
            return
        ok = await db.join_contest(contest_id, u.id, u.username or '', u.first_name or '')
        if ok:
            n = await db.count_participants(contest_id)
            me = await context.bot.get_me()
            channels = await db.get_contest_channels(contest_id)
            if not channels:
                try:
                    await q.edit_message_reply_markup(reply_markup=join_channel_kb(contest_id, n, me.username))
                except BadRequest:
                    pass
            else:
                for ch_pk, msg_id in channels:
                    if not msg_id:
                        continue
                    ch = await db.get_channel(ch_pk)
                    if not ch:
                        continue
                    try:
                        await context.bot.edit_message_reply_markup(ch[1], msg_id, reply_markup=join_channel_kb(contest_id, n, me.username))
                    except Exception:
                        pass
            await q.answer('شما به مسابقه پیوستید ✅', show_alert=True)
        else:
            await q.answer('شما قبلا به مسابقه پیوستید.', show_alert=True)
        return

    if action == 'boost_select':
        await q.answer()
        existing = await db.get_referral_link(contest_id, q.from_user.id)
        if existing:
            invite_link, name = existing
            n = await db.count_referrals(contest_id, q.from_user.id)
            try:
                await context.bot.send_message(
                    q.from_user.id,
                    f'لینک شما:\n{invite_link}\n\nبا این لینک هر عضوی دعوت کنید شانس پیروزی شما افزایش داده می‌شود.\n\nتعداد فعلی دعوت شده های شما: {n}'
                )
            except Forbidden:
                await q.answer('ابتدا ربات را استارت کنید.', show_alert=True)
            return
        try:
            await context.bot.send_message(
                q.from_user.id,
                'مسابقه حساس پسرخوانده! 🔥\nبا دعوت کردن دوستان خود به کانال ما شانس پیروزی خود را افزایش دهید.\nآیا این عملیات را انجام می‌دهید؟',
                reply_markup=boost_confirm_kb(contest_id),
            )
        except Forbidden:
            await q.answer('ابتدا ربات را استارت کنید.', show_alert=True)
        return

    if action == 'boost_yes':
        existing = await db.get_referral_link(contest_id, q.from_user.id)
        if existing:
            invite_link, name = existing
            n = await db.count_referrals(contest_id, q.from_user.id)
            await context.bot.send_message(
                q.from_user.id,
                f'لینک شما:\n{invite_link}\n\nبا این لینک هر عضوی دعوت کنید شانس پیروزی شما افزایش داده می‌شود.\n\nتعداد فعلی دعوت شده های شما: {n}'
            )
            return
        set_state(q.from_user.id, q.message.chat_id, 'boost_wait_name', contest_id=contest_id)
        try:
            await context.bot.send_message(q.from_user.id, 'یک نام ارسال کنید:')
        except Exception:
            pass
        return

    if action == 'boost_no':
        await context.bot.send_message(q.from_user.id, 'عملیات لغو شد.')
        return

async def handle_join_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    uid, chat_id = update.effective_user.id, update.message.chat_id
    st = get_state(uid, chat_id)
    if not st or st['state'] != 'boost_wait_name':
        return
    name = (update.message.text or '').strip()
    if not name:
        await update.message.reply_text('نام نامعتبر.')
        return
    contest_id = st['contest_id']
    c = await db.get_contest(contest_id)
    if not c:
        await update.message.reply_text('مسابقه یافت نشد.')
        clear_state(uid, chat_id)
        return
    me = await context.bot.get_me()
    invite_link = f'https://t.me/{me.username}?start=ref_{contest_id}_{uid}'
    await db.set_referral_link(contest_id, uid, name, invite_link)
    n = await db.count_referrals(contest_id, uid)
    await update.message.reply_text(
        f'لینک شما:\n{invite_link}\n\nنام ثبت شده: {name}\n\nبا این لینک هر عضوی دعوت کنید شانس پیروزی شما افزایش داده می‌شود.\n\nتعداد فعلی دعوت شده های شما: {n}'
    )
    clear_state(uid, chat_id)

async def handle_chat_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cm = update.chat_member
    if not cm:
        return
    if cm.old_chat_member.status in ('member', 'administrator') and cm.new_chat_member.status in ('left', 'kicked'):
        user = cm.new_chat_member.user
        channels = await db.list_force_join()
        is_force = any(ch[0] == cm.chat.id for ch in channels)
        if not is_force:
            return
        
        if user.id == SUPER_ADMIN_ID or await db.is_admin(user.id):
            return  # Don't ban admins
            
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute('SELECT contest_id, referrer_id FROM referrals WHERE referred_id=?', (user.id,)) as cur:
                refs = await cur.fetchall()
            
            if not refs:
                async with d.execute('SELECT referrer_id FROM user_profiles WHERE user_id=?', (user.id,)) as cur:
                    row = await cur.fetchone()
                    if row and row[0]:
                        refs = [(None, row[0])]
                        
        if not refs:
            await db.ban_user_global(user.id, 'لف دادن از کانال های عضویت اجباری')
            try:
                await context.bot.send_message(
                    user.id,
                    f'❌ <b>کاربر {user.first_name}</b> شما به دلیل لف دادن از کانال های عضویت اجباری از ربات مسدود شدید.',
                    parse_mode='HTML'
                )
            except Exception:
                pass
            return
            
        await db.ban_user_global(user.id, 'لف دادن از کانال های عضویت اجباری')
        try:
            await context.bot.send_message(
                user.id,
                f'❌ <b>کاربر {user.first_name}</b> شما به دلیل لف دادن از کانال های عضویت اجباری از ربات مسدود شدید و امتیاز از دعوت کننده شما کسر شد.',
                parse_mode='HTML'
            )
        except Exception:
            pass
        for contest_id, referrer_id in refs:
            if contest_id:
                await db.remove_referral(contest_id, user.id)
            warns = await points.add_warning(referrer_id)
            # Check how many points to deduct (premium = 15, normal = 10)
            reason = 'referral_premium' if user.is_premium else 'referral'
            amount_to_deduct = 15 if user.is_premium else 10
            await points.add_points(referrer_id, -amount_to_deduct, 'referral_revoked', event_key=f'revoke:{user.id}:{contest_id}')
            n = await points.get_balance(referrer_id)
            if warns >= 3:
                await db.ban_user_global(referrer_id, 'تکمیل شدن اخطار ها بدلیل زیرمجموعه تقلبی')
                await db.ban_user(referrer_id)
                try:
                    await context.bot.send_message(
                        referrer_id,
                        f'❌ <b>بازیکن عزیز!</b>\nشما به دلیل تکمیل شدن اخطار ها بدلیل زیرمجموعه تقلبی از ربات مسدود شدید.',
                        parse_mode='HTML'
                    )
                except Exception:
                    pass
            else:
                try:
                    await context.bot.send_message(
                        referrer_id,
                        f'{premium("🚨")} <b>بازیکن عزیز!</b>\nدعوتی شما کاربر <b>{user.first_name}</b> به دلیل لف دادن از کانال های عضویت اجباری از ربات مسدود شد.\nهمچنین از شما یک امتیاز کسر شد و {warns}/3 اخطار گرفتید.\nدرصورت تکمیل شدن اخطار های شما از مسابقه مسدود می‌شوید.\n📊 <b>امتیاز های فعلی شما:</b> {n}',
                        parse_mode='HTML'
                    )
                except Exception:
                    pass
