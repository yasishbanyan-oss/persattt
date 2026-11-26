"""Daily missions engine.

- 12-hour cycles (00:00-12:00 and 12:00-24:00 local time).
- Each mission is worth 5 points, awarded once per completed cycle.
- Progress is derived from real bot-observed events where possible
  (group messages, channel comments, reactions) and AI-verified for
  screenshot-only / forward-only / sticker missions.
- When a cycle expires the mission resets to the NEXT mission in the
  rotation and partial progress is dropped (no carry-over).
"""
import hashlib
import logging
from datetime import datetime, timedelta
from typing import Optional

import aiosqlite

import ai
import points
from db import DB_PATH
from utils import premium

logger = logging.getLogger(__name__)

MISSION_POINTS = 5
CYCLE_HOURS = 12

# Mission keys and their target progress. Each is worth MISSION_POINTS.
MISSION_DEFS = [
    {
        'key': 'react_5_posts',
        'target': 5,
        'title': 'رو پنج پست اخیر چنل ری‌اکشن بزن و شات بده',
        'hint': 'روی ۵ پست آخر کانال ری‌اکشن بزن؛ ربات با ادمین بودنش ری‌اکشن‌ها را چک می‌کند.',
        'mode': 'reaction_channel',
        'channel': 'darktor',
    },
    {
        'key': 'poll_comment_like',
        'target': 1,
        'title': 'برای نظرسنجی روزانه کامنت بگذار، لایک کن و شات بده',
        'hint': 'زیر پست نظرسنجی کامنت معتبر بگذار و روی کامنت‌های دیگران لایک بزن.',
        'mode': 'comment_plus_reaction',
    },
    {
        'key': 'group_chat_50',
        'target': 50,
        'title': '۵۰ چت واقعی داخل گروه انجام بده (اسپم حساب نیست)',
        'hint': 'پیام‌های واقعی و غیرتکراری در گروه بفرست؛ ربات با هوش مصنوعی اسپم را فیلتر می‌کند.',
        'mode': 'group_messages',
        'chat_group': 'main',
    },
    {
        'key': 'comment_3_photo_posts',
        'target': 3,
        'title': 'زیر ۳ پست آخر کانال (دارای عکس) کامنت حمایتی بگذار و ری‌اکشن بزن، شات بده',
        'hint': 'زیر پست‌های عکس‌دار کانال کامنت حمایتی بگذار و ری‌اکشن بزن.',
        'mode': 'comment_plus_reaction',
    },
    {
        'key': 'forward_5_to_10',
        'target': 5,
        'title': '۵ تا از پست‌های کانال را به ۱۰ نفر از دوستانت فوروارد کن، شات بده',
        'hint': '۵ پست کانال را برای دوستانت فوروارد کن و شات بفرست.',
        'mode': 'screenshot',
    },
    {
        'key': 'react_7_mafioso',
        'target': 7,
        'title': 'روی هفت پست اخیر DarktorMafioso ری‌اکشن بزن',
        'hint': 'روی ۷ پست آخر کانال مافیوسو ری‌اکشن بزن.',
        'mode': 'reaction_channel',
        'channel': 'mafioso',
    },
    {
        'key': 'contest_love_comment',
        'target': 1,
        'title': 'زیر پست مسابقه یه متن دلی تایپ کن',
        'hint': 'زیر پست مسابقه یک کامنت دلی و واقعی بنویس.',
        'mode': 'comment_contest',
    },
    {
        'key': 'like_25_contest_comments',
        'target': 25,
        'title': 'کامنت دلی ۲۵ نفر رو زیر پست مسابقه لایک کن',
        'hint': '۲۵ کامنت زیر پست مسابقه را لایک کن و اسکرین‌شات بفرست (API تلگرام لایک کامنت‌ها را به ربات گزارش نمی‌دهد).',
        'mode': 'screenshot',
    },
    {
        'key': 'feedback_to_channel',
        'target': 1,
        'title': 'نقد و انتقادات و پیشنهاداتت رو به کانال ما بفرست',
        'hint': 'یک پیام نقد/پیشنهاد واقعی در گروه یا کانال بفرست.',
        'mode': 'feedback',
    },
    {
        'key': 'sticker_sponsor',
        'target': 1,
        'title': 'یه استیکر توی گپ اسپانسر ارسال کن',
        'hint': 'یک استیکر در گروه اسپانسر بفرست.',
        'mode': 'sticker',
    },
    {
        'key': 'group_100_messages',
        'target': 100,
        'title': 'امروز ۱۰۰ پیام واقعی و بدون اسپم تو گروه بفرست',
        'hint': '۱۰۰ پیام واقعی و غیرتکراری در گروه بفرست.',
        'mode': 'group_messages',
        'chat_group': 'main',
    },
    {
        'key': 'gameplay_to_mafioso',
        'target': 1,
        'title': 'برای مافیوسو تی‌وی گیم‌پلی ارسال کن',
        'hint': 'یک ویدیو/عکس گیم‌پلی برای کانال مافیوسو تی‌وی بفرست.',
        'mode': 'screenshot',
    },
]

