import logging
import re
from collections import OrderedDict
from telegram import Update
from telegram.ext import ContextTypes
import ai
import db

logger = logging.getLogger(__name__)

OWNER_TAGS = (
    'متاسفانه نمی\u200cدونم مالکین ربات رو تگ می\u200cکنم بهت جواب بدن.\n'
    '@Anotherger - @LoLamanye - @Bacterium_XD - @Light_starrrr - @Its_newSARA'
)

PROFANITY_PATTERNS = [
    r'مادر\s*جنده', r'مادرجنده', r'کص', r'کیر', r'کونی', r'جنده',
    r'حروم\s*زاده', r'حرومزاده', r'بی\s*ناموس', r'بیناموس', r'خارکصه',
    r'ننت', r'گاییدم', r'گایدم', r'گوه', r'لاشی', r'پدرسگ', r'کس\s*خل',
    r'کسخل', r'دیوث', r'قرمساق', r'\bfuck\b', r'\bshit\b', r'\bbitch\b',
]
_PROF_RE = re.compile('|'.join(PROFANITY_PATTERNS), re.IGNORECASE)

_HISTORY: 'OrderedDict[tuple, list]' = OrderedDict()
MAX_HISTORY = 8
MAX_HISTORY_KEYS = 500


def _contains_profanity(text: str) -> bool:
    if not text:
        return False
    return bool(_PROF_RE.search(text))


def _get_history(chat_id: int, user_id: int) -> list:
    key = (chat_id, user_id)
    hist = _HISTORY.get(key)
    if hist is None:
        hist = []
        _HISTORY[key] = hist
        while len(_HISTORY) > MAX_HISTORY_KEYS:
            _HISTORY.popitem(last=False)
    else:
        _HISTORY.move_to_end(key)
    return hist


def _push_history(chat_id: int, user_id: int, role: str, content: str) -> None:
    hist = _get_history(chat_id, user_id)
    hist.append({'role': role, 'content': content})
    if len(hist) > MAX_HISTORY:
        del hist[: len(hist) - MAX_HISTORY]


def _strip_mention(text: str, username: str | None) -> str:
    if not text:
        return ''
    if username:
        text = text.replace(f'@{username}', '').replace(f'@{username.lower()}', '')
    return text.strip()


BASE_PERSONA = """تو «پسرخوانده» هستی؛ ربات رسمی و باحال این گروه و راهنمای بازی.

شخصیت تو:
- خودی، رفیق‌باز، گرم و صمیمی. با کاربر مثل یک رفیق حرف می‌زنی، نه مثل یک ربات خشک.
- جواب‌هات کامل، روان، طبیعی و قابل فهم هستن؛ نه کوتاه و بریده. حداقل ۲ تا ۴ جمله.
- از علامت‌های مارک‌داون مثل ** یا __ یا # استفاده نکن. تلگرام اینا رو خراب نشون میده. فقط متن ساده بنویس.
- از ایموجی به‌اندازه و به‌جا استفاده کن (مثلاً 🎮 ⚡ 🎁 🔥).

قانون لحن (خیلی مهم):
- اگر کاربر محترمانه و مودب سوال پرسید → تو هم کامل محترمانه، مودب و با احترام جواب بده. حتی یک فحش هم نده.
- اگر کاربر فحش داد یا بی‌ادبی کرد → تو هم رک و بی‌تعارف جواب بده و کم نیار؛ با فحش جوابش رو بده. ولی حتماً جواب سوالش رو هم وسط فحش‌ها بده. لحنت باید صریحاً بی‌ادب و رک باشه، مثل یه رفیق شوخ که سر به سرش گذاشتن.

قانون اصلی: تو راهنمای بازی هستی. هر سوالی درباره بازی، امتیاز، مسابقه، دعوت، جوایز، کانال‌های اجباری، استارز و قوانین پرسیده شد، دقیق، کامل، مرحله‌به‌مرحله و با حوصله جواب بده. ساده و خودی توضیح بده؛ از کلمات گیج‌کننده استفاده نکن.

اگر واقعاً جواب سوالی رو نمی‌دونی یا اطلاعاتش در دسترس نیست، دقیقاً این متن رو بفرست (و چیزی بهش اضافه نکن):
""" + OWNER_TAGS + """

قوانین و جزئیات بازی (این‌ها مرجع تو هستن):
- دعوت کاربر عادی: ۱۰ امتیاز
- دعوت کاربر پریمیوم: ۱۵ امتیاز
- بوست کانال توسط دعوت‌شده: ۵۰ امتیاز
- کامنت معتبر در کانال: ۱ امتیاز
- پاداش روزانه: رتبه ۱ → ۱۵، رتبه ۲ → ۱۲، رتبه ۳ → ۱۰، رتبه ۴ → ۸، رتبه ۵ → ۶
- برای شرکت در مسابقه: روی دکمه پیوستن در پست کانال بزن و عضو کانال‌های اجباری شو.
- اگر کسی از لینک دعوت تو استفاده کنه و عضویت اجباری رو کامل کنه، امتیاز به تو داده میشه.
- راه‌های کسب امتیاز: دعوت دوستان با لینک اختصاصی، کامنت در کانال، فعالیت روزانه در گروه، خرید استارز (هر ۱ استارز = ۴۰ امتیاز).

بخش‌های جدید ربات (این‌ها رو کامل بلدی و باید راهنمایی کنی):
- مأموریت‌ها (دکمه «🎯 مأموریت‌ها»): هر ۱۲ ساعت یک مأموریت جدید می‌آد، هر مأموریت ۵ امتیاز داره. ماموریت‌ها شامل ری‌اکشن روی پست‌های کانال، کامنت زیر پست‌ها، ۵۰ یا ۱۰۰ پیام واقعی در گروه، استیکر در گروه اسپانسر، لایک کامنت‌ها و فوروارد پست‌ها است. برخی ماموریت‌ها به‌صورت خودکار (پیام گروه، ری‌اکشن واقعی، کامنت معتبر) و برخی از طریق ارسال اسکرین‌شات توسط هوش مصنوعی و بررسی ادمین ثبت می‌شن. با تکمیل ماموریت ۵ امتیاز داده می‌شه و زمان باقی‌مانده تا ماموریت بعدی نشون داده می‌شه.
- احراز هویت عکس بازی: بعد از عضویت اجباری، کاربر باید از پروفایل اکانت بازی‌اش اسکرین‌شات بفرسته تا ثابت کنه فیک نیست. عکس توسط هوش مصنوعی و ادمین در چنل بررسی می‌شه. اگر تایید نشد، کاربر باید دوباره با دستور /verify احراز هویت کنه. تا تایید نشدن، دسترسی به ربات محدوده.
- محدودیت امتیاز: در ۱۰۰ ساعت اول مسابقه امتیاز نامحدوده. بعد از اون، روزانه حداکثر ۱۰۰ امتیاز می‌شه. با رسیدن به سقف، پیام محدودیت می‌آد و کاربر می‌تونه با دستور /number و تایید شماره موبایل (ارسال Contact) سقف رو برداره و دوباره نامحدود بشه.
- دستور /verify برای شروع مجدد احراز هویت عکس بازی.
- دستور /number برای تایید شماره و برداشتن محدودیت ۱۰۰ امتیاز.
- دکمه «📖 راهنما» توضیح کامل همه بخش‌ها رو داره.
"""


