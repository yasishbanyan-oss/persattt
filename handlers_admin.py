import asyncio
import aiosqlite
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

import db
from config import SUPER_ADMIN_ID
from keyboards import (
    main_admin_kb, back_admin_kb, channels_list_kb, admins_menu_kb, permissions_kb, admin_list_kb,
    force_join_menu_kb, fj_done_kb, fj_remove_kb, user_manage_kb, unban_kb,
    backup_menu_kb, combined_post_kb, post_type_kb, game_settings_kb, confirm_stats_kb,
    mission_admin_kb,
)
from utils import premium
from utils import set_state, get_state, clear_state

def _normalize_channel_input(text: str):
    """Normalize user-provided channel identifier to something get_chat accepts.

    Accepts: '@name', 'name', 't.me/name', 'https://t.me/name', 'http://t.me/name',
    numeric chat ids (including negative -100...). Returns None on invalid input.
    """
    if not text:
        return None
    t = text.strip()
    if not t:
        return None
    # Numeric id (with optional leading minus)
    raw = t.lstrip('-')
    if raw.isdigit():
        try:
            return int(t)
        except ValueError:
            return None
    # t.me / telegram.me links
    low = t.lower()
    for prefix in ('https://t.me/', 'http://t.me/', 'https://telegram.me/', 'http://telegram.me/', 't.me/', 'telegram.me/'):
        if low.startswith(prefix):
            t = t[len(prefix):]
            break
    t = t.split('?', 1)[0].split('/', 1)[0].strip()
    if not t:
        return None
    if t.startswith('@'):
        return t
    return '@' + t


async def _require_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, perm: str = None) -> bool:
    uid = update.effective_user.id
    if uid == SUPER_ADMIN_ID:
        return True
    if await db.is_admin(uid):
        if perm:
            perms = await db.get_admin_permissions(uid)
            if perms != 'all' and perm not in perms.split(','):
                txt = 'ادمین گرامی شما به این بخش دسترسی ندارید.'
                if update.callback_query:
                    await update.callback_query.answer(txt, show_alert=True)
                elif update.message:
                    await update.message.reply_text(txt)
                return False
        return True
    txt = 'شما اجازه دسترسی به بخش مدیریت را ندارید!'
    if update.callback_query:
        await update.callback_query.answer(txt, show_alert=True)
    elif update.message:
        await update.message.reply_text(txt)
    return False

async def _admin_menu_for(uid: int):
    if uid == SUPER_ADMIN_ID:
        return main_admin_kb()  # full menu
    perms_str = await db.get_admin_permissions(uid)
    if perms_str == 'all':
        return main_admin_kb()
    perms = [p for p in (perms_str or '').split(',') if p]
    return main_admin_kb(perms=perms)


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await db.add_admin(SUPER_ADMIN_ID)
    if not await _require_admin(update, context):
        return
    kb = await _admin_menu_for(update.effective_user.id)
    from utils import premium
    await update.message.reply_text(f'{premium("👑")} <b>پنل مدیریت:</b>', parse_mode='HTML', reply_markup=kb)

