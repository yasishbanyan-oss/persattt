import json
import asyncio
import random
import aiosqlite
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.error import BadRequest

import db
from config import SUPER_ADMIN_ID
from handlers_admin import _require_admin
from keyboards import contest_type_kb, prize_type_kb, confirm_kb, join_channel_kb
from utils import set_state, get_state, clear_state, entities_to_json, entities_from_json, parse_prize_details, premium

async def handle_post_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await _require_admin(update, context, 'post'):
        return
    parts = q.data.split(':')
    if parts[1] == 'cancel':
        clear_state(q.from_user.id, q.message.chat_id)
        await q.edit_message_text('عملیات لغو شد.')

async def handle_post_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    st = get_state(update.effective_user.id, update.message.chat_id)
    if not st or st['state'] != 'post_wait_media':
        return
    if not await _require_admin(update, context, 'post'):
        return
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
        return
    set_state(update.effective_user.id, update.message.chat_id, 'post_wait_caption',
              channel_pk=st['channel_pk'], media_file_id=media_file_id, media_type=media_type)
    await msg.reply_text('عکس سیو شد ✅\nلطفا کپشن خود را بفرستید (پشتیبانی از ایموجی های پریموم).')

async def handle_contest_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not await _require_admin(update, context, 'lottery'):
        await q.answer('دسترسی ندارید.', show_alert=True)
        return
    await q.answer()
    parts = q.data.split(':')
    action = parts[1]

    if action == 'type':
        if parts[2] == 'comment_off':
            await q.answer('این گزینه غیرفعال است.', show_alert=True)
            return
        cid = int(parts[3])
        set_state(q.from_user.id, q.message.chat_id, 'contest_wait_prize_type', contest_id=cid)
        await q.edit_message_text('جوایز شما چگونه است؟', reply_markup=prize_type_kb(cid))
        return

    if action == 'prize':
        ptype = parts[2]
        cid = int(parts[3])
        if ptype == 'equal':
            set_state(q.from_user.id, q.message.chat_id, 'contest_wait_equal_count', contest_id=cid, prize_type='equal')
            await q.edit_message_text('تعداد برندگان جایزه برابر را وارد کنید:')
        else:
            set_state(q.from_user.id, q.message.chat_id, 'contest_wait_diff_details', contest_id=cid, prize_type='different')
            await q.edit_message_text('جوایز متفاوت چه تعداد است؟ و چند شخص برنده هرکدام می‌شوند؟\nمثال: 2-3-6')
        return

    if action == 'confirm':
        decision = parts[2]
        cid = int(parts[3])
        if decision == 'no':
            clear_state(q.from_user.id, q.message.chat_id)
            await q.edit_message_text('عملیات لغو شد.')
            return
        await _publish_contest(q, context, cid)
        return

