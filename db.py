import aiosqlite

DB_PATH = 'bot.db'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS admins (
    user_id INTEGER PRIMARY KEY,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    permissions TEXT DEFAULT 'all'
);
CREATE TABLE IF NOT EXISTS channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER,
    username TEXT,
    title TEXT,
    member_count INTEGER DEFAULT 0,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    added_by INTEGER
);
CREATE TABLE IF NOT EXISTS contests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code INTEGER UNIQUE,
    channel_id INTEGER,
    media_file_id TEXT,
    media_type TEXT,
    caption TEXT,
    caption_entities TEXT,
    prize_type TEXT,
    prize_details TEXT,
    end_time TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_by INTEGER,
    status TEXT DEFAULT 'active',
    winners TEXT,
    message_id INTEGER
);
CREATE TABLE IF NOT EXISTS participants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contest_id INTEGER,
    user_id INTEGER,
    username TEXT,
    first_name TEXT,
    joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_banned INTEGER DEFAULT 0,
    warnings INTEGER DEFAULT 0,
    UNIQUE(contest_id, user_id)
);
CREATE TABLE IF NOT EXISTS referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contest_id INTEGER,
    referrer_id INTEGER,
    referred_id INTEGER,
    name TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(contest_id, referred_id)
);
CREATE TABLE IF NOT EXISTS banned_users (
    user_id INTEGER PRIMARY KEY,
    banned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS force_join (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER UNIQUE,
    title TEXT,
    invite_link TEXT,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ad_lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    chat_id INTEGER UNIQUE,
    invite_link TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS referral_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contest_id INTEGER,
    user_id INTEGER,
    name TEXT,
    invite_link TEXT UNIQUE,
    UNIQUE(contest_id, user_id)
);
CREATE TABLE IF NOT EXISTS all_users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS contest_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contest_id INTEGER,
    channel_id INTEGER,
    message_id INTEGER,
    UNIQUE(contest_id, channel_id)
);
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
CREATE TABLE IF NOT EXISTS game_settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS verifications (
    user_id INTEGER PRIMARY KEY,
    status TEXT DEFAULT 'pending',
    file_id TEXT,
    review_msg_id INTEGER,
    review_chat_id INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS user_verification (
    user_id INTEGER PRIMARY KEY,
    verified INTEGER DEFAULT 0,
    verified_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS points_cap (
    user_id INTEGER PRIMARY KEY,
    cap_removed INTEGER DEFAULT 0,
    removed_at TIMESTAMP,
    day TEXT,
    day_points INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_flow_state (
    user_id INTEGER PRIMARY KEY,
    state TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
'''


async def save_user(user_id: int, username: str, first_name: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO all_users(user_id, username, first_name) VALUES(?,?,?) '
            'ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name',
            (user_id, username or '', first_name or '')
        )
        await db.commit()


async def get_all_users():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT user_id, username, first_name FROM all_users ORDER BY joined_at DESC') as cur:
            return await cur.fetchall()


async def init_db():
    import logging
    log = logging.getLogger(__name__)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        # Migration: add 'permissions' column to admins if it doesn't exist
        try:
            await db.execute('ALTER TABLE admins ADD COLUMN permissions TEXT DEFAULT \'all\'')
        except aiosqlite.OperationalError:
            pass
        await db.commit()
    # Points / scoring schema (kept in a separate module for cohesion)
    try:
        import points
        await points.init_points_schema()
        # Migrate old warnings to new table (Bug 9)
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute('SELECT user_id, MAX(warnings) FROM participants GROUP BY user_id') as cur:
                rows = await cur.fetchall()
                for uid, warns in rows:
                    if warns > 0:
                        await db.execute(
                            'INSERT INTO user_warnings(user_id, warnings) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET warnings=MAX(warnings, excluded.warnings)',
                            (uid, warns),
                        )
            await db.commit()
    except Exception:
        log.exception('Failed to initialize points schema')


async def is_admin(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT 1 FROM admins WHERE user_id=?', (user_id,)) as cur:
            return await cur.fetchone() is not None


async def add_admin(user_id: int, permissions: str = 'all'):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR IGNORE INTO admins(user_id, permissions) VALUES(?, ?)', (user_id, permissions))
        await db.execute('UPDATE admins SET permissions=? WHERE user_id=?', (permissions, user_id))
        await db.commit()


async def remove_admin(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('DELETE FROM admins WHERE user_id=?', (user_id,))
        await db.commit()


async def get_admin_permissions(user_id: int) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT permissions FROM admins WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else ''


async def set_admin_permissions(user_id: int, permissions: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE admins SET permissions=? WHERE user_id=?', (permissions, user_id))
        await db.commit()


async def list_admins_with_perms():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT user_id, permissions FROM admins') as cur:
            return await cur.fetchall()


async def add_channel(chat_id, username, title, added_by):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            'INSERT INTO channels(chat_id, username, title, added_by) VALUES(?,?,?,?)',
            (chat_id, username, title, added_by),
        )
        await db.commit()
        return cur.lastrowid


async def list_channels():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT id, chat_id, username, title, added_at FROM channels ORDER BY id DESC') as cur:
            return await cur.fetchall()


async def get_channel(channel_pk: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT id, chat_id, username, title, added_at FROM channels WHERE id=?', (channel_pk,)) as cur:
            return await cur.fetchone()


async def update_channel_members(channel_pk, count):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE channels SET member_count=? WHERE id=?', (count, channel_pk))
        await db.commit()


async def create_contest(channel_pk, media_file_id, media_type, caption, caption_entities, prize_type, prize_details, end_time, created_by):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute('SELECT COALESCE(MAX(code),0)+1 FROM contests')
        code = (await cur.fetchone())[0]
        cur = await db.execute(
            'INSERT INTO contests(code, channel_id, media_file_id, media_type, caption, caption_entities, prize_type, prize_details, end_time, created_by) VALUES(?,?,?,?,?,?,?,?,?,?)',
            (code, channel_pk, media_file_id, media_type, caption, caption_entities, prize_type, prize_details, end_time, created_by),
        )
        await db.commit()
        return cur.lastrowid, code


async def set_contest_message(contest_id, message_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE contests SET message_id=? WHERE id=?', (message_id, contest_id))
        await db.commit()


async def add_contest_channel(contest_id, channel_id, message_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR REPLACE INTO contest_channels(contest_id, channel_id, message_id) VALUES(?,?,?)', (contest_id, channel_id, message_id))
        await db.commit()


async def get_contest_channels(contest_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT channel_id, message_id FROM contest_channels WHERE contest_id=?', (contest_id,)) as cur:
            return await cur.fetchall()


async def update_contest_channel_message(contest_id, channel_id, message_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE contest_channels SET message_id=? WHERE contest_id=? AND channel_id=?', (message_id, contest_id, channel_id))
        await db.commit()


async def get_contest(contest_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT * FROM contests WHERE id=?', (contest_id,)) as cur:
            return await cur.fetchone()


async def list_active_contests():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id, code, channel_id, end_time FROM contests WHERE status='active' ORDER BY id DESC") as cur:
            return await cur.fetchall()


async def finish_contest(contest_id, winners_json):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE contests SET status='finished', winners=? WHERE id=?", (winners_json, contest_id))
        await db.commit()


async def join_contest(contest_id, user_id, username, first_name):
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO participants(contest_id, user_id, username, first_name) VALUES(?,?,?,?)',
                (contest_id, user_id, username, first_name),
            )
            await db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False


async def count_participants(contest_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT COUNT(*) FROM participants WHERE contest_id=?', (contest_id,)) as cur:
            return (await cur.fetchone())[0]


async def list_participants(contest_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT user_id, username, first_name, joined_at FROM participants WHERE contest_id=? ORDER BY id', (contest_id,)) as cur:
            return await cur.fetchall()


async def set_referral_link(contest_id, user_id, name, invite_link):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO referral_links(contest_id, user_id, name, invite_link) VALUES(?,?,?,?) ON CONFLICT(contest_id, user_id) DO UPDATE SET name=excluded.name, invite_link=excluded.invite_link',
            (contest_id, user_id, name, invite_link),
        )
        await db.commit()


async def get_referral_link(contest_id, user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT invite_link, name FROM referral_links WHERE contest_id=? AND user_id=?', (contest_id, user_id)) as cur:
            return await cur.fetchone()


async def add_referral(contest_id, referrer_id, referred_id, name):
    async with aiosqlite.connect(DB_PATH) as db:
        try:
            await db.execute(
                'INSERT INTO referrals(contest_id, referrer_id, referred_id, name) VALUES(?,?,?,?)',
                (contest_id, referrer_id, referred_id, name),
            )
            await db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False


async def count_referrals(contest_id, user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT COUNT(*) FROM referrals WHERE contest_id=? AND referrer_id=?', (contest_id, user_id)) as cur:
            return (await cur.fetchone())[0]


async def referral_leaderboard(contest_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            'SELECT r.referrer_id, p.username, p.first_name, COUNT(*) as cnt FROM referrals r JOIN participants p ON p.user_id=r.referrer_id AND p.contest_id=r.contest_id WHERE r.contest_id=? GROUP BY r.referrer_id ORDER BY cnt DESC',
            (contest_id,),
        ) as cur:
            return await cur.fetchall()


async def _set_prize(contest_id, prize_type, prize_details):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE contests SET prize_type=?, prize_details=? WHERE id=?', (prize_type, prize_details, contest_id))
        await db.commit()


async def _set_end_time(contest_id, end_time):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE contests SET end_time=? WHERE id=?', (end_time, contest_id))
        await db.commit()


async def get_contest_by_code(code):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT * FROM contests WHERE code=?', (code,)) as cur:
            return await cur.fetchone()


async def list_due_contests():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id, end_time FROM contests WHERE status='active' AND end_time IS NOT NULL") as cur:
            return await cur.fetchall()


async def get_participant(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT contest_id, user_id, username, first_name, is_banned, warnings FROM participants WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            if row:
                return row
        async with db.execute('SELECT 1 FROM banned_users WHERE user_id=?', (user_id,)) as cur:
            if await cur.fetchone():
                return (0, user_id, '', '', 1, 0)
        return None


async def is_user_banned(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT 1 FROM banned_users WHERE user_id=?', (user_id,)) as cur:
            return (await cur.fetchone()) is not None


async def ban_user_global(user_id, reason):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR IGNORE INTO banned_users(user_id, reason) VALUES(?,?)', (user_id, reason))
        await db.commit()


async def unban_user_global(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('DELETE FROM banned_users WHERE user_id=?', (user_id,))
        await db.commit()


async def ban_user(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE participants SET is_banned=1 WHERE user_id=?', (user_id,))
        await db.commit()


async def unban_user(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE participants SET is_banned=0, warnings=0 WHERE user_id=?', (user_id,))
        await db.commit()


async def add_warning(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE participants SET warnings = warnings + 1 WHERE user_id=?', (user_id,))
        await db.commit()


async def clear_warnings(user_id, count):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('UPDATE participants SET warnings = MAX(0, warnings - ?) WHERE user_id=?', (count, user_id))
        await db.commit()


async def adjust_referrals(contest_id, referrer_id, delta):
    # This is handled by adding/removing rows in referrals
    pass


async def remove_referral(contest_id, referred_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('DELETE FROM referrals WHERE contest_id=? AND referred_id=?', (contest_id, referred_id))
        await db.commit()


async def add_force_join(chat_id, title, invite_link):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT OR IGNORE INTO force_join(chat_id, title, invite_link) VALUES(?,?,?)', (chat_id, title, invite_link))
        await db.commit()


async def list_force_join():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT chat_id, title, invite_link FROM force_join') as cur:
            return await cur.fetchall()


async def remove_force_join(chat_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('DELETE FROM force_join WHERE chat_id=?', (chat_id,))
        await db.commit()


async def add_ad_list(name: str, chat_id: int, invite_link: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT OR REPLACE INTO ad_lists(name, chat_id, invite_link) VALUES(?,?,?)',
            (name, chat_id, invite_link),
        )
        await db.commit()


async def list_ad_lists():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT id, name, chat_id, invite_link FROM ad_lists ORDER BY id') as cur:
            return await cur.fetchall()


async def clear_ad_lists():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('DELETE FROM ad_lists')
        await db.commit()


async def get_game_setting(key: str, default: str = ''):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT value FROM game_settings WHERE key=?', (key,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else default


async def set_game_setting(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO game_settings(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            (key, value),
        )
        await db.commit()


async def set_verification(user_id: int, status: str, file_id: str = None, review_msg_id: int = None, review_chat_id: int = None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO verifications(user_id, status, file_id, review_msg_id, review_chat_id, updated_at) '
            'VALUES(?,?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(user_id) DO UPDATE SET status=excluded.status, '
            'file_id=COALESCE(excluded.file_id, file_id), review_msg_id=COALESCE(excluded.review_msg_id, review_msg_id), '
            'review_chat_id=COALESCE(excluded.review_chat_id, review_chat_id), updated_at=CURRENT_TIMESTAMP',
            (user_id, status, file_id, review_msg_id, review_chat_id),
        )
        await db.commit()


async def get_verification(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT status, file_id, review_msg_id, review_chat_id FROM verifications WHERE user_id=?', (user_id,)) as cur:
            return await cur.fetchone()


async def set_user_verified(user_id: int, verified: bool = True):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO user_verification(user_id, verified, verified_at) VALUES(?,?,CURRENT_TIMESTAMP) '
            'ON CONFLICT(user_id) DO UPDATE SET verified=excluded.verified, verified_at=CURRENT_TIMESTAMP',
            (user_id, 1 if verified else 0),
        )
        await db.commit()


async def is_user_verified(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT verified FROM user_verification WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return bool(row and row[0])


async def get_flow_state(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT state FROM user_flow_state WHERE user_id=?', (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else None


async def set_flow_state(user_id: int, state: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            'INSERT INTO user_flow_state(user_id, state, updated_at) VALUES(?,?,CURRENT_TIMESTAMP) '
            'ON CONFLICT(user_id) DO UPDATE SET state=excluded.state, updated_at=CURRENT_TIMESTAMP',
            (user_id, state),
        )
        await db.commit()


async def clear_flow_state(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('DELETE FROM user_flow_state WHERE user_id=?', (user_id,))
        await db.commit()


async def all_admins():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute('SELECT user_id FROM admins') as cur:
            return [r[0] for r in await cur.fetchall()]
