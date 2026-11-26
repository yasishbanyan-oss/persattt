"""Unified points engine.

All user-visible point transactions go through this module. Every write is
atomic and idempotent (each `event_key` is stored uniquely so retried events
never double-award).
"""
import logging
import time
from typing import Optional

import aiosqlite

DB_PATH = 'bot.db'
logger = logging.getLogger(__name__)

# Canonical reasons -> points. Central place so other code can't invent variants.
POINTS_REFERRAL = 10
POINTS_REFERRAL_BOOST = 50
POINTS_PER_STAR = 40
POINTS_VALID_COMMENT = 1
DAILY_TOP_REWARDS = [15, 12, 10, 8, 6]

REASON_LABELS = {
    'referral': 'دعوت دوست',
    'referral_premium': 'دعوت دوست (پریمیوم)',
    'referral_boost': 'بوست کانال توسط دعوت‌شده',
    'telegram_star': 'خرید استارز تلگرام',
    'valid_comment': 'کامنت معتبر در کانال',
    'daily_top': 'پاداش رتبه برتر روز',
    'admin_adjust': 'تنظیم دستی مدیر',
    'group_activity': 'فعالیت گروه',
}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS user_points (
    user_id INTEGER PRIMARY KEY,
    total INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS point_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    reason TEXT NOT NULL,
    activity_type TEXT,
    event_key TEXT UNIQUE,
    related_id INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_pt_user ON point_transactions(user_id);
CREATE INDEX IF NOT EXISTS idx_pt_created ON point_transactions(created_at);
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id INTEGER PRIMARY KEY,
    referrer_id INTEGER,
    is_premium INTEGER DEFAULT 0,
    premium_checked_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS star_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    charge_id TEXT UNIQUE NOT NULL,
    stars INTEGER NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS boost_rewards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    source_event TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, chat_id)
);
CREATE TABLE IF NOT EXISTS group_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    message_id INTEGER,
    text_hash TEXT,
    day TEXT NOT NULL,
    accepted INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chat_id, user_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_gm_day ON group_messages(day);