async def handle_contest_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    uid, chat_id = update.effective_user.id, update.message.chat_id
    st = get_state(uid, chat_id)
    if not st:
        return
    state = st['state']

    if state == 'post_wait_caption':
        if not await _require_admin(update, context, 'post'):
            return
        msg = update.message
        if not (msg.text or msg.caption):
            await msg.reply_text('لطفا کپشن خود را به صورت متن ارسال کنید.')
            return
        caption = msg.text or msg.caption or ''
        ents = msg.entities or msg.caption_entities
        ents_json = entities_to_json(ents)
        contest_id, code = await db.create_contest(
            st['channel_pk'], st['media_file_id'], st['media_type'], caption, ents_json,
            None, None, None, uid,
        )
        from datetime import datetime as _dt
        await db.set_game_setting('contest_started_at', _dt.now().isoformat())
        set_state(uid, chat_id, 'contest_wait_type', contest_id=contest_id, code=code)
        await msg.reply_text('کپشن ذخیره شد ✅\nمیخواهید چه مسابقه‌ای برگزار کنید؟', reply_markup=contest_type_kb(contest_id))
        return

    if state == 'contest_wait_equal_count':
        if not await _require_admin(update, context, 'lottery'):
            return
        try:
            n = int(update.message.text.strip())
            if n <= 0:
                raise ValueError
        except (ValueError, AttributeError):
            await update.message.reply_text('عدد نامعتبر.')
            return
        await db._set_prize(st['contest_id'], 'equal', json.dumps({'type': 'equal', 'count': n}))
        set_state(uid, chat_id, 'contest_wait_minutes', contest_id=st['contest_id'], prize_type='equal', prize_json=json.dumps({'type': 'equal', 'count': n}))
        await update.message.reply_text('مسابقه چند ساعت فعال باشد؟ به دقیقه وارد کنید.')
        return

    if state == 'contest_wait_diff_details':
        if not await _require_admin(update, context, 'lottery'):
            return
        prize = parse_prize_details('different', update.message.text or '')
        if not prize:
            await update.message.reply_text('فرمت نامعتبر. مثال: 2-3-6')
            return
        pj = json.dumps(prize)
        await db._set_prize(st['contest_id'], 'different', pj)
        set_state(uid, chat_id, 'contest_wait_minutes', contest_id=st['contest_id'], prize_type='different', prize_json=pj)
        await update.message.reply_text('مسابقه چند ساعت فعال باشد؟ به دقیقه وارد کنید.')
        return

    if state == 'contest_wait_minutes':
        if not await _require_admin(update, context, 'lottery'):
            return
        try:
            minutes = int(update.message.text.strip())
            if minutes <= 0:
                raise ValueError
        except (ValueError, AttributeError):
            await update.message.reply_text('عدد نامعتبر.')
            return
        end_time = (datetime.utcnow() + timedelta(minutes=minutes)).isoformat()
        await db._set_end_time(st['contest_id'], end_time)
        c = await db.get_contest(st['contest_id'])
        ents = entities_from_json(c[6])
        prize = json.loads(c[8])
        if prize['type'] == 'equal':
            prize_txt = f"برابر ({prize['count']})"
        else:
            prize_txt = f"متفاوت: {prize['groups']}-{prize['per_group']}-{prize['total']}"
        try:
            if c[4] == 'photo':
                await context.bot.send_photo(chat_id, c[3], caption=c[5], caption_entities=ents)
            elif c[4] == 'video':
                await context.bot.send_video(chat_id, c[3], caption=c[5], caption_entities=ents)
            elif c[4] == 'animation':
                await context.bot.send_animation(chat_id, c[3], caption=c[5], caption_entities=ents)
            else:
                await context.bot.send_document(chat_id, c[3], caption=c[5], caption_entities=ents)
        except Exception as e:
            await update.message.reply_text(f'ارسال پیش‌نمایش خطا: {e}')
        channels = await db.get_contest_channels(st['contest_id'])
        ch_names = []
        for ch_pk, _ in channels:
            ch = await db.get_channel(ch_pk)
            if ch:
                ch_names.append(ch[3] or ch[2])
        ch_list = '\n'.join(f'• {name}' for name in ch_names) if ch_names else 'کانال اصلی'
        await update.message.reply_text(
            f'چک لیست نهایی ارسال شد.\nتایم = {minutes} دقیقه\nجایزه = {prize_txt}\nکانال‌های ارسال:\n{ch_list}\nآیا تایید می‌کنید؟',
            reply_markup=confirm_kb(st['contest_id']),
        )
        clear_state(uid, chat_id)
        return

async def _publish_contest(q, context, contest_id):
    c = await db.get_contest(contest_id)
    ents = entities_from_json(c[6])
    join_count = 0
    me = await context.bot.get_me()
    kb = join_channel_kb(contest_id, join_count, me.username)
    
    channels = await db.get_contest_channels(contest_id)
    if not channels:
        # Fallback to single channel
        channels = [(c[2], 0)]
        
    for ch_pk, _ in channels:
        ch = await db.get_channel(ch_pk)
        if not ch:
            continue
        try:
            if c[4] == 'photo':
                m = await context.bot.send_photo(ch[1], c[3], caption=c[5], caption_entities=ents, reply_markup=kb)
            elif c[4] == 'video':
                m = await context.bot.send_video(ch[1], c[3], caption=c[5], caption_entities=ents, reply_markup=kb)
            elif c[4] == 'animation':
                m = await context.bot.send_animation(ch[1], c[3], caption=c[5], caption_entities=ents, reply_markup=kb)
            else:
                m = await context.bot.send_document(ch[1], c[3], caption=c[5], caption_entities=ents, reply_markup=kb)
            if len(channels) == 1:
                await db.set_contest_message(contest_id, m.message_id)
            await db.update_contest_channel_message(contest_id, ch_pk, m.message_id)
        except Exception as e:
            await q.message.reply_text(f'خطا در ارسال به کانال {ch[3]}: {e}')
            
    await q.edit_message_text(
        f'مسابقه انجام شد ✅\nپست به تمام کانال‌های هدف ارسال گشت و نمایشگر ربات و مسابقه فعال شد.\nکد مسابقه: {c[1]}'
    )
    _schedule_end(context, contest_id, c[9])