async def handle_admin_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data.split(':')
    action = data[1] if len(data) > 1 else ''
    
    perm_map = {
    'add_channel': 'channel', 'manage_channel': 'channel',
    'admins_menu': 'admin', 'add_admin': 'admin', 'remove_admin': 'admin', 'list_admins': 'admin', 'perm_toggle': 'admin', 'perm_confirm': 'admin', 'perm_view': 'admin',
    'force_join': 'join', 'fj_add': 'join', 'fj_remove': 'join', 'fj_rm': 'join', 'fj_list': 'join', 'fj_done': 'join',
    'create_post': 'post', 'create_post_single': 'post', 'combined_post': 'post', 'cp_toggle': 'post', 'cp_continue': 'post',
    'user_manage': 'user',
    'lottery_list': 'lottery',
    'backup_menu': 'backup', 'backup_do': 'backup', 'restore_do': 'backup',
    'export_users': 'export',
    'game_settings': 'game', 'game_stats': 'game', 'game_stats_confirm': 'game',
    'game_photo_channel': 'verify', 'cap_remove': 'game',
    'end_mission': 'game', 'mission_finish': 'game', 'mission_replace': 'game',
    }
    if not await _require_admin(update, context, perm_map.get(action)):
        return
    # Answer once, only after permission granted (avoids double-answer bug).
    await q.answer()

    if action == 'back':
        # Always clear any leftover admin state on return.
        clear_state(q.from_user.id, q.message.chat_id)
        kb = await _admin_menu_for(q.from_user.id)
        from utils import premium
        await q.edit_message_text(f'{premium("👑")} <b>پنل مدیریت:</b>', parse_mode='HTML', reply_markup=kb)
        return

    if action == 'add_channel':
        await q.edit_message_text(
            'ابتدا ربات را در کانال مدیریت کنید و سپس آیدی یوزرنیم کانال را ارسال کنید.\nبرای مثال: @mychannel',
            reply_markup=back_admin_kb(),
        )
        set_state(q.from_user.id, q.message.chat_id, 'admin_add_channel')
        return

    if action == 'manage_channel':
        chans = await db.list_channels()
        if not chans:
            await q.edit_message_text('هیچ کانالی ثبت نشده.', reply_markup=back_admin_kb())
            return
        await q.edit_message_text('کانال‌های ثبت شده:', reply_markup=channels_list_kb(chans))
        return

    if action == 'admins_menu':
        await q.edit_message_text('بخش مدیریت ادمین‌ها:', reply_markup=admins_menu_kb())
        return

    if action == 'add_admin':
        await q.edit_message_text('آیدی عددی ادمین جدید را وارد کنید:', reply_markup=back_admin_kb())
        set_state(q.from_user.id, q.message.chat_id, 'admin_add_admin')
        return

    if action == 'remove_admin':
        await q.edit_message_text('آیدی عددی ادمین مورد نظر برای حذف را وارد کنید:', reply_markup=back_admin_kb())
        set_state(q.from_user.id, q.message.chat_id, 'admin_remove_admin')
        return

    if action == 'list_admins':
        admins = await db.list_admins_with_perms()
        text = 'لیست ادمین‌ها:\n\n'
        for a in admins:
            uid, perms = a
            p_text = 'همه دسترسی‌ها' if perms == 'all' else perms
            text += f'🆔 {uid} | دسترسی: {p_text}\n'
        text += f'🆔 {SUPER_ADMIN_ID} | مالک کل ربات\n'
        await q.edit_message_text(text, reply_markup=admin_list_kb(admins))
        return

    if action == 'perm_toggle':
        target_id = int(data[2])
        perm = data[3]
        st = get_state(q.from_user.id, q.message.chat_id) or {}
        perms = set(st.get('temp_perms', []))
        if perm in perms:
            perms.remove(perm)
        else:
            perms.add(perm)
        set_state(q.from_user.id, q.message.chat_id, 'admin_perm_edit', target_id=target_id, temp_perms=list(perms))
        await q.edit_message_text('دسترسی‌های کاربر را مشخص کنید:', reply_markup=permissions_kb(target_id, list(perms)))
        return

    if action == 'perm_confirm':
        target_id = int(data[2])
        st = get_state(q.from_user.id, q.message.chat_id) or {}
        perms = st.get('temp_perms', [])
        await db.add_admin(target_id, ','.join(perms) if perms else 'none')
        clear_state(q.from_user.id, q.message.chat_id)
        await q.edit_message_text('✅ ادمین با موفقیت اضافه/ویرایش شد.', reply_markup=admins_menu_kb())
        return

    if action == 'perm_view':
        target_id = int(data[2])
        perms_str = await db.get_admin_permissions(target_id)
        perms = perms_str.split(',') if perms_str != 'all' else ['channel','admin','post','lottery','join','user']
        set_state(q.from_user.id, q.message.chat_id, 'admin_perm_edit', target_id=target_id, temp_perms=perms)
        await q.edit_message_text('دسترسی‌های کاربر را ویرایش کنید:', reply_markup=permissions_kb(target_id, perms))
        return

    if action == 'force_join':
        await q.edit_message_text('تنظیمات عضویت اجباری:', reply_markup=force_join_menu_kb())
        return

    if action == 'ad_list':
        lists = await db.list_ad_lists()
        if not lists:
            set_state(q.from_user.id, q.message.chat_id, 'admin_ad_list_count')
            await q.edit_message_text(
                '📋 <b>تنظیم اد لیست</b>\n\nچند دکمه اضافه می‌کنید؟ (مثلاً 2)',
                parse_mode='HTML',
                reply_markup=back_admin_kb(),
            )
        else:
            text = '📋 <b>اد لیست‌های فعلی:</b>\n\n'
            for i, (_, name, cid, link) in enumerate(lists, 1):
                text += f'{i}. {name} | <code>{cid}</code>\n'
            await q.edit_message_text(
                text,
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('🗑 پاک کردن همه', callback_data='admin:ad_list_clear', api_kwargs={'style': 'danger'})],
                    [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:force_join', api_kwargs={'style': 'primary'})],
                ]),
            )
        return

    if action == 'ad_list_clear':
        await db.clear_ad_lists()
        await q.edit_message_text('✅ اد لیست پاک شد.', reply_markup=force_join_menu_kb())
        return

    if action == 'fj_add':
        await q.edit_message_text('آیدی کانال را بفرستید (ربات باید ادمین باشد):', reply_markup=fj_done_kb('add'))
        set_state(q.from_user.id, q.message.chat_id, 'admin_fj_add')
        return

    if action == 'fj_remove':
        channels = await db.list_force_join()
        if not channels:
            await q.edit_message_text('هیچ کانالی ثبت نشده.', reply_markup=force_join_menu_kb())
            return
        await q.edit_message_text('کانال مورد نظر برای حذف را انتخاب کنید:', reply_markup=fj_remove_kb(channels))
        return

    if action == 'fj_rm':
        chat_id = int(data[2])
        await db.remove_force_join(chat_id)
        await q.edit_message_text('✅ کانال حذف شد.', reply_markup=force_join_menu_kb())
        return

    if action == 'fj_list':
        channels = await db.list_force_join()
        if not channels:
            await q.edit_message_text('هیچ کانالی ثبت نشده.', reply_markup=force_join_menu_kb())
            return
        text = 'لیست کانال‌های عضویت اجباری:\n\n'
        for ch in channels:
            text += f'📇 {ch[1]} | 🆔 {ch[0]}\n'
        await q.edit_message_text(text, reply_markup=force_join_menu_kb())
        return

    if action == 'fj_done':
        clear_state(q.from_user.id, q.message.chat_id)
        await q.edit_message_text('عملیات به پایان رسید.', reply_markup=force_join_menu_kb())
        return

    if action == 'create_post':
        await q.edit_message_text('نوع پست خود را انتخاب کنید:', reply_markup=post_type_kb())
        return

    if action == 'create_post_single':
        chans = await db.list_channels()
        if not chans:
            await q.edit_message_text('ابتدا یک کانال اضافه کنید.', reply_markup=back_admin_kb())
            return
        from keyboards import channels_list_kb
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f'📇 {c[3] or c[2]}', callback_data=f'chan:select_for_post:{c[0]}')] for c in chans
        ] + [[InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back')]])
        await q.edit_message_text('کانال مورد نظر را انتخاب کنید:', reply_markup=kb)
        return

    if action == 'combined_post':
        chans = await db.list_channels()
        if not chans:
            await q.edit_message_text('ابتدا یک کانال اضافه کنید.', reply_markup=back_admin_kb())
            return
        set_state(q.from_user.id, q.message.chat_id, 'admin_cp_select_channels', selected=[])
        await q.edit_message_text('کانال‌های مورد نظر را انتخاب کنید:', reply_markup=combined_post_kb(chans, []))
        return

    if action == 'cp_toggle':
        cid = int(data[2])
        st = get_state(q.from_user.id, q.message.chat_id) or {'state': 'admin_cp_select_channels', 'selected': []}
        selected = st.get('selected', [])
        if cid in selected:
            selected.remove(cid)
        else:
            selected.append(cid)
        set_state(q.from_user.id, q.message.chat_id, 'admin_cp_select_channels', selected=selected)
        chans = await db.list_channels()
        await q.edit_message_text('کانال‌های مورد نظر را انتخاب کنید:', reply_markup=combined_post_kb(chans, selected))
        return

    if action == 'cp_continue':
        st = get_state(q.from_user.id, q.message.chat_id) or {}
        selected = st.get('selected', [])
        if not selected:
            await q.answer('حداقل یک کانال انتخاب کنید.', show_alert=True)
            return
        set_state(q.from_user.id, q.message.chat_id, 'admin_cp_wait_media', selected=selected)
        await q.edit_message_text('پست خود را ارسال کنید (عکس، ویدیو یا فایل).')
        return

    if action == 'backup_menu':
        await q.edit_message_text('منبع ذخیره:', reply_markup=backup_menu_kb())
        return

    if action == 'backup_do':
        await q.edit_message_text('در حال آماده سازی فایل بک‌آپ...')
        import shutil
        import os
        from datetime import datetime
        backup_name = f'backup_{datetime.now().strftime("%Y%m%d_%H%M%S")}.db'
        try:
            shutil.copyfile(db.DB_PATH, backup_name)
            with open(backup_name, 'rb') as f:
                await context.bot.send_document(q.message.chat_id, document=f, filename=backup_name)
            os.remove(backup_name)
            await q.message.reply_text('✅ بک‌آپ با موفقیت ارسال شد.')
        except Exception as e:
            await q.message.reply_text(f'خطا در بک‌آپ: {e}')
        return

    if action == 'restore_do':
        set_state(q.from_user.id, q.message.chat_id, 'admin_wait_restore_file')
        await q.edit_message_text('لطفا فایل بک‌آپ (.db) را ارسال کنید:')
        return

    if action == 'user_manage':
        await q.edit_message_text('آیدی عددی کاربر را وارد کنید:', reply_markup=back_admin_kb())
        set_state(q.from_user.id, q.message.chat_id, 'admin_user_manage')
        return

    if action == 'game_settings':
        await q.edit_message_text('تنظیمات بازی:', reply_markup=game_settings_kb())
        return

    if action == 'game_stats':
        await q.edit_message_text('آیا می‌خواهید فعالیت را ریست و امتیازها را به ۵ نفر برتر بدهید؟', reply_markup=confirm_stats_kb())
        return

    if action == 'game_photo_channel':
        await q.edit_message_text(
            'آیدی یا یوزرنیم چنل بررسی عکس بازی را بفرستید.\nربات باید در آن کانال ادمین باشد.\nبرای مثال: @myreviewchannel یا -1001234567890',
            reply_markup=back_admin_kb(),
        )
        set_state(q.from_user.id, q.message.chat_id, 'admin_game_photo_channel')
        return

    if action == 'cap_remove':
        await q.edit_message_text(
            '🔓 محدودیت امتیاز کاربران از این بخش قابل برداشتن است.\n\n'
            'کاربران می‌توانند با دستور /number حساب خود را تایید کنند، '
            'یا ادمین با ارسال آیدی عددی کاربر، محدودیت او را دستی بردارد.\n\n'
            'آیدی عددی کاربر را بفرستید (یا /number را به کاربر یادآوری کنید):',
            reply_markup=back_admin_kb(),
        )
        set_state(q.from_user.id, q.message.chat_id, 'admin_cap_remove')
        return

    if action == 'game_stats_confirm':
        from handlers_activity import daily_leaderboard_job
        await daily_leaderboard_job(context)
        await q.edit_message_text('✅ امتیازها به ۵ نفر برتر داده شد و آمار ریست شد.', reply_markup=main_admin_kb())
        return

    if action == 'end_mission':
        from utils import premium
        set_state(q.from_user.id, q.message.chat_id, 'admin_mission_target')
        await q.edit_message_text(
            f"{premium('⭐️')} <b>مدیریت مأموریت کاربر</b>\n\n"
            'آیدی عددی کاربری که می‌خوای مأموریتش رو مدیریت کنی ارسال کن.\n\n'
            '<i>برای لغو عملیات، دکمه بازگشت رو بزن.</i>',
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings')
            ]]),
        )
        return

    if action == 'mission_finish' or action == 'mission_replace':
        target_id = int(data[2])
        # Load mission state and mission info directly from missions module
        import missions
        info = await missions.get_current(target_id)
        m = info['mission']
        m_title = m['title'] if m else '—'
        if action == 'mission_finish':
            result = await missions.admin_finish_mission(target_id, q.from_user.id)
            if not result.get('ok'):
                await q.answer(result.get('reason', 'خطا'), show_alert=True)
                return
            reward = result.get('reward', 0)
            # Lookup user name
            import aiosqlite
            async with aiosqlite.connect(db.DB_PATH) as d:
                async with d.execute('SELECT username, first_name FROM all_users WHERE user_id=?', (target_id,)) as cur:
                    u = await cur.fetchone()
            uname = (f'@{u[0]}' if u and u[0] else (u[1] if u else str(target_id)))
            await q.edit_message_text(
                f"{premium('🎁')} <b>مأموریت با موفقیت به پایان رسید!</b>\n\n"
                f'{premium("👤")} کاربر: <b>{uname}</b>\n'
                f'🆔 آیدی: <code>{target_id}</code>\n'
                f"{premium('⭐️')} مأموریت: {m_title}\n"
                f"{premium('🎁')} امتیاز اعطاشده: <b>{reward}</b>\n\n"
                f"{premium('✨')} مأموریت با موفقیت تکمیل شد.",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings')]]),
            )
            # DM the user
            try:
                await context.bot.send_message(
                    target_id,
                    f"{premium('🎁')} <b>تبریک! مأموریتت به پایان رسید.</b>\n\n"
                    'مأموریتت توسط مدیریت با موفقیت تکمیل شد.\n\n'
                    f"{premium('🎁')} <b>پاداش دریافت‌شده:</b> {reward} امتیاز\n\n"
                    f"ممنون که همراه مایی! {premium('✨')}",
                    parse_mode='HTML',
                )
            except Exception:
                pass
            return
        if action == 'mission_replace':
            result = await missions.admin_replace_mission(target_id, q.from_user.id)
            if not result.get('ok'):
                await q.answer(result.get('reason', 'خطا'), show_alert=True)
                return
            new_title = result.get('new_title', '')
            old_title = result.get('old_title', m_title)
            import aiosqlite
            async with aiosqlite.connect(db.DB_PATH) as d:
                async with d.execute('SELECT username, first_name FROM all_users WHERE user_id=?', (target_id,)) as cur:
                    u = await cur.fetchone()
            uname = (f'@{u[0]}' if u and u[0] else (u[1] if u else str(target_id)))
            await q.edit_message_text(
                f"{premium('🔥')} <b>مأموریت کاربر تعویض شد!</b>\n\n"
                f'👤 کاربر: <b>{uname}</b>\n'
                f'🎯 مأموریت قبلی: {old_title}\n'
                f"{premium('✨')} مأموریت جدید: {new_title}",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings')]]),
            )
            try:
                await context.bot.send_message(
                    target_id,
                    f"{premium('🔥')} <b>یه مأموریت جدید برات در نظر گرفتیم!</b>\n\n"
                    'مأموریت قبلیت با موفقیت تعویض شد.\n\n'
                    f"🎯 <b>مأموریت جدید:</b>\n{new_title}\n\n"
                    f'بزن بریم! {premium("🔥")}',
                    parse_mode='HTML',
                )
            except Exception:
                pass
            return

    if action == 'export_users':
        import io
        users = await db.get_all_users()
        lines = [f'ID: {u[0]} | Username: @{u[1]} | Name: {u[2]}' for u in users]
        text = '\n'.join(lines) if lines else 'دیتابیس خالی است.'
        file = io.BytesIO(text.encode('utf-8'))
        file.name = 'all_users.txt'
        await context.bot.send_document(q.message.chat_id, document=file, filename=file.name)
        await q.answer('فایل ارسال شد.', show_alert=True)
        return

    if action == 'lottery_list':
        contests = await db.list_active_contests()
        if not contests:
            await q.edit_message_text('هیچ قرعه کشی فعالی وجود ندارد.', reply_markup=back_admin_kb())
            return
        from keyboards import lottery_contests_kb
        await q.edit_message_text('قرعه کشی مورد نظر را انتخاب کنید:', reply_markup=lottery_contests_kb(contests))
        return