MISSION_BY_KEY = {m['key']: m for m in MISSION_DEFS}


def _cycle_start(now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now()
    if now.hour < CYCLE_HOURS:
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    return now.replace(hour=CYCLE_HOURS, minute=0, second=0, microsecond=0)


def _cycle_id(start: datetime) -> str:
    return start.strftime('%Y-%m-%dT%H')


def _next_cycle_start(start: datetime) -> datetime:
    return start + timedelta(hours=CYCLE_HOURS)


def _seconds_left(start: datetime) -> int:
    nxt = _next_cycle_start(start)
    return max(0, int((nxt - datetime.now()).total_seconds()))


def _fmt_hms(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f'{h} ساعت و {m} دقیقه و {s} ثانیه'


async def init_missions_schema():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(
            '''
CREATE TABLE IF NOT EXISTS missions_state (
    user_id INTEGER PRIMARY KEY,
    mission_key TEXT NOT NULL,
    cycle_start TIMESTAMP,
    progress INTEGER DEFAULT 0,
    completed INTEGER DEFAULT 0,
    completed_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS missions_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    mission_key TEXT NOT NULL,
    cycle_id TEXT NOT NULL,
    event_key TEXT UNIQUE,
    weight INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_me_user ON missions_events(user_id);
CREATE TABLE IF NOT EXISTS missions_review (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    mission_key TEXT NOT NULL,
    cycle_id TEXT NOT NULL,
    file_id TEXT,
    caption TEXT,
    review_chat_id INTEGER,
    review_msg_id INTEGER,
    status TEXT DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    decided_by INTEGER,
    decided_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_mr_status ON missions_review(status);
'''
        )
        await db.commit()


async def _rotate_for_cycle_async(user_id: int, cycle_start: datetime) -> str:
    """Sequential per-user rotation across 12h cycles.

    The next mission is always the one after the user's previous mission in
    MISSION_DEFS. If no previous state exists, pick a stable starting index
    derived from the user id (so different users start at different missions).
    """
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT mission_key FROM missions_state WHERE user_id=?', (user_id,)
        ) as cur:
            row = await cur.fetchone()
    n = len(MISSION_DEFS)
    if not row:
        idx = user_id % n
        return MISSION_DEFS[idx]['key']
    prev_key = row[0]
    idx = next((i for i, m in enumerate(MISSION_DEFS) if m['key'] == prev_key), 0)
    return MISSION_DEFS[(idx + 1) % n]['key']


def _rotate_for_cycle(user_id: int, cycle_id: str) -> str:
    """Synchronous deterministic fallback (stable per user+cycle) used only if
    the async sequential rotation has no prior state."""
    h = hashlib.sha256(f'{user_id}:{cycle_id}'.encode('utf-8')).hexdigest()
    idx = int(h[:8], 16) % len(MISSION_DEFS)
    return MISSION_DEFS[idx]['key']


async def _reset_state(user_id: int, mission_key: str, cycle_start: datetime):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO missions_state(user_id, mission_key, cycle_start, progress, completed, completed_at) '
            'VALUES(?,?,?,0,0,NULL) '
            'ON CONFLICT(user_id) DO UPDATE SET mission_key=excluded.mission_key, cycle_start=excluded.cycle_start, '
            'progress=0, completed=0, completed_at=NULL',
            (user_id, mission_key, cycle_start.isoformat()),
        )
        await db.commit()