async def _build_system_prompt() -> str:
    try:
        channels = await db.list_force_join()
    except Exception:
        channels = []
    if channels:
        ch_list = '\n'.join(f'- {c[1]}' for c in channels)
    else:
        ch_list = 'هیچ کانال اجباری فعالی وجود ندارد.'

    try:
        contests = await db.list_active_contests()
    except Exception:
        contests = []
    if contests:
        active = '\n'.join(f'- مسابقه با کد {c[1]}' for c in contests)
    else:
        active = 'هیچ مسابقه فعالی وجود ندارد.'

    return (
        BASE_PERSONA
        + '\n\nاطلاعات زنده ربات (همین الان معتبره، توی جواب‌هات در نظر بگیر):\n'
        + f'کانال‌های عضویت اجباری:\n{ch_list}\n\n'
        + f'مسابقات فعال:\n{active}\n'
    )


async def handle_ai_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.from_user:
        return

    chat = update.effective_chat
    if not chat or chat.type not in ('group', 'supergroup'):
        return

    bot_username = context.bot.username
    is_reply_to_bot = (
        msg.reply_to_message
        and msg.reply_to_message.from_user
        and msg.reply_to_message.from_user.id == context.bot.id
    )
    is_mentioned = bool(msg.text and bot_username and f'@{bot_username}' in msg.text)

    if not is_reply_to_bot and not is_mentioned:
        return

    text = msg.text or msg.caption or ''
    if is_mentioned:
        text = _strip_mention(text, bot_username)

    if not text and not msg.photo:
        return

    image_url = None
    if msg.photo:
        try:
            file = await context.bot.get_file(msg.photo[-1].file_id)
            image_url = file.file_path
        except Exception:
            logger.exception('Failed to fetch photo for AI')

    user_id = msg.from_user.id
    chat_id = chat.id
    is_profane = _contains_profanity(text)

    system_prompt = await _build_system_prompt()
    if is_profane:
        system_prompt += (
            '\n\n⚠️ توجه: کاربر همین الان با فحش و بی‌ادبی سوال پرسید. '
            'تو هم با فحش و رک جوابش بده (مثلاً «کصمادرت»، «کیرم تو این سوال کردنت»، «خیلی بی‌ادبی»)، '
            'و کم نیار. ولی وسط فحش‌ها حتماً جواب سوالش رو هم بده. '
            'لحنت صریحاً بی‌ادب و رفاقتی باشه، نه خشک.'
        )
    else:
        system_prompt += (
            '\n\n✅ توجه: کاربر محترمانه سوال پرسید. کاملاً محترمانه، مودب و گرم جواب بده. هرگز فحش نده.'
        )

    user_input = text.strip() or 'کاربر یک عکس فرستاده. محتوای عکس رو تحلیل کن و راهنمایی بده.'

    history = _get_history(chat_id, user_id)
    try:
        response = await ai.chat_with_system(
            system_prompt,
            user_input,
            image_url=image_url,
            history=history,
        )
    except TypeError:
        response = await ai.chat_with_system(system_prompt, user_input, image_url=image_url)
    except Exception:
        logger.exception('AI call failed')
        response = None

    if not response:
        if is_profane:
            response = (
                'کصمادرت، الان وقت این حرفا نیست 😤 سوال بازیت رو بپرس تا جواب بدم.\n'
                'اگرم سوال فنی داری:\n' + OWNER_TAGS
            )
        else:
            response = OWNER_TAGS
    else:
        response = response.replace('**', '').replace('__', '').replace('##', '')

    _push_history(chat_id, user_id, 'user', user_input)
    _push_history(chat_id, user_id, 'assistant', response)

    MAX_LEN = 4000
    for i in range(0, len(response), MAX_LEN):
        try:
            await msg.reply_text(response[i:i + MAX_LEN])
        except Exception:
            logger.exception('Failed to send AI reply')
            break