async def handle_admin_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    uid = update.effective_user.id
    chat_id = update.message.chat_id
    st = get_state(uid, chat_id)
    if not st:
        return
    state = st['state']
    if not state.startswith('admin_'):
        return

    # Permission must match the menu that launched the state, otherwise the admin
    # is shown a prompt then blocked when they answer. Explicit mapping:
    _state_perm = {
    'admin_wait_restore_file': 'backup',
    'admin_add_admin': 'admin',
    'admin_remove_admin': 'admin',
    'admin_perm_edit': 'admin',
    'admin_add_channel': 'channel',
    'admin_fj_add': 'join',
    'admin_game_photo_channel': 'verify',
    'admin_cap_remove': 'game',
    'admin_cp_select_channels': 'post',
    'admin_cp_wait_media': 'post',
    'admin_cp_wait_caption': 'post',
    'admin_user_manage': 'user',
    }
    perm = _state_perm.get(state, 'admin')
    if not await _require_admin(update, context, perm):
        clear_state(update.effective_user.id, update.message.chat_id)
        return

    if state == 'admin_wait_restore_file':
        if not update.message.document:
            await update.message.reply_text('لطفا یک فایل دیتابیس (.db) ارسال کنید.')
            return
        doc = update.message.document
        if not doc.file_name.endswith('.db'):
            await update.message.reply_text('فرمت فایل باید .db باشد.')
            return
        try:
            file = await context.bot.get_file(doc.file_id)
            import os
            await file.download_to_drive('restore_temp.db')
            if os.path.exists(db.DB_PATH):
                os.remove(db.DB_PATH)
            os.rename('restore_temp.db', db.DB_PATH)
            await update.message.reply_text('✅ دیتابیس با موفقیت بازیابی شد. ربات را ری‌استارت کنید.')
            clear_state(update.effective_user.id, update.message.chat_id)
        except Exception as e:
            await update.message.reply_text(f'خطا در بازیابی: {e}')
        return

    if state == 'admin_mission_target':
        text = (update.message.text or '').strip()
        try:
            target_id = int(text)
        except (ValueError, AttributeError):
            await update.message.reply_text('❌ آیدی عددی نامعتبر است.')
            return
        # Verify user exists in DB
        import aiosqlite
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute('SELECT username, first_name FROM all_users WHERE user_id=?', (target_id,)) as cur:
                user_row = await cur.fetchone()
        if not user_row:
            await update.message.reply_text('❌ کاربری با این آیدی در دیتابیس یافت نشد.')
            return
        # Load real mission info
        import missions
        info = await missions.get_current(target_id)
        m = info['mission']
        if not m:
            await update.message.reply_text('⚠️ این کاربر مأموریت فعالی ندارد.')
            clear_state(uid, chat_id)
            return
        uname = f'@{user_row[0]}' if user_row[0] else (user_row[1] or str(target_id))
        pct = info['percent']
        m_title = m['title']
        text_out = (
            f"{premium('⭐️')} <b>گزارش مأموریت کاربر</b>\n\n"
            f'🆔 <b>آیدی عددی:</b> <code>{target_id}</code>\n'
            f'{premium("👤")} <b>نام کاربر:</b> {uname}\n\n'
            f'🎯 <b>مأموریت فعلی:</b>\n{m_title}\n\n'
            f'{premium("📊")} <b>درصد پیشرفت:</b> {pct}%\n\n'
            f"{premium('❓')} <b>می‌خوای با مأموریت این کاربر چیکار کنی؟</b>"
        )
        clear_state(uid, chat_id)
        await update.message.reply_text(text_out, parse_mode='HTML', reply_markup=mission_admin_kb(target_id))
        return

    if state == 'admin_add_admin':
        try:
            target_id = int(update.message.text.strip())
        except (ValueError, AttributeError):
            await update.message.reply_text('آیدی عددی نامعتبر است.')
            return
        if target_id == SUPER_ADMIN_ID:
            await update.message.reply_text(f'کاربر {SUPER_ADMIN_ID} مالک کل ربات میباشد!')
            clear_state(update.effective_user.id, update.message.chat_id)
            return
        try:
            chat = await context.bot.get_chat(target_id)
        except Exception:
            await update.message.reply_text('کاربر ربات را استارت نکرده.')
            clear_state(update.effective_user.id, update.message.chat_id)
            return
        set_state(update.effective_user.id, update.message.chat_id, 'admin_perm_edit', target_id=target_id, temp_perms=[])
        await update.message.reply_text(
            f'دسترسی‌های کاربر {chat.first_name} ({target_id}) را مشخص کنید:',
            reply_markup=permissions_kb(target_id, [])
        )
        return

    if state == 'admin_remove_admin':
        try:
            target_id = int(update.message.text.strip())
        except (ValueError, AttributeError):
            await update.message.reply_text('آیدی عددی نامعتبر است.')
            return
        if target_id == SUPER_ADMIN_ID:
            await update.message.reply_text(f'کاربر {SUPER_ADMIN_ID} مالک کل ربات میباشد و قابل حذف نیست!')
            clear_state(update.effective_user.id, update.message.chat_id)
            return
        if await db.is_admin(target_id):
            await db.remove_admin(target_id)
            await update.message.reply_text(f'کاربر {target_id} از لیست ادمین‌ها حذف شد.')
        else:
            await update.message.reply_text('این کاربر ادمین نیست.')
        clear_state(update.effective_user.id, update.message.chat_id)
        return

    if state == 'admin_fj_add':
        text = (update.message.text or '').strip()
        if not text:
            return
        # Accept: @username, username, t.me/username, https://t.me/username, or numeric chat id.
        target = _normalize_channel_input(text)
        if target is None:
            await update.message.reply_text('ورودی نامعتبر است. یوزرنیم، لینک یا آیدی عددی معتبر بفرستید.')
            return
        try:
            chat = await context.bot.get_chat(target)
        except Exception:
            await update.message.reply_text('کانال شناسایی نشد! چک کنید ربات در کانال شما مدیر باشد.')
            return
        uname = chat.username or (str(chat.id) if chat.id else '')
        try:
            me = await context.bot.get_chat_member(chat.id, context.bot.id)
        except Exception:
            await update.message.reply_text('کانال شناسایی نشد! چک کنید ربات در کانال شما مدیر باشد.')
            return
        if me.status not in ('administrator', 'creator'):
            await update.message.reply_text('کانال شناسایی نشد! چک کنید ربات در کانال شما مدیر باشد.')
            return
        try:
            link_obj = await context.bot.create_chat_invite_link(chat.id, name='ForceJoin')
            invite_link = link_obj.invite_link
        except Exception:
            await update.message.reply_text('خطا در ساخت لینک.')
            return
        await db.add_force_join(chat.id, chat.title or uname, invite_link)
        await update.message.reply_text(
            f'✅ کانال ثبت شد: {chat.title or uname}\n\nکانال بعدی را بفرستید یا با دکمه تمام فرایند را به اتمام برسانید.',
            reply_markup=fj_done_kb('add')
        )
        return

    if state == 'admin_game_photo_channel':
        text = (update.message.text or '').strip()
        if not text:
            return
        try:
            target = _normalize_channel_input(text)
            chat = await context.bot.get_chat(target)
        except Exception:
            await update.message.reply_text('کانال شناسایی نشد! چک کنید ربات در کانال شما مدیر باشد.')
            return
        try:
            me = await context.bot.get_chat_member(chat.id, context.bot.id)
        except Exception:
            await update.message.reply_text('کانال شناسایی نشد! چک کنید ربات در کانال شما مدیر باشد.')
            return
        if me.status not in ('administrator', 'creator'):
            await update.message.reply_text('ربات در این کانال ادمین نیست! ابتدا ربات را ادمین کنید.')
            return
        await db.set_game_setting('game_photo_channel', str(chat.id))
        await update.message.reply_text(f'✅ چنل بررسی عکس بازی ثبت شد: {chat.title or chat.id}')
        clear_state(update.effective_user.id, update.message.chat_id)
        return

    if state == 'admin_cap_remove':
        text = (update.message.text or '').strip()
        try:
            target_id = int(text)
        except (ValueError, AttributeError):
            await update.message.reply_text('آیدی عددی نامعتبر است.')
            return
        import verification
        await verification.remove_cap(target_id)
        await update.message.reply_text(f'✅ محدودیت امتیاز کاربر {target_id} برداشته شد.')
        clear_state(update.effective_user.id, update.message.chat_id)
        return

    if state == 'admin_cp_wait_media':
        msg = update.message
        media_file_id, media_type = None, None
        if msg.photo:
            media_file_id = msg.photo[-1].file_id
            media_type = 'photo'
        elif msg.video:
            media_file_id = msg.video.file_id
            media_type = 'video'
        elif msg.animation:
            media_file_id = msg.animation.file_id
            media_type = 'animation'
        elif msg.document:
            media_file_id = msg.document.file_id
            media_type = 'document'
        else:
            await msg.reply_text('لطفا یک عکس، ویدیو، انیمیشن یا فایل ارسال کنید.')
            return
        set_state(update.effective_user.id, update.message.chat_id, 'admin_cp_wait_caption',
                  selected=st['selected'], media_file_id=media_file_id, media_type=media_type)
        await msg.reply_text('عکس سیو شد ✅\nلطفا کپشن خود را بفرستید.')
        return

    if state == 'admin_cp_wait_caption':
        msg = update.message
        if not (msg.text or msg.caption):
            await msg.reply_text('لطفا کپشن خود را به صورت متن ارسال کنید.')
            return
        caption = msg.text or msg.caption or ''
        ents = msg.entities or msg.caption_entities
        from utils import entities_to_json
        ents_json = entities_to_json(ents)
        # Create a contest but without a specific channel_id yet (use first selected as primary)
        primary_channel = st['selected'][0]
        contest_id, code = await db.create_contest(
            primary_channel, st['media_file_id'], st['media_type'], caption, ents_json,
            None, None, None, update.effective_user.id,
        )
        # Save all selected channels
        for ch_pk in st['selected']:
            await db.add_contest_channel(contest_id, ch_pk, 0)
        from keyboards import contest_type_kb
        set_state(uid, chat_id, 'contest_wait_type', contest_id=contest_id, code=code)
        await msg.reply_text('کپشن ذخیره شد ✅\nمیخواهید چه مسابقه‌ای برگزار کنید؟', reply_markup=contest_type_kb(contest_id))
        return

    if state == 'admin_user_manage':
        try:
            target_id = int(update.message.text.strip())
        except (ValueError, AttributeError):
            await update.message.reply_text('آیدی نامعتبر است.')
            return
        import aiosqlite
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute('SELECT 1 FROM all_users WHERE user_id=?', (target_id,)) as cur:
                exists = await cur.fetchone()
                if not exists:
                    await update.message.reply_text('کاربر در دیتابیس کل یافت نشد.')
                    clear_state(update.effective_user.id, update.message.chat_id)
                    return
        await _show_user_panel(update.effective_user.id, update.message.chat_id, target_id, context, edit=False)
        clear_state(update.effective_user.id, update.message.chat_id)
        return

    if state == 'admin_ad_list_count':
        text = (update.message.text or '').strip()
        try:
            count = int(text)
            if count < 1 or count > 10:
                raise ValueError
        except ValueError:
            await update.message.reply_text('❌ تعداد نامعتبر است. عددی بین 1 تا 10 وارد کنید.')
            return
        set_state(uid, chat_id, 'admin_ad_list_input', count=count, items=[], current=0)
        await update.message.reply_text(f'📋 لطفاً اد لیست اول را وارد کنید (آیدی عددی یا @username):')
        return

    if state == 'admin_ad_list_input':
        text = (update.message.text or '').strip()
        if not text:
            return
        target = _normalize_channel_input(text)
        if target is None:
            await update.message.reply_text('❌ ورودی نامعتبر است. یوزرنیم، لینک یا آیدی عددی معتبر بفرستید.')
            return
        try:
            chat = await context.bot.get_chat(target)
        except Exception:
            await update.message.reply_text('❌ کانال شناسایی نشد! مطمئن شوید ربات در کانال ادمین است.')
            return
        try:
            me = await context.bot.get_chat_member(chat.id, context.bot.id)
        except Exception:
            await update.message.reply_text('❌ دسترسی به کانال ممکن نشد. ربات باید ادمین باشد.')
            return
        if me.status not in ('administrator', 'creator'):
            await update.message.reply_text('❌ ربات در این کانال ادمین نیست.')
            return
        try:
            link_obj = await context.bot.create_chat_invite_link(chat.id, name='AdList')
            invite_link = link_obj.invite_link
        except Exception:
            await update.message.reply_text('❌ خطا در ساخت لینک دعوت.')
            return
        items = st.get('items', [])
        items.append({'name': chat.title or str(chat.id), 'chat_id': chat.id, 'invite_link': invite_link})
        current = st.get('current', 0) + 1
        count = st.get('count', 1)
        if current < count:
            set_state(uid, chat_id, 'admin_ad_list_input', count=count, items=items, current=current)
            await update.message.reply_text(f'📋 لطفاً اد لیست {current + 1} را وارد کنید:')
        else:
            for item in items:
                await db.add_ad_list(item['name'], item['chat_id'], item['invite_link'])
            clear_state(uid, chat_id)
            await update.message.reply_text(
                '✅ اد لیست‌ها با موفقیت ثبت شدند.\n\nحالا در تنظیمات عضویت اجباری، هر کاربر باید در یکی از این کانال‌ها عضو شود.',
                reply_markup=force_join_menu_kb(),
            )
        return

    if state == 'admin_add_channel':
        text = (update.message.text or '').strip()
        if not text:
            return
        target = _normalize_channel_input(text)
        if target is None:
            await update.message.reply_text('ورودی نامعتبر است. یوزرنیم، لینک یا آیدی عددی معتبر بفرستید.')
            return
        try:
            chat = await context.bot.get_chat(target)
        except Exception:
            await update.message.reply_text('کانال یافت نشد. یوزرنیم یا آیدی را بررسی کنید.')
            return
        uname = chat.username or (str(chat.id) if chat.id else '')
        try:
            me = await context.bot.get_chat_member(chat.id, context.bot.id)
        except Exception:
            await update.message.reply_text('دسترسی به کانال ممکن نشد.')
            return
        if me.status not in ('administrator', 'creator'):
            await update.message.reply_text('ربات در کانال ادمین نیست. ابتدا ربات را ادمین کنید.')
            return
        if me.status == 'administrator' and not (getattr(me, 'can_post_messages', False)):
            await update.message.reply_text('ربات دسترسی ارسال پست ندارد.')
            return
        try:
            count = await context.bot.get_chat_member_count(chat.id)
        except Exception:
            count = 0
        new_id = await db.add_channel(chat.id, uname, chat.title or uname, update.effective_user.id)
        await db.update_channel_members(new_id, count)
        await update.message.reply_text(f'کانال ثبت شد ✅\nآیدی عددی: {chat.id}\nیوزرنیم: @{uname}\nاعضا: {count}')
        clear_state(update.effective_user.id, update.message.chat_id)
        return