CREATE INDEX IF NOT EXISTS idx_gm_user_day ON group_messages(user_id, day);
CREATE TABLE IF NOT EXISTS daily_top_payouts (
    day TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    rank INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(day, user_id)
);
CREATE TABLE IF NOT EXISTS pending_review (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    kind TEXT NOT NULL,
    payload TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS user_warnings (
    user_id INTEGER PRIMARY KEY,
    warnings INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS comments_seen (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    text_hash TEXT NOT NULL,
    day TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, channel_id, text_hash, day)
);
CREATE INDEX IF NOT EXISTS idx_cs_user_day ON comments_seen(user_id, day);
'''


async def init_points_schema():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()


async def ensure_user(user_id: int) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR IGNORE INTO user_points(user_id, total) VALUES(?, 0)', (user_id,))
        await db.execute('INSERT OR IGNORE INTO user_profiles(user_id) VALUES(?)', (user_id,))
        await db.execute('INSERT OR IGNORE INTO user_warnings(user_id, warnings) VALUES(?, 0)', (user_id,))
        await db.commit()


async def add_warning(user_id: int, count: int = 1) -> int:
    await ensure_user(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'UPDATE user_warnings SET warnings = warnings + ?, updated_at = CURRENT_TIMESTAMP WHERE user_id=?',
            (count, user_id),
        )
        await db.commit()
        async with db.execute('SELECT warnings FROM user_warnings WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def get_warnings(user_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT warnings FROM user_warnings WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def clear_warnings(user_id: int, count: int = 999) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'UPDATE user_warnings SET warnings = MAX(0, warnings - ?), updated_at = CURRENT_TIMESTAMP WHERE user_id=?',
            (count, user_id),
        )
        await db.commit()
        async with db.execute('SELECT warnings FROM user_warnings WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def add_points(
    user_id: int,
    amount: int,
    reason: str,
    activity_type: Optional[str] = None,
    event_key: Optional[str] = None,
    related_id: Optional[int] = None,
) -> bool:
    """Atomically add `amount` points with the daily cap enforced in one transaction.

    Returns True if applied (not duplicate and not cap-blocked).
    Cap-exempt reasons: admin_adjust, telegram_star, referral_boost.
    """
    if amount == 0:
        return False
    if not event_key:
        event_key = f'{reason}:{user_id}:{int(time.time() * 1000)}:{amount}'

    cap_exempt = reason in ('admin_adjust', 'telegram_star', 'referral_boost')
    # Resolve cap state once (no side effects) so we can decide inside transaction.
    unlimited = True
    cap_removed = True
    cap_used = 0
    cap_today = ''
    POINTS_CAP = 100
    if amount > 0 and not cap_exempt:
        try:
            import verification as _v
            POINTS_CAP = _v.POINTS_CAP
            unlimited = await _v.is_within_unlimited_window()
            if not unlimited:
                cap_removed = await _v.is_cap_removed(user_id)
                from datetime import datetime as _dt, timezone as _tz
                cap_today = _dt.now(_tz.utc).strftime('%Y-%m-%d')
                async with aiosqlite.connect(DB_PATH) as _db:
                    async with _db.execute('SELECT day, day_points FROM points_cap WHERE user_id=?', (user_id,)) as _cur:
                        _row = await _cur.fetchone()
                if _row and _row[0] == cap_today:
                    cap_used = int(_row[1] or 0)
        except Exception:
            # If cap state cannot be determined, fail closed: do not award silently.
            logger.exception('add_points cap pre-check failed')
            return False

    if amount > 0 and not cap_exempt and not unlimited and not cap_removed:
        if cap_used + amount > POINTS_CAP:
            return False

    reached_cap = False
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR IGNORE INTO user_points(user_id, total) VALUES(?, 0)', (user_id,))
        try:
            cur = await db.execute(
                'INSERT INTO point_transactions(user_id, amount, reason, activity_type, event_key, related_id) '
                'VALUES(?,?,?,?,?,?)',
                (user_id, amount, reason, activity_type, event_key, related_id),
            )
            if cur.lastrowid is None:
                await db.rollback()
                return False
        except aiosqlite.IntegrityError:
            await db.rollback()
            return False
        # Track cap usage in the same transaction when the cap is active.
        if amount > 0 and not cap_exempt and not unlimited and not cap_removed:
            await db.execute('INSERT OR IGNORE INTO points_cap(user_id, cap_removed, day, day_points) VALUES(?,0,?,0)', (user_id, cap_today))
            await db.execute(
                'UPDATE points_cap SET day=CASE WHEN day=? THEN day ELSE ? END, '
                'day_points=CASE WHEN day=? THEN day_points+? ELSE ? END WHERE user_id=?',
                (cap_today, cap_today, cap_today, amount, amount, user_id),
            )
            async with db.execute('SELECT day_points FROM points_cap WHERE user_id=?', (user_id,)) as _c2:
                _r2 = await _c2.fetchone()
            if _r2 and int(_r2[0] or 0) >= POINTS_CAP:
                reached_cap = True
        await db.execute(
            'UPDATE user_points SET total = total + ?, updated_at = CURRENT_TIMESTAMP WHERE user_id=?',
            (amount, user_id),
        )
        await db.commit()
    if reached_cap:
        # Fire the /number prompt once per day through the shared notification helper.
        try:
            import asyncio as _aio
            import verification as _v
            _aio.create_task(_v.send_cap_notice(user_id))
        except Exception:
            logger.exception('cap notice scheduling failed')
    return True


async def get_balance(user_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT total FROM user_points WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return int(row[0]) if row else 0


async def get_history(user_id: int, limit: int = 10):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT amount, reason, created_at FROM point_transactions WHERE user_id=? ORDER BY id DESC LIMIT ?',
            (user_id, limit),
        ) as cur:
            return await cur.fetchall()


async def set_referrer(user_id: int, referrer_id: int) -> bool:
    """Attach a referrer to a user if not set. Returns True if newly attached."""
    if user_id == referrer_id:
        return False
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR IGNORE INTO user_profiles(user_id) VALUES(?)', (user_id,))
        cur = await db.execute(
            'UPDATE user_profiles SET referrer_id=? WHERE user_id=? AND referrer_id IS NULL',
            (referrer_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def get_referrer(user_id: int) -> Optional[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT referrer_id FROM user_profiles WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row and row[0] else None


async def record_star_payment(user_id: int, charge_id: str, stars: int) -> bool:
    """Record a Telegram Stars charge and award 40 points per star. Idempotent by charge_id."""
    if stars <= 0:
        return False
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO star_payments(user_id, charge_id, stars) VALUES(?,?,?)',
                (user_id, charge_id, stars),
            )
        except aiosqlite.IntegrityError:
            return False
        await db.commit()
    ok = await add_points(
        user_id,
        stars * POINTS_PER_STAR,
        'telegram_star',
        activity_type='star_payment',
        event_key=f'star:{charge_id}',
        related_id=None,
    )
    return ok


async def record_boost(user_id: int, chat_id: int, source_event: Optional[str] = None) -> int:
    """Record a boost from `user_id` on `chat_id` and reward the referrer.

    Returns points awarded to referrer (0 if none).
    """
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO boost_rewards(user_id, chat_id, source_event) VALUES(?,?,?)',
                (user_id, chat_id, source_event),
            )
        except aiosqlite.IntegrityError:
            return 0
        await db.commit()
    referrer = await get_referrer(user_id)
    if not referrer:
        # no referrer -> store for manual review
        await _add_review(user_id, 'boost_no_referrer', {'chat_id': chat_id, 'source_event': source_event})
        return 0
    ok = await add_points(
        referrer,
        POINTS_REFERRAL_BOOST,
        'referral_boost',
        activity_type='boost',
        event_key=f'boost:{user_id}:{chat_id}',
        related_id=user_id,
    )
    return POINTS_REFERRAL_BOOST if ok else 0


async def _add_review(user_id: int, kind: str, payload: dict) -> None:
    import json as _json
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO pending_review(user_id, kind, payload) VALUES(?,?,?)',
            (user_id, kind, _json.dumps(payload, ensure_ascii=False)),
        )
        await db.commit()


async def record_valid_comment_once(user_id: int, channel_id: int, message_id: int, text_hash: str, day: str | None = None) -> bool:
    """Record a comment dedupe entry (independent of group_messages).

    Returns True if this (user, channel, text_hash, day) is new and should be
    processed; False if it's a duplicate short comment from the same user in
    the same channel on the same day. This prevents group_messages pollution.
    """
    if not text_hash:
        return True
    if day is None:
        import time as _t
        day = _t.strftime('%Y-%m-%d')
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO comments_seen(user_id, channel_id, text_hash, day) VALUES(?,?,?,?)',
                (user_id, channel_id, text_hash, day),
            )
            await db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False


async def record_valid_comment(user_id: int, channel_id: int, message_id: int, count: int = 1) -> bool:
    """Award `count` points for a valid comment; idempotent by channel+message."""
    if count <= 0:
        return False
    return await add_points(
        user_id,
        count * POINTS_VALID_COMMENT,
        'valid_comment',
        activity_type='comment',
        event_key=f'comment:{channel_id}:{message_id}',
        related_id=channel_id,
    )


async def record_group_message(chat_id: int, user_id: int, message_id: int, text: str, day: str, accepted: bool = True) -> bool:
    """Store accepted group message. Returns False if duplicate."""
    import hashlib
    text_hash = hashlib.sha256((text or '').strip().encode('utf-8')).hexdigest() if text else None
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO group_messages(chat_id, user_id, message_id, text_hash, day, accepted) '
                'VALUES(?,?,?,?,?,?)',
                (chat_id, user_id, message_id, text_hash, day, 1 if accepted else 0),
            )
            await db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False


async def has_recent_duplicate_text(user_id: int, text_hash: str, day: str) -> bool:
    if not text_hash:
        return False
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT 1 FROM group_messages WHERE user_id=? AND text_hash=? AND day=? LIMIT 1',
            (user_id, text_hash, day),
        ) as cur:
            return await cur.fetchone() is not None


async def group_daily_leaderboard(day: str, limit: int = 5):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id, COUNT(*) c FROM group_messages WHERE day=? AND accepted=1 GROUP BY user_id ORDER BY c DESC LIMIT ?",
            (day, limit),
        ) as cur:
            return await cur.fetchall()


async def get_global_leaderboard(limit: int = 5):
    """Get top users by total points from user_points table."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT user_id, total FROM user_points ORDER BY total DESC LIMIT ?',
            (limit,),
        ) as cur:
            return await cur.fetchall()


async def get_daily_payouts(day: str):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT user_id, rank, amount FROM daily_top_payouts WHERE day=? ORDER BY rank', (day,)
        ) as cur:
            return await cur.fetchall()


async def pay_daily_tops(day: str, leaders: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """Pay top-N daily rewards. Idempotent per (day,user). Returns list (user, rank, amount)."""
    paid = []
    for rank, (user_id, _cnt) in enumerate(leaders[:len(DAILY_TOP_REWARDS)], start=1):
        amount = DAILY_TOP_REWARDS[rank - 1]
        async with aiosqlite.connect(DB_PATH) as db:
            try:
                await db.execute(
                    'INSERT INTO daily_top_payouts(day, user_id, rank, amount) VALUES(?,?,?,?)',
                    (day, user_id, rank, amount),
                )
            except aiosqlite.IntegrityError:
                continue
            await db.commit()
        ok = await add_points(
            user_id,
            amount,
            'daily_top',
            activity_type='daily_leaderboard',
            event_key=f'daily:{day}:{user_id}',
            related_id=rank,
        )
        if ok:
            paid.append((user_id, rank, amount))
    return paid