async def _ensure_state(user_id: int) -> tuple[str, datetime, int, int]:
    """Return (mission_key, cycle_start, progress, completed) for the current cycle.

    On cycle expiry we rotate to the next mission and DROP partial progress
    (mission restarts at 0 for the new cycle)."""
    now_start = _cycle_start()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT mission_key, cycle_start, progress, completed FROM missions_state WHERE user_id=?',
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
    if not row:
        mission_key = await _rotate_for_cycle_async(user_id, now_start)
        await _reset_state(user_id, mission_key, now_start)
        return mission_key, now_start, 0, 0
    mission_key, cycle_start_str, progress, completed = row
    try:
        cycle_start = datetime.fromisoformat(cycle_start_str) if cycle_start_str else now_start
    except Exception:
        cycle_start = now_start
    if cycle_start != now_start:
        new_key = await _rotate_for_cycle_async(user_id, now_start)
        await _reset_state(user_id, new_key, now_start)
        return new_key, now_start, 0, 0
    return mission_key, cycle_start, int(progress or 0), int(completed or 0)


async def get_current(user_id: int) -> dict:
    """Return the current mission info for rendering."""
    mission_key, cycle_start, progress, completed = await _ensure_state(user_id)
    m = MISSION_BY_KEY.get(mission_key, MISSION_DEFS[0])
    target = m['target'] or 1
    pct = 100 if completed else min(100, int(round(progress * 100 / target)))
    return {
        'key': mission_key,
        'mission': m,
        'progress': progress,
        'target': target,
        'percent': pct,
        'completed': bool(completed),
        'seconds_left': _seconds_left(cycle_start),
    }