async def handle_channel_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts = q.data.split(':')
    action = parts[1] if len(parts) > 1 else ''
    if action == 'select_for_post':
        if not await _require_admin(update, context, 'post'):
            return
        await q.answer()
        cid = int(parts[2])
        set_state(q.from_user.id, q.message.chat_id, 'post_wait_media', channel_pk=cid)
        await q.edit_message_text('عکس یا مدیا پست مورد نظر خود را بفرستید.')
        return
    if not await _require_admin(update, context, 'channel'):
        return
    await q.answer()
    if action == 'view':
        cid = int(parts[2])
        ch = await db.get_channel(cid)
        if not ch:
            await q.edit_message_text('کانال یافت نشد.', reply_markup=back_admin_kb())
            return
        try:
            count = await context.bot.get_chat_member_count(ch[1])
            await db.update_channel_members(cid, count)
        except Exception:
            count = 0
        admins = await db.all_admins()
        admins_str = '\n'.join(f'• {a}' for a in admins)
        await q.edit_message_text(
            f'نام کانال: {ch[3]}\nیوزرنیم: @{ch[2]}\nتعداد ممبر ها: {count}\nایدی مدیران:\n{admins_str}\nمدت زمان افزوده شده به ربات: {ch[4]}',
            reply_markup=back_admin_kb(),
        )
        return

