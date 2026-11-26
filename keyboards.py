from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from utils import premium_button_kwargs as _pb


def main_admin_kb(perms: list | None = None):
    """Build admin menu based on granted permissions. `perms=None` -> full menu."""
    def has(p):
        return perms is None or p in perms
    rows = []
    if has('channel'):
        rows.append([InlineKeyboardButton('⛏ افزودن چنل', callback_data='admin:add_channel', api_kwargs={'style': 'primary'})])
        rows.append([InlineKeyboardButton('مدیریت چنل', callback_data='admin:manage_channel', **_pb('📊', 'primary'))])
    if has('admin'):
        rows.append([InlineKeyboardButton('👑 ادمین‌ها', callback_data='admin:admins_menu', **_pb('👑', 'primary'))])
    if has('post'):
        rows.append([InlineKeyboardButton('پست گذاشتن', callback_data='admin:create_post', **_pb('📱', 'primary'))])
    if has('lottery'):
        rows.append([InlineKeyboardButton('🎁 قرعه کشی', callback_data='admin:lottery_list', **_pb('🎁', 'success'))])
    if has('join'):
        rows.append([InlineKeyboardButton('📣 تنظیمات عضویت', callback_data='admin:force_join', **_pb('📣', 'danger'))])
    if has('user'):
        rows.append([InlineKeyboardButton('👀 بررسی کاربر', callback_data='admin:user_manage', api_kwargs={'style': 'primary'})])
    if has('backup'):
        rows.append([InlineKeyboardButton('💾 منبع ذخیره', callback_data='admin:backup_menu', api_kwargs={'style': 'primary'})])
    if has('export'):
        rows.append([InlineKeyboardButton('📤 خروجی دیتابیس کاربران', callback_data='admin:export_users', api_kwargs={'style': 'success'})])
    if has('game'):
        rows.append([InlineKeyboardButton('تنظیمات بازی', callback_data='admin:game_settings', **_pb('⭐️', 'primary'))])
    if has('support'):
        rows.append([InlineKeyboardButton('پشتیبانی', callback_data='support:admin_list', **_pb('🙂', 'primary'))])
    return InlineKeyboardMarkup(rows) if rows else InlineKeyboardMarkup([[InlineKeyboardButton('—', callback_data='admin:back')]])


def backup_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('📤 BackUp', callback_data='admin:backup_do', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('📥 Restore', callback_data='admin:restore_do', api_kwargs={'style': 'danger'})],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', api_kwargs={'style': 'primary'})],
    ])


def combined_post_kb(channels, selected: list):
    rows = []
    for ch in channels:
        cid = ch[0]
        title = ch[3] or ch[2]
        has = cid in selected
        emoji = '✅' if has else '❌'
        style = 'success' if has else 'danger'
        rows.append([InlineKeyboardButton(f'{emoji} {title}', callback_data=f'admin:cp_toggle:{cid}', api_kwargs={'style': style})])
    rows.append([InlineKeyboardButton('➡️ ادامه', callback_data='admin:cp_continue', api_kwargs={'style': 'success'})])
    rows.append([InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})])
    return InlineKeyboardMarkup(rows)


def post_type_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('پست معمولی (تکی)', callback_data='admin:create_post_single', **_pb('📱', 'primary'))],
        [InlineKeyboardButton('پست ترکیبی', callback_data='admin:combined_post', **_pb('📱', 'success'))],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})],
    ])


def admins_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('➕ افزودن مدیر', callback_data='admin:add_admin', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('➖ حذف مدیر', callback_data='admin:remove_admin', api_kwargs={'style': 'danger'})],
        [InlineKeyboardButton('📇 مشخصات مدیران', callback_data='admin:list_admins', api_kwargs={'style': 'primary'})],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})],
    ])


def permissions_kb(target_id, perms: list):
    mapping = {
        'channel': 'مدیریت کانال‌ها',
        'admin': 'مدیریت ادمین‌ها',
        'post': 'پست گذاشتن',
        'lottery': 'قرعه کشی',
        'join': 'تنظیمات عضویت',
        'user': 'بررسی کاربر',
        'support': 'پشتیبانی',
        'verify': 'احراز هویت',
        'game': 'تنظیمات بازی',
        'backup': 'بک‌آپ و بازگردانی',
        'stats': 'آمار و جدول',
        'export': 'خروجی کاربران',
    }
    rows = []
    for k, v in mapping.items():
        has_perm = k in perms
        style = 'success' if has_perm else 'danger'
        emoji = '✅' if has_perm else '❌'
        rows.append([InlineKeyboardButton(f'{emoji} {v}', callback_data=f'admin:perm_toggle:{target_id}:{k}', api_kwargs={'style': style})])
    rows.append([InlineKeyboardButton('✔️ تایید', callback_data=f'admin:perm_confirm:{target_id}', api_kwargs={'style': 'success'})])
    return InlineKeyboardMarkup(rows)