async def _bump_progress(user_id: int, mission_key: str, weight: int = 1) -> bool:
    """Increment progress for the current cycle. Returns True if mission just completed."""
    now_start = _cycle_start()
    cycle_id = _cycle_id(now_start)
    target = MISSION_BY_KEY[mission_key]['target']
    await _ensure_state(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT progress, completed, cycle_start, mission_key FROM missions_state WHERE user_id=?',
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return False
        progress, completed, cycle_start_str, stored_key = row
        try:
            cycle_start = datetime.fromisoformat(cycle_start_str) if cycle_start_str else now_start
        except Exception:
            cycle_start = now_start
        if cycle_start != now_start or stored_key != mission_key:
            return False
        if int(completed or 0) == 1:
            return False
        new_progress = min(target, int(progress or 0) + weight)
        just_completed = new_progress >= target
        if not just_completed:
            await db.execute(
                'UPDATE missions_state SET progress=?, completed=0, completed_at=NULL WHERE user_id=?',
                (new_progress, user_id),
            )
            await db.commit()
            return False
        # Award points FIRST (idempotent), then mark complete only if the award is
        # granted now or was granted previously (event exists). Do NOT mark complete
        # merely because the daily cap blocked the award; otherwise the user silently
        # loses the reward for that cycle. Instead, cap the progress just below target.
        awarded = await points.add_points(
            user_id,
            MISSION_POINTS,
            'mission_complete',
            activity_type='mission',
            event_key=f'mission:{mission_key}:{cycle_id}:{user_id}',
        )
        event_exists = await _mission_event_exists(user_id, mission_key, cycle_id)
        if not awarded and not event_exists:
            # Blocked by daily cap or transient DB failure; keep at target-1 so user can retry.
            await db.execute(
                'UPDATE missions_state SET progress=?, completed=0, completed_at=NULL WHERE user_id=?',
                (max(0, target - 1), user_id),
            )
            await db.commit()
            return False
        await db.execute(
            'UPDATE missions_state SET progress=?, completed=1, completed_at=? WHERE user_id=?',
            (target, datetime.now().isoformat(), user_id),
        )
        await db.commit()
    return awarded


async def _mission_event_exists(user_id: int, mission_key: str, cycle_id: str) -> bool:
    """True if a mission_complete reward event already exists for this cycle."""
    key = f'mission:{mission_key}:{cycle_id}:{user_id}'
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT 1 FROM point_transactions WHERE event_key=? LIMIT 1', (key,)) as cur:
            return await cur.fetchone() is not None


async def enqueue_review(user_id: int, mission_key: str, cycle_id: str, file_id: str, caption: str) -> int:
    """Insert a pending review row; returns row id."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            'INSERT INTO missions_review(user_id, mission_key, cycle_id, file_id, caption, status) '
            "VALUES(?,?,?,?,?, 'pending')",
            (user_id, mission_key, cycle_id, file_id, caption),
        )
        await db.commit()
        return cur.lastrowid


async def attach_review_message(review_id: int, chat_id: int, message_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'UPDATE missions_review SET review_chat_id=?, review_msg_id=? WHERE id=?',
            (chat_id, message_id, review_id),
        )
        await db.commit()


async def get_review(review_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT id, user_id, mission_key, cycle_id, file_id, caption, status, review_chat_id, review_msg_id FROM missions_review WHERE id=?',
            (review_id,),
        ) as cur:
            return await cur.fetchone()


async def decide_review(review_id: int, approve: bool, reviewer_id: int) -> dict:
    """Atomically decide a pending review. Approve awards the mission reward once."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, mission_key, cycle_id, status FROM missions_review WHERE id=?",
            (review_id,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return {'ok': False, 'reason': 'درخواست یافت نشد.'}
        user_id, mission_key, cycle_id, status = row
        if status != 'pending':
            return {'ok': False, 'reason': 'این درخواست قبلاً بررسی شده است.'}
        await db.execute(
            "UPDATE missions_review SET status=?, decided_by=?, decided_at=CURRENT_TIMESTAMP WHERE id=?",
            ('approved' if approve else 'rejected', reviewer_id, review_id),
        )
        await db.commit()
    if not approve:
        return {'ok': True, 'approved': False, 'user_id': user_id, 'mission_key': mission_key}
    # Approve path: award once via idempotent event_key.
    m = MISSION_BY_KEY.get(mission_key)
    if not m:
        return {'ok': False, 'reason': 'مأموریت نامعتبر است.'}
    target = m['target'] or 1
    ok = await points.add_points(
        user_id,
        MISSION_POINTS,
        'mission_complete',
        activity_type='mission',
        event_key=f'mission:{mission_key}:{cycle_id}:{user_id}',
    )
    already = await _mission_event_exists(user_id, mission_key, cycle_id)
    if not ok and not already:
        return {'ok': False, 'reason': 'پاداش به سقف روزانه خورده است.'}
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'UPDATE missions_state SET progress=?, completed=1, completed_at=? WHERE user_id=?',
            (target, datetime.now().isoformat(), user_id),
        )
        await db.commit()
    return {'ok': True, 'approved': True, 'user_id': user_id, 'mission_key': mission_key}


async def record_event(user_id: int, mission_key: str, event_key: str, weight: int = 1) -> bool:
    """Record a mission-qualifying event idempotently; bumps progress if new."""
    now_start = _cycle_start()
    cycle_id = _cycle_id(now_start)
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO missions_events(user_id, mission_key, cycle_id, event_key, weight) '
                'VALUES(?,?,?,?,?)',
                (user_id, mission_key, cycle_id, event_key, weight),
            )
            await db.commit()
        except aiosqlite.IntegrityError:
            return False
    return await _bump_progress(user_id, mission_key, weight)


def _channel_matches(m: dict, channel_id: int) -> bool:
    from config import DARKTOR_CHANNEL_ID, MAFIOSO_CHANNEL_ID
    if not (DARKTOR_CHANNEL_ID or MAFIOSO_CHANNEL_ID):
        return True
    which = m.get('channel')
    if which == 'darktor':
        return bool(DARKTOR_CHANNEL_ID) and channel_id == DARKTOR_CHANNEL_ID
    if which == 'mafioso':
        return bool(MAFIOSO_CHANNEL_ID) and channel_id == MAFIOSO_CHANNEL_ID
    return channel_id in {DARKTOR_CHANNEL_ID, MAFIOSO_CHANNEL_ID}