async def handle_channel_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return

async def handle_usermgmt_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await _require_admin(update, context, 'user'):
        return
    parts = q.data.split(':')
    action = parts[1]
    target = int(parts[2])

    if action == 'clear_warn':
        set_state(q.from_user.id, q.message.chat_id, 'usermgmt_wait_clear_warn', target_id=target)
        await q.edit_message_text('می‌خواهید چه تعداد اخطار حذف کنید؟')
        return
    if action == 'ban_settings':
        if target == SUPER_ADMIN_ID or await db.is_admin(target):
            await q.edit_message_text('❌ کاربر موردنظر دارای مقام می‌باشد و عملیات موردنظر ممکن نیست.')
            return
        is_banned = await db.is_user_banned(target)
        if not is_banned:
            p = await db.get_participant(target)
            if p:
                is_banned = p[4] == 1
        if is_banned:
            await q.edit_message_text('آیا می‌خواهید کاربر را آزاد کنید؟', reply_markup=unban_kb(target))
        else:
            set_state(q.from_user.id, q.message.chat_id, 'usermgmt_wait_ban_reason', target_id=target)
            await q.edit_message_text('می‌خواهید کاربر را با چه دلیلی مسدود کنید؟')
        return
    if action == 'unban':
        await db.unban_user_global(target)
        await db.unban_user(target)
        import points
        await points.clear_warnings(target, 999) # Clear all warnings
        await q.edit_message_text('✔️ کاربر از مسدودیت در آمد و اخطارهای او صفر شد.', parse_mode='HTML')
        try:
            await context.bot.send_message(target, '✔️ <b>کاربر عزیز!</b>\nشما از سمت مدیریت رفع مسدود شدید و اخطارهای شما صفر شد.', parse_mode='HTML')
        except Exception:
            pass
        await asyncio.sleep(5)
        await _show_user_panel(q.from_user.id, q.message.chat_id, target, context, edit=True)
        return
    if action == 'manage_score':
        set_state(q.from_user.id, q.message.chat_id, 'usermgmt_wait_score', target_id=target)
        await q.edit_message_text('می‌خواهید امتیاز ها را چه کنید؟ (عدد با علامت مثبت یا منفی)')
        return

