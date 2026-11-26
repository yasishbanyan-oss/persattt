import json
import random
from telegram import MessageEntity

# Conversation states stored per (chat_id, user_id)
STATES = {}


def set_state(user_id, chat_id, state, **data):
    STATES[(user_id, chat_id)] = {'state': state, **data}


def get_state(user_id, chat_id):
    return STATES.get((user_id, chat_id))


def clear_state(user_id, chat_id):
    STATES.pop((user_id, chat_id), None)


def is_private(update) -> bool:
    """True if this update originated in a private (1:1) chat."""
    chat = getattr(update, 'effective_chat', None)
    return bool(chat and chat.type == 'private')


def is_group(update) -> bool:
    chat = getattr(update, 'effective_chat', None)
    return bool(chat and chat.type in ('group', 'supergroup'))


def private_only(handler):
    """Decorator that silently drops any update not from a private chat."""
    async def wrapper(update, context):
        if not is_private(update):
            return
        return await handler(update, context)
    wrapper.__name__ = getattr(handler, '__name__', 'private_only_wrapper')
    return wrapper


# Premium custom emoji IDs (Telegram Bot API custom_emoji MessageEntity).
# Used as <tg-emoji emoji-id="ID">fallback</tg-emoji> in HTML parse mode.
PREMIUM_EMOJI = {
    '⛔️': '5260293700088511294',
    '⚠️': '5447644880824181073',
    '🔥': '5424972470023104089',
    '☄️': '5224607267797606837',
    '❌': '5210952531676504517',
    '⭐️': '5438496463044752972',
    '✨': '5325547803936572038',
    '⚡️': '5456140674028019486',
    '❗️': '5274099962655816924',
    '✔️': '5206607081334906820',
    '❓': '5436113877181941026',
    '🔴': '5411225014148014586',
    '🚨': '5395695537687123235',
    '🎁': '5395476176527447827',
    '📱': '5859232223865081255',
    '💻': '5864197326318342099',
    '🔔': '5458603043203327669',
    '📣': '5424818078833715060',
    '👑': '5217822164362739968',
    '🙂': '5461117441612462242',
}

# Runtime flag: disabled automatically if Telegram rejects custom_emoji entities.
_PREMIUM_EMOJI_ENABLED = True


def premium(emoji: str) -> str:
    """Return an HTML <tg-emoji> tag for `emoji` if the ID is known and enabled.

    Falls back to the plain emoji when the ID is unknown or premium is disabled.
    Safe to use in parse_mode='HTML' messages. If custom emoji fails to render
    (user has no Premium), Telegram still shows the fallback inside the tag.
    """
    fallback = emoji
    emoji_id = PREMIUM_EMOJI.get(emoji)
    if not _PREMIUM_EMOJI_ENABLED or not emoji_id:
        return fallback
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'


def disable_premium_emoji():
    """Called if Telegram rejects a custom_emoji entity; bot keeps working."""
    global _PREMIUM_EMOJI_ENABLED
    _PREMIUM_EMOJI_ENABLED = False


def premium_button_kwargs(emoji: str, style: str = None) -> dict:
    """Build `api_kwargs` for InlineKeyboardButton/KeyboardButton with optional
    icon_custom_emoji_id (Bot API 9.4). Falls back gracefully if disabled/unknown.

    Example: InlineKeyboardButton('عضو شدم', callback_data='x', **premium_button_kwargs('✔️', 'success'))
    """
    kwargs = {}
    if style:
        kwargs['style'] = style
    emoji_id = PREMIUM_EMOJI.get(emoji)
    if _PREMIUM_EMOJI_ENABLED and emoji_id:
        kwargs['icon_custom_emoji_id'] = emoji_id
    return {'api_kwargs': kwargs} if kwargs else {}


def entities_to_json(entities):
    if not entities:
        return None
    return json.dumps([e.to_dict() for e in entities])


def entities_from_json(text):
    if not text:
        return None
    try:
        raw = json.loads(text)
    except Exception:
        return None
    out = []
    for d in raw:
        try:
            out.append(MessageEntity(**d))
        except Exception:
            pass
    return out or None


def parse_prize_details(prize_type, text):
    if prize_type == 'equal':
        return {'type': 'equal', 'count': int(text.strip())}
    parts = [p.strip() for p in text.replace('،', '-').split('-') if p.strip()]
    if len(parts) != 3:
        return None
    try:
        groups, per_group, total = int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None
    if groups * per_group != total:
        return None
    return {'type': 'different', 'groups': groups, 'per_group': per_group, 'total': total}


def split_winners(pool, prize):
    random.shuffle(pool)
    if prize['type'] == 'equal':
        n = min(prize['count'], len(pool))
        return [('برندگان', pool[:n])]
    groups = []
    idx = 0
    for g in range(prize['groups']):
        chunk = pool[idx:idx + prize['per_group']]
        groups.append((f'دست {g + 1}', chunk))
        idx += prize['per_group']
    return groups