def _group_matches(m: dict, chat_id: int) -> bool:
    from config import MAIN_GROUP_ID, SPONSOR_GROUP_ID
    if not (MAIN_GROUP_ID or SPONSOR_GROUP_ID):
        return True
    which = m.get('chat_group')
    if which == 'sponsor':
        return bool(SPONSOR_GROUP_ID) and chat_id == SPONSOR_GROUP_ID
    if which == 'main':
        return bool(MAIN_GROUP_ID) and chat_id == MAIN_GROUP_ID
    return chat_id in {MAIN_GROUP_ID, SPONSOR_GROUP_ID}


async def on_group_message(user_id: int, chat_id: int, message_id: int, text: str) -> Optional[str]:
    """Advance group-chat missions. Returns completed mission title or None."""
    current_key, _, _, _ = await _ensure_state(user_id)
    notice = None
    for m in MISSION_DEFS:
        if m['mode'] != 'group_messages':
            continue
        if not _group_matches(m, chat_id):
            continue
        completed = await record_event(
            user_id,
            m['key'],
            event_key=f'gm:{m["key"]}:{chat_id}:{message_id}',
            weight=1,
        )
        if completed and current_key == m['key']:
            notice = m['title']
    return notice


async def on_sticker(user_id: int, chat_id: int, message_id: int) -> Optional[str]:
    """Advance sticker missions (sticker in sponsor/target group)."""
    current_key, _, _, _ = await _ensure_state(user_id)
    notice = None
    for m in MISSION_DEFS:
        if m['mode'] != 'sticker':
            continue
        if not _group_matches(m, chat_id):
            continue
        completed = await record_event(
            user_id,
            m['key'],
            event_key=f'st:{m["key"]}:{chat_id}:{message_id}',
            weight=1,
        )
        if completed and current_key == m['key']:
            notice = m['title']
    return notice


async def on_channel_comment(user_id: int, channel_id: int, message_id: int, text: str, has_reaction: bool = False) -> Optional[str]:
    """Advance comment/feedback missions. Each comment advances only its matching mission.

    For 'comment_plus_reaction' missions BOTH a valid comment AND a verified
    reaction are required. If the reaction cannot be confirmed (has_reaction is
    False), the comment is recorded but progress is NOT advanced, so the mission
    cannot complete on the comment alone.
    """
    current_key, _, _, _ = await _ensure_state(user_id)
    notice = None
    for m in MISSION_DEFS:
        if m['mode'] not in ('comment_plus_reaction', 'comment_contest', 'feedback'):
            continue
        if not _channel_matches(m, channel_id):
            continue
        # Require reaction for comment_plus_reaction missions.
        if m['mode'] == 'comment_plus_reaction' and not has_reaction:
            continue
        completed = await record_event(
            user_id,
            m['key'],
            event_key=f'cc:{user_id}:{m["key"]}:{channel_id}:{message_id}',
            weight=1,
        )
        if completed and current_key == m['key']:
            notice = m['title']
    return notice


async def on_reaction(user_id: int, channel_id: int, message_id: int) -> Optional[str]:
    """Advance reaction missions. A reaction only counts for its target channel's mission."""
    current_key, _, _, _ = await _ensure_state(user_id)
    notice = None
    for m in MISSION_DEFS:
        if m['mode'] != 'reaction_channel':
            continue
        if not _channel_matches(m, channel_id):
            continue
        completed = await record_event(
            user_id,
            m['key'],
            event_key=f'rx:{user_id}:{m["key"]}:{channel_id}:{message_id}',
            weight=1,
        )
        if completed and current_key == m['key']:
            notice = m['title']
    return notice