def admin_list_kb(admins):
    rows = []
    for a in admins:
        uid = a[0]
        rows.append([InlineKeyboardButton(f'{premium("👤")} {uid}', callback_data=f'admin:perm_view:{uid}', api_kwargs={'style': 'primary'})])
    rows.append([InlineKeyboardButton('🔙 بازگشت', callback_data='admin:admins_menu', api_kwargs={'style': 'danger'})])
    return InlineKeyboardMarkup(rows)


def force_join_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('➕ افزودن کانال', callback_data='admin:fj_add', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('➖ حذف کانال', callback_data='admin:fj_remove', api_kwargs={'style': 'danger'})],
        [InlineKeyboardButton('📇 مشخصات کانال‌ها', callback_data='admin:fj_list', api_kwargs={'style': 'primary'})],
        [InlineKeyboardButton('📋 اد لیست', callback_data='admin:ad_list', api_kwargs={'style': 'primary'})],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})],
    ])


def fj_done_kb(action):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✔️ اتمام', callback_data=f'admin:fj_done:{action}', api_kwargs={'style': 'success'})]
    ])


def fj_remove_kb(channels):
    rows = [[InlineKeyboardButton(f'📇 {ch[1]}', callback_data=f'admin:fj_rm:{ch[0]}', api_kwargs={'style': 'danger'})] for ch in channels]
    rows.append([InlineKeyboardButton('🔙 بازگشت', callback_data='admin:force_join', api_kwargs={'style': 'primary'})])
    return InlineKeyboardMarkup(rows)


def back_admin_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton('❌ بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})]])


def channels_list_kb(channels):
    rows = [[InlineKeyboardButton(f'📇 {ch[3] or ch[2] or str(ch[0])}', callback_data=f'chan:view:{ch[0]}', api_kwargs={'style': 'primary'})] for ch in channels]
    rows.append([InlineKeyboardButton('❌ بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})])
    return InlineKeyboardMarkup(rows)


def contest_type_kb(contest_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('قرعه کشی شمارشی زنده', callback_data=f'contest:type:live:{contest_id}', **_pb('✨', 'success'))],
        [InlineKeyboardButton('❌ کامنتی (غیرفعال)', callback_data='contest:type:comment_off', api_kwargs={'style': 'danger'})],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', api_kwargs={'style': 'primary'})],
    ])


def prize_type_kb(contest_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('📈 برابر', callback_data=f'contest:prize:equal:{contest_id}', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('❗️ متفاوت - شخص بندی کن', callback_data=f'contest:prize:different:{contest_id}', api_kwargs={'style': 'primary'})],
    ])


def confirm_kb(contest_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✔️ آره', callback_data=f'contest:confirm:yes:{contest_id}', **_pb('✔️', 'success'))],
        [InlineKeyboardButton('❌ نه', callback_data=f'contest:confirm:no:{contest_id}', **_pb('❌', 'danger'))],
    ])