async def handle_usermgmt_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    uid, chat_id = update.effective_user.id, update.message.chat_id
    st = get_state(uid, chat_id)
    if not st or not st['state'].startswith('usermgmt_'):
        return
    if not await _require_admin(update, context, 'user'):
        clear_state(uid, chat_id)
        return
    state = st['state']
    target = st['target_id']

    if state == 'usermgmt_wait_clear_warn':
        text = update.message.text.strip().replace(' ', '')
        sign = '+'
        if text.startswith('+') or text.startswith('-'):
            sign = text[0]
            text = text[1:]
        try:
            n = int(text)
        except ValueError:
            await update.message.reply_text('عدد نامعتبر.')
            return
        if n <= 0:
            await update.message.reply_text('عدد نامعتبر.')
            return
        import points
        current_warns = await points.get_warnings(target)
        if sign == '+':
            if current_warns >= 3:
                await update.message.reply_text('کاربر در حال حاضر ۳ اخطار دارد و بیشتر از این نمیشود.')
                clear_state(uid, chat_id)
                return
            n = min(n, 3 - current_warns)
            new_warns = await points.add_warning(target, n)
            await update.message.reply_text(f'⚠️ {n} اخطار اضافه شد.')
            try:
                await context.bot.send_message(target, f'⚠️ <b>کاربر عزیز!</b>\n{n} اخطار از سمت مدیریت برای شما ثبت شد.', parse_mode='HTML')
            except Exception:
                pass
            if new_warns >= 3:
                await update.message.reply_text('کاربر به حدنصاب اخطار رسید.\nکاربر بعد از 3 اخطار بن خواهد شد.\nدلیل بن را وارد کنید:')
                set_state(uid, chat_id, 'usermgmt_wait_ban_reason', target_id=target)
                return
        else:
            n = min(n, current_warns)
            if n > 0:
                await points.clear_warnings(target, n)
                await update.message.reply_text(f'✔️ {n} اخطار پاک شد.')
                try:
                    await context.bot.send_message(target, f'✔️ <b>کاربر عزیز!</b>\nتعداد {n} اخطار از سمت مدیریت برای شما پاک شد.', parse_mode='HTML')
                except Exception:
                    pass
        clear_state(uid, chat_id)
        await asyncio.sleep(5)
        await _show_user_panel(uid, chat_id, target, context, edit=False)
        return

    if state == 'usermgmt_wait_ban_reason':
        if target == SUPER_ADMIN_ID or await db.is_admin(target):
            await update.message.reply_text('❌ کاربر موردنظر دارای مقام می‌باشد و عملیات موردنظر ممکن نیست.')
            clear_state(uid, chat_id)
            return
        reason = update.message.text
        await db.ban_user_global(target, reason)
        import points
        current = await points.get_warnings(target)
        if current < 3:
            await points.add_warning(target, 3 - current)
        await update.message.reply_text('🚫 کاربر مسدود شد. (تاریخچه حفظ شد)')
        try:
            await context.bot.send_message(target, f'❌ <b>کاربر گرامی!</b>\nشما از ربات مسدود شدید.\nعلت: {reason}', parse_mode='HTML')
        except Exception:
            pass
        clear_state(uid, chat_id)
        await asyncio.sleep(5)
        await _show_user_panel(uid, chat_id, target, context, edit=False)
        return

    if state == 'usermgmt_wait_score':
        try:
            delta = int(update.message.text.strip())
        except ValueError:
            await update.message.reply_text('عدد نامعتبر.')
            return
        import points
        import time as _time
        # Apply points atomically via the unified engine
        await points.add_points(
            target, delta, 'admin_adjust',
            activity_type='admin',
            event_key=f'admin:{uid}:{target}:{int(_time.time()*1000)}'
        )
        await update.message.reply_text(f'✔️ امتیاز تنظیم شد ({delta}).', parse_mode='HTML')
        try:
            action_txt = 'اضافه' if delta > 0 else 'کسر'
            await context.bot.send_message(target, f'{premium("📊")} <b>کاربر عزیز!</b>\nتعداد {abs(delta)} امتیاز از سمت مدیریت از شما {action_txt} شد.', parse_mode='HTML')
        except Exception:
            pass
        clear_state(uid, chat_id)
        await asyncio.sleep(5)
        await _show_user_panel(uid, chat_id, target, context, edit=False)
        return