def _schedule_end(context, contest_id, end_time_iso):
    try:
        end_dt = datetime.fromisoformat(end_time_iso)
    except Exception:
        return
    delay = (end_dt - datetime.utcnow()).total_seconds()
    if delay < 0:
        delay = 0

    async def _job():
        await asyncio.sleep(delay)
        await _finalize_contest(context, contest_id, auto=True)

    asyncio.create_task(_job())

async def _send_long(chat_id, context, text, limit=4000):
    for i in range(0, len(text), limit):
        await context.bot.send_message(chat_id, text[i:i + limit])

async def _finalize_contest(context, contest_id, auto=False, admin_chat=None):
    c = await db.get_contest(contest_id)
    if not c or c[12] != 'active':
        return
    parts = await db.list_participants(contest_id)
    import db as _db
    pool = []
    for p in parts:
        if not await _db.is_user_banned(p[0]):
            pool.append({'user_id': p[0], 'username': p[1], 'first_name': p[2]})
    prize = json.loads(c[8]) if c[8] else {'type': 'equal', 'count': 0}
    if not prize:
        prize = {'type': 'equal', 'count': 0}
    ref_counts = {}
    async with aiosqlite.connect(db.DB_PATH) as d:
        async with d.execute('SELECT referrer_id, COUNT(*) FROM referrals WHERE contest_id=? GROUP BY referrer_id', (contest_id,)) as cur:
            for row in await cur.fetchall():
                ref_counts[row[0]] = row[1]
    if pool:
        total_winners = prize.get('count', 0) if prize['type'] == 'equal' else prize.get('total', 0)
        total_winners = min(total_winners, len(pool))
        selected = []
        selected_ids = set()
        weighted_pool = []
        for p in pool:
            weight = 1 + ref_counts.get(p['user_id'], 0) * 10
            weighted_pool.extend([p] * weight)
        random.shuffle(weighted_pool)
        for p in weighted_pool:
            if p['user_id'] not in selected_ids:
                selected.append(p)
                selected_ids.add(p['user_id'])
            if len(selected) >= total_winners:
                break
        if prize['type'] == 'equal':
            winner_groups = [('برندگان', selected)]
        else:
            groups = []
            idx = 0
            for g in range(prize['groups']):
                chunk = selected[idx:idx + prize['per_group']]
                groups.append((f'دست {g + 1}', chunk))
                idx += prize['per_group']
            winner_groups = groups
    else:
        winner_groups = []
    winners_data = []
    for title, group in winner_groups:
        winners_data.append({'title': title, 'users': group})
    await db.finish_contest(contest_id, json.dumps(winners_data))

    lines = [f'مسابقه کد {c[1]} تمام شد ✅']
    for g in winners_data:
        lines.append(f'\n{g["title"]}:')
        for u in g['users']:
            uname = f'@{u["username"]}' if u['username'] else '-'
            lines.append(f'• {uname} - {u["first_name"]} - {u["user_id"]}')
    msg = '\n'.join(lines) if winners_data else f'مسابقه کد {c[1]} تمام شد. هیچ شرکت‌کننده‌ای وجود ندارد.'

    recipients = [admin_chat] if admin_chat else await db.all_admins()
    for a in recipients:
        try:
            await _send_long(a, context, msg)
        except Exception:
            pass

    try:
        me = await context.bot.get_me()
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton('مسابقه به پایان رسید', callback_data=f'join:join:{contest_id}', api_kwargs={'style': 'danger'})],
            [InlineKeyboardButton(f'تعداد شرکت‌کنندگان: {len(pool)}', callback_data=f'join:count:{contest_id}', api_kwargs={'style': 'primary'})],
            [InlineKeyboardButton('افزایش شانس پیروزی', url=f'https://t.me/{me.username}?start=boost_{contest_id}', api_kwargs={'style': 'success'})],
        ])
        
        channels = await db.get_contest_channels(contest_id)
        if not channels:
            ch = await db.get_channel(c[2])
            if c[14] and ch:
                await context.bot.edit_message_reply_markup(ch[1], c[14], reply_markup=kb)
        else:
            for ch_pk, msg_id in channels:
                if not msg_id:
                    continue
                ch = await db.get_channel(ch_pk)
                if not ch:
                    continue
                try:
                    await context.bot.edit_message_reply_markup(ch[1], msg_id, reply_markup=kb)
                except Exception:
                    pass
    except Exception:
        pass