async def verify_screenshot(user_id: int, file_id: str, caption: str = '', image_url: str = '') -> Optional[dict]:
    """Ask the AI whether an uploaded screenshot plausibly proves the current mission."""
    current_key, _, _, completed = await _ensure_state(user_id)
    if completed:
        return {'ok': False, 'reason': 'این مأموریت قبلاً تکمیل شده است.'}
    m = MISSION_BY_KEY.get(current_key)
    if not m:
        return None
    prompt = (
        f'MISSION PROMPT (Persian): {m["title"]}\n'
        f'MISSION HINT: {m["hint"]}\n'
        f'CAPTION: {caption[:300]}\n'
        'You are shown a Telegram screenshot. Does it plausibly prove the user '
        'completed this mission? Be fair but strict: only accept if the screenshot '
        'clearly shows the required action. Reply strict JSON: '
        '{"ok": true|false, "reason": "<short Persian reason>"}.'
    )
    try:
        raw = await ai.chat_with_system(
            'You output strict JSON only.',
            prompt,
            image_url=image_url or None,
        )
    except Exception:
        logger.exception('AI verify_screenshot failed')
        raw = None
    if not raw:
        # AI unavailable: do NOT auto-approve. Leave pending for manual review.
        return {'ok': False, 'pending_review': True, 'reason': 'بررسی هوش مصنوعی در دسترس نیست؛ در انتظار بررسی مدیر.'}
    import json as _json
    try:
        s = raw.find('{')
        e = raw.rfind('}')
        data = _json.loads(raw[s:e + 1])
        return {'ok': bool(data.get('ok')), 'reason': str(data.get('reason') or '')}
    except Exception:
        return {'ok': False, 'reason': 'پاسخ هوش مصنوعی نامعتبر بود؛ لطفاً دوباره تلاش کنید.'}


async def submit_screenshot(user_id: int, file_id: str, caption: str = '', image_url: str = '') -> dict:
    """Verify a mission screenshot and, on success, complete the mission."""
    current_key, _, _, completed = await _ensure_state(user_id)
    if completed:
        return {'completed': False, 'key': current_key, 'reason': 'این مأموریت قبلاً تکمیل شده است.'}
    verdict = await verify_screenshot(user_id, file_id, caption, image_url)
    if verdict is None:
        return {'completed': False, 'key': current_key, 'reason': 'در حال حاضر امکان بررسی معتبر وجود ندارد؛ لطفاً بعداً تلاش کنید.'}
    if verdict.get('pending_review'):
        # Persist into a real review queue (no automatic reward).
        cycle_id = _cycle_id(_cycle_start())
        review_id = await enqueue_review(user_id, current_key, cycle_id, file_id, caption)
        return {
            'completed': False,
            'key': current_key,
            'pending_review': True,
            'review_id': review_id,
            'file_id': file_id,
            'reason': verdict.get('reason') or 'در انتظار بررسی مدیر.',
        }
    if not verdict.get('ok'):
        return {'completed': False, 'key': current_key, 'reason': verdict.get('reason') or 'شات تأیید نشد.'}
    now_start = _cycle_start()
    cycle_id = _cycle_id(now_start)
    target = MISSION_BY_KEY[current_key]['target']
    # Award FIRST (idempotent by event_key). Only mark complete if the award is granted
    # or already granted previously. This prevents double-award and keeps state consistent.
    ok = await points.add_points(
        user_id,
        MISSION_POINTS,
        'mission_complete',
        activity_type='mission',
        event_key=f'mission:{current_key}:{cycle_id}:{user_id}',
    )
    already = await _mission_event_exists(user_id, current_key, cycle_id)
    if not ok and not already:
        # Daily cap or transient failure — do NOT mark complete.
        return {'completed': False, 'key': current_key, 'reason': 'پاداش این مأموریت به سقف روزانه خورده است؛ بعداً دوباره تلاش کنید.'}
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'UPDATE missions_state SET progress=?, completed=1, completed_at=? WHERE user_id=?',
            (target, datetime.now().isoformat(), user_id),
        )
        await db.commit()
    return {'completed': True, 'key': current_key, 'reason': verdict.get('reason') or ''}


