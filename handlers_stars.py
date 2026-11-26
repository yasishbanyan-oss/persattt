"""Telegram Stars payments and channel boost events.

Notes on Telegram Bot API limits:
- Bot API exposes `pre_checkout_query` and `message.successful_payment` for
  stars invoicing that the bot itself creates (XTR currency). It does NOT
  expose a global \"who gave stars to which channel\" feed, nor Paid Reactions
  attribution. We only handle what the API actually delivers.
- Boost events (`chat_boost`) are delivered to bots with `can_manage_chat`
  or admin rights in the boosted channel. The user id is available; we then
  reward that user's referrer, or store for review if attribution is unclear.
"""
import logging
from telegram import Update
from telegram.ext import ContextTypes

import points
from utils import premium

logger = logging.getLogger(__name__)


def _stars_from_invoice(total_amount) -> int:
    try:
        return int(total_amount)
    except Exception:
        return 0


async def send_stars_invoice(update: Update, context: ContextTypes.DEFAULT_TYPE, stars: int):
    from telegram import LabeledPrice
    await context.bot.send_invoice(
        chat_id=update.effective_user.id,
        title='خرید امتیاز',
        description=f'تبدیل {stars} استارز به {stars*40} امتیاز',
        payload=f'stars_{stars}',
        provider_token='',  # Empty for XTR
        currency='XTR',
        prices=[LabeledPrice('ستاره', stars)],
    )


async def handle_pre_checkout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.pre_checkout_query
    if not q:
        return
    try:
        # Accept only Stars payments (XTR); otherwise reject
        if getattr(q, 'currency', '') != 'XTR':
            await q.answer(ok=False, error_message='Only Telegram Stars payments are supported.')
            return
        await q.answer(ok=True)
    except Exception as e:
        logger.warning('pre_checkout answer failed: %s', e)


async def handle_successful_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.successful_payment or not msg.from_user:
        return
    sp = msg.successful_payment
    stars = _stars_from_invoice(sp.total_amount)
    charge_id = sp.telegram_payment_charge_id or sp.provider_payment_charge_id
    if not charge_id or stars <= 0:
        return
    user_id = msg.from_user.id
    await points.ensure_user(user_id)
    ok = await points.record_star_payment(user_id, charge_id, stars)
    if not ok:
        logger.info('Duplicate star charge ignored: %s', charge_id)
        return
    awarded = stars * points.POINTS_PER_STAR
    try:
        await context.bot.send_message(
            user_id,
            f'{premium("💎")} پرداخت شما ثبت شد.\n{premium("⭐️")} تعداد ستاره: {stars}\n{premium("👑")} امتیاز دریافتی: {awarded}',
        )
    except Exception:
        pass


async def handle_channel_star_reaction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Bot API does NOT provide a direct update for channel stars donations.
    If the channel has a linked discussion group, paid reactions might appear
    in the group as MessageReactionUpdated, but this is not reliable.
    We can only handle stars if the bot creates the invoice.
    """
    pass


async def handle_chat_boost(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles ChatBoostUpdated via `chat_boost` updates."""
    cb = update.chat_boost
    if not cb:
        return
    try:
        boost = cb.boost
        source = boost.source
        # Only reward boosts made by a user; gift codes / giveaways are ambiguous
        if getattr(source, 'type', '') != 'user':
            return
        user = getattr(source, 'user', None)
        if not user or user.is_bot:
            return
        chat_id = cb.chat.id
        event_id = getattr(boost, 'boost_id', None) or getattr(boost, 'id', None)
        await points.ensure_user(user.id)
        awarded = await points.record_boost(user.id, chat_id, source_event=str(event_id))
        if awarded:
            referrer = await points.get_referrer(user.id)
            try:
                await context.bot.send_message(
                    referrer,
                    f'{premium("🔥")} کاربر دعوت‌شده شما کانال را بوست کرد!\n{premium("💎")} {awarded} امتیاز به شما تعلق گرفت.',
                )
            except Exception:
                pass
    except Exception:
        logger.exception('chat_boost handler error')