async def handle_lottery_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not await _require_admin(update, context, 'lottery'):
        await q.answer('دسترسی ندارید.', show_alert=True)
        return
    await q.answer()
    parts = q.data.split(':')
    action = parts[1]

    if action == 'view':
        cid = int(parts[2])
        c = await db.get_contest(cid)
        ch = await db.get_channel(c[2])
        try:
            members = await context.bot.get_chat_member_count(ch[1])
        except Exception:
            members = 0
        try:
            end_dt = datetime.fromisoformat(c[9]) if c[9] else None
            remaining = int((end_dt - datetime.utcnow()).total_seconds() // 60) if end_dt else 0
            remaining = max(remaining, 0)
        except Exception:
            remaining = 0
        n = await db.count_participants(cid)
        prize = json.loads(c[8]) if c[8] else {'type': 'equal', 'count': 0}
        if prize['type'] == 'equal':
            prize_txt = f"برابر ({prize['count']})"
        else:
            prize_txt = f"{prize['groups']}-{prize['per_group']}-{prize['total']}"
        from keyboards import lottery_actions_kb
        await q.edit_message_text(
            f'نام کانال: {ch[3]}\nاعضا: {members}\nمسابقه فعال شده دارای {remaining} دقیقه تایم میباشد.\nدقیقه باقی مانده: {remaining}\nتعداد افراد شرکت کرده: {n}\nمقدار جوایز: {prize_txt}',
            reply_markup=lottery_actions_kb(cid),
        )
        return

    if action == 'db':
        cid = int(parts[2])
        rows = await db.list_participants(cid)
        lines = []
        for i, r in enumerate(rows, 1):
            uname = f'@{r[1]}' if r[1] else '-'
            lines.append(f'{i}) {uname} - {r[2]} - {r[0]}')
        text = '\n'.join(lines) if lines else 'لیست خالی است.'
        await _send_long(q.message.chat_id, context, text)
        await q.answer('ارسال شد.', show_alert=True)
        return

    if action == 'top':
        cid = int(parts[2])
        async with aiosqlite.connect(db.DB_PATH) as d:
            async with d.execute(
                'SELECT r.referrer_id, p.username, p.first_name, COUNT(*) as cnt FROM referrals r JOIN participants p ON p.user_id=r.referrer_id AND p.contest_id=r.contest_id WHERE r.contest_id=? GROUP BY r.referrer_id ORDER BY cnt DESC',
                (cid,)
            ) as cur:
                leaders = await cur.fetchall()
        if not leaders:
            await q.answer('هیچ دعوتی ثبت نشده.', show_alert=True)
            return
        lines = []
        for i, r in enumerate(leaders, 1):
            ref_id, ref_uname, ref_fname, score = r
            uname = f'@{ref_uname}' if ref_uname else '-'
            lines.append(f'{i}) نام: {ref_fname} | یوزرنیم: {uname} | ایدی: {ref_id} | امتیاز: {score}\n')
            async with aiosqlite.connect(db.DB_PATH) as d:
                async with d.execute('SELECT referred_id, name FROM referrals WHERE contest_id=? AND referrer_id=?', (cid, ref_id)) as cur:
                    invited = await cur.fetchall()
            for inv in invited:
                lines.append(f'    - {inv[1]} (ID: {inv[0]})')
            lines.append('\n' + '-'*30 + '\n')
        text = '\n'.join(lines)
        import io
        file = io.BytesIO(text.encode('utf-8'))
        file.name = f'top_users_{cid}.txt'
        await context.bot.send_document(q.message.chat_id, document=file, filename=file.name)
        await q.answer('ارسال شد.', show_alert=True)
        return

    if action == 'end':
        cid = int(parts[2])
        from keyboards import end_confirm_kb
        await q.edit_message_text('آیا پایان قرعه کشی را تایید می‌کنید؟', reply_markup=end_confirm_kb(cid))
        return

    if action == 'end_yes':
        cid = int(parts[2])
        await _finalize_contest(context, cid, auto=False, admin_chat=q.message.chat_id)
        await q.edit_message_text('قرعه کشی پایان یافت و لیست برندگان ارسال شد.')
        return