async def admin_finish_mission(user_id: int, admin_id: int) -> dict:
    """Admin action: complete current mission and award points. Idempotent.

    Returns {'ok': bool, 'reward': int, 'reason': str}.
    """
    mission_key, cycle_start, progress, completed = await _ensure_state(user_id)
    if int(completed or 0) == 1:
        return {'ok': False, 'reason': 'این مأموریت قبلاً تکمیل شده است.'}
    cycle_id = _cycle_id(cycle_start)
    awarded = await points.add_points(
        user_id,
        MISSION_POINTS,
        'mission_complete',
        activity_type='mission',
        event_key=f'mission:{mission_key}:{cycle_id}:{user_id}',
    )
    already = await _mission_event_exists(user_id, mission_key, cycle_id)
    if not awarded and not already:
        return {'ok': False, 'reason': 'پاداش به سقف روزانه خورده یا پرداخت ناموفق بود.'}
    m = MISSION_BY_KEY.get(mission_key, MISSION_DEFS[0])
    target = m['target'] or 1
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'UPDATE missions_state SET progress=?, completed=1, completed_at=? WHERE user_id=?',
            (target, datetime.now().isoformat(), user_id),
        )
        await db.commit()
    return {'ok': True, 'reward': MISSION_POINTS, 'mission_key': mission_key}


async def admin_replace_mission(user_id: int, admin_id: int) -> dict:
    """Admin action: replace the user's mission with the next one (no reward).

    Returns {'ok': bool, 'old_title': str, 'new_title': str, 'reason': str}.
    """
    mission_key, cycle_start, progress, completed = await _ensure_state(user_id)
    old_m = MISSION_BY_KEY.get(mission_key, MISSION_DEFS[0])
    # Pick the next mission in rotation (may differ from current).
    new_key = await _rotate_for_cycle_async(user_id, cycle_start)
    if new_key == mission_key:
        # Fallback: advance one step deterministically
        idx = next((i for i, m in enumerate(MISSION_DEFS) if m['key'] == mission_key), 0)
        new_key = MISSION_DEFS[(idx + 1) % len(MISSION_DEFS)]['key']
    new_m = MISSION_BY_KEY.get(new_key)
    if not new_m:
        return {'ok': False, 'reason': 'مأموریت جایگزین مناسب پیدا نشد.'}
    # Reset to the new mission with zero progress (no reward for old).
    await _reset_state(user_id, new_key, cycle_start)
    return {
        'ok': True,
        'old_title': old_m['title'],
        'new_title': new_m['title'],
        'mission_key': new_key,
    }


async def render_mission_text(user_id: int) -> str:
    """Render the mission card in the required Persian design."""
    info = await get_current(user_id)
    m = info['mission']
    pct = info['percent']
    seconds_left = info['seconds_left']

    header = '⚓️ <b>ماموریت اکنون شما:</b>\n\n'
    title_line = f'🎯 {m["title"]}\n'
    if info['completed']:
        return (
            header + title_line + '\n'
            f'ماموریت فعلیت به اتمام رسیده! {premium("💎")}\n\n'
            f'{_fmt_hms(seconds_left)} دیگه تا ماموریت بعدی مونده! 🌟\n\n'
            '😌 منتظر باش.'
        )
    return (
        header
        + title_line
        + f'\n🔦 میزان پیشرفت ماموریت: {pct}%\n\n'
        + '⏰ زمان باقی مانده تا ماموریت بعدی؛\n'
        + f'{_fmt_hms(seconds_left)}\n\n'
        + f'{premium("📱")} راهنما: {m["hint"]}\n'
        + f'{premium("💎")} پاداش تکمیل: {MISSION_POINTS} امتیاز'
    )


async def render_completion_message(mission_key: str) -> str:
    m = MISSION_BY_KEY.get(mission_key, {})
    title = m.get('title', '')
    return (
        '✅ <b>ماموریت تکمیل شد!</b>\n\n'
        f'🎯 {title}\n\n'
        f'{MISSION_POINTS} امتیاز به دلیل تکمیل ماموریت به شما اهدا شد.'
    )