async def _show_user_panel(uid, chat_id, target, context, edit=False):
    import points
    import aiosqlite
    p = await db.get_participant(target)
    balance = await points.get_balance(target)
    warnings = await points.get_warnings(target)
    is_banned = await db.is_user_banned(target)
    
    uname = '-'
    fname = '-'
    
    if p:
        uname = f'@{p[2]}' if p[2] else '-'
        fname = p[3] if p[3] else '-'
    else:
        # Fallback to all_users
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute('SELECT username, first_name FROM all_users WHERE user_id=?', (target,)) as cur:
                urow = await cur.fetchone()
                if urow:
                    uname = f'@{urow[0]}' if urow[0] else '-'
                    fname = urow[1] if urow[1] else '-'

    # Get referrals count from both tables
    async with aiosqlite.connect(db.DB_PATH) as d:
        async with d.execute('SELECT COUNT(*) FROM user_profiles WHERE referrer_id=?', (target,)) as cur:
            n = (await cur.fetchone())[0]
            
    ban_status = 'مسدود (بن)' if is_banned else 'آزاد'
    warn_status = f'{warnings}/3' if warnings > 0 else 'بدون اخطار'
    
    text = (
        f'{premium("🚨")} <b>پنل مدیریت کاربران</b>\n\n'
        f'{premium("👤")} <b>نام کاربر:</b> {fname}\n'
        f'ℹ️ <b>یوزرنیم:</b> {uname}\n'
        f'{premium("📊")} <b>آیدی عددی:</b> <code>{target}</code>\n'
        f'⭐ <b>موجودی امتیاز:</b> {balance}\n'
        f'🧲 <b>تعداد دعوت‌ها:</b> {n}\n'
        f'🚫 <b>وضعیت مسدودسازی:</b> {ban_status}\n'
        f'⚠️ <b>تعداد اخطارها:</b> {warn_status}\n\n'
        f'می‌خواهید چه فعالیتی انجام دهید:'
    )
    if edit:
        try:
            await context.bot.edit_message_text(text, chat_id=chat_id, message_id=context.user_data.get('panel_msg_id'), parse_mode='HTML', reply_markup=user_manage_kb(target))
            return
        except Exception:
            pass
    try:
        msg = await context.bot.send_message(chat_id, text, parse_mode='HTML', reply_markup=user_manage_kb(target))
        if edit:
            context.user_data['panel_msg_id'] = msg.message_id
    except Exception:
        pass