def mission_admin_kb(user_id: int):
    """Admin mission-management actions for a given target user."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('🎁 پایان با امتیاز', callback_data=f'admin:mission_finish:{user_id}', **_pb('🎁', 'success'))],
        [InlineKeyboardButton('🔥 تعویض مأموریت', callback_data=f'admin:mission_replace:{user_id}', **_pb('🔥', 'primary'))],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:game_settings', **_pb('❌', 'danger'))],
    ])


def join_channel_kb(contest_id, count, bot_username):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✔️ پیوستن در مسابقه', callback_data=f'join:join:{contest_id}', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton(f'تعداد شرکت‌کنندگان: {count}', callback_data=f'join:count:{contest_id}', **_pb('📊', 'primary'))],
        [InlineKeyboardButton('🧲 افزایش شانس پیروزی', url=f'https://t.me/{bot_username}?start=boost_{contest_id}', api_kwargs={'style': 'danger'})],
    ])


def boost_confirm_kb(contest_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✔️ بله', callback_data=f'join:boost_yes:{contest_id}', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('❌ خیر', callback_data=f'join:boost_no:{contest_id}', api_kwargs={'style': 'danger'})],
    ])


def boost_contest_select_kb(contests):
    rows = [[InlineKeyboardButton(f'مسابقه {c[1]}', callback_data=f'join:boost_select:{c[0]}', **_pb('✨', 'primary'))] for c in contests]
    return InlineKeyboardMarkup(rows)


def lottery_contests_kb(contests):
    rows = [[InlineKeyboardButton(f'قرعه کشی {c[1]}', callback_data=f'lot:view:{c[0]}', **_pb('✨', 'primary'))] for c in contests]
    rows.append([InlineKeyboardButton('❌ بازگشت', callback_data='admin:back', api_kwargs={'style': 'danger'})])
    return InlineKeyboardMarkup(rows)


def lottery_actions_kb(contest_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('دیتابیس افراد شرکت کرده', callback_data=f'lot:db:{contest_id}', **_pb('📊', 'primary'))],
        [InlineKeyboardButton('❌ پایان قرعه کشی', callback_data=f'lot:end:{contest_id}', api_kwargs={'style': 'danger'})],
        [InlineKeyboardButton('🧲 افراد دارای شانس بیشتر', callback_data=f'lot:top:{contest_id}', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:lottery_list', api_kwargs={'style': 'primary'})],
    ])


def end_confirm_kb(contest_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✔️ بله', callback_data=f'lot:end_yes:{contest_id}', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('❌ خیر', callback_data='admin:back', api_kwargs={'style': 'danger'})],
    ])


def user_manage_kb(user_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('⚠️ پاکسازی اخطار', callback_data=f'usermgmt:clear_warn:{user_id}', **_pb('⚠️', 'success'))],
        [InlineKeyboardButton('تنظیمات مسدودیت', callback_data=f'usermgmt:ban_settings:{user_id}', **_pb('⛔️', 'danger'))],
        [InlineKeyboardButton('📈 مدیریت شانس', callback_data=f'usermgmt:manage_score:{user_id}', **_pb('⭐️', 'primary'))],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', **_pb('❌', 'primary'))],
    ])


def unban_kb(user_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✔️ بله', callback_data=f'usermgmt:unban:{user_id}', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('❌ خیر', callback_data='admin:back', api_kwargs={'style': 'danger'})],
    ])


def game_settings_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('امتیاز آمار', callback_data='admin:game_stats', **_pb('📊', 'success'))],
        [InlineKeyboardButton('📸 چنل عکس بازی', callback_data='admin:game_photo_channel', **_pb('📱', 'primary'))],
        [InlineKeyboardButton('🔓 برداشتن محدودیت امتیاز', callback_data='admin:cap_remove', **_pb('✔️', 'success'))],
        [InlineKeyboardButton('⭐️ پایان مأموریت', callback_data='admin:end_mission', **_pb('⭐️', 'success'))],
        [InlineKeyboardButton('پشتیبانی‌گری', callback_data='support:admin_list', **_pb('🙂', 'primary'))],
        [InlineKeyboardButton('🔙 بازگشت', callback_data='admin:back', **_pb('❌', 'danger'))],
    ])


def confirm_stats_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('✅ بله', callback_data='admin:game_stats_confirm', api_kwargs={'style': 'success'})],
        [InlineKeyboardButton('❌ خیر', callback_data='admin:back', api_kwargs={'style': 'danger'})],
    ])


def force_join_channels_kb(channels):
    rows = [[InlineKeyboardButton(f'📣 {ch[1]}', url=ch[2], **_pb('📣', 'primary'))] for ch in channels]
    rows.append([InlineKeyboardButton('✔️ عضو شدم', callback_data='check_join', **_pb('✔️', 'success'))])
    return InlineKeyboardMarkup(rows)


def ad_list_channels_kb(ad_lists):
    """Show one button per ad-list channel, plus a confirm button."""
    rows = []
    seen = set()
    for _, name, ch_id, link in ad_lists:
        # Avoid duplicate buttons for the same channel
        if ch_id in seen:
            continue
        seen.add(ch_id)
        rows.append([InlineKeyboardButton(f'📣 {name}', url=link, **_pb('📣', 'primary'))])
    rows.append([InlineKeyboardButton('✔️ عضو شدم', callback_data='check_join', **_pb('✔️', 'success'))])
    return InlineKeyboardMarkup(rows)
