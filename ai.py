"""Grok (xAI) / Groq client for chat, content analysis, and game-guide replies.

Async, rate-limited, cached, fail-soft. Supports conversation history and
vision (image_url) input. Falls back to Pollinations when all keys fail.
"""
import asyncio
import hashlib
import json
import logging
import os
import time
from collections import OrderedDict
from typing import Optional

import aiohttp
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

XAI_ENDPOINT = os.getenv('GROK_API_URL', '').strip()
GROQ_ENDPOINT = 'https://api.groq.com/openai/v1/chat/completions'
POLLINATIONS_ENDPOINT = 'https://text.pollinations.ai/openai'
XAI_DEFAULT = 'https://api.x.ai/v1/chat/completions'
GROQ_FALLBACK_PROXY = os.getenv('GROQ_FALLBACK_PROXY', '').strip()
GROK_PROXY = os.getenv('GROK_PROXY', '').strip()

_RAW_KEYS = os.getenv('GROK_API_KEY', '').strip()
GROK_API_KEYS = [k.strip() for k in _RAW_KEYS.split(',') if k.strip()]

_RAW_MODELS = os.getenv('GROK_MODEL', '').strip()
GROK_MODELS = [m.strip() for m in _RAW_MODELS.split(',') if m.strip()] if _RAW_MODELS else []

DEFAULT_GROQ_MODEL = os.getenv('GROQ_MODEL', 'openai/gpt-oss-20b')
DEFAULT_XAI_MODEL = os.getenv('XAI_MODEL', 'grok-2-latest')

# Only models confirmed to exist on Groq's OpenAI-compatible endpoint.
GROQ_MODEL_FALLBACKS = [
    DEFAULT_GROQ_MODEL,
    'openai/gpt-oss-120b',
    'llama-3.3-70b-versatile',
    'llama-3.1-8b-instant',
]

_key_index = 0
_failed_keys: set[str] = set()
_failed_models: set[str] = set()


def _pick_key() -> tuple[Optional[str], str, str]:
    global _key_index
    n = len(GROK_API_KEYS)
    if n == 0:
        return None, '', ''
    for _ in range(n):
        key = GROK_API_KEYS[_key_index % n]
        _key_index += 1
        if key in _failed_keys:
            continue
        if key.startswith('gsk_'):
            endpoint = GROQ_ENDPOINT
            model = next(
                (m for m in GROQ_MODEL_FALLBACKS if m not in _failed_models),
                DEFAULT_GROQ_MODEL,
            )
        elif key.startswith('xai-'):
            endpoint = XAI_ENDPOINT or XAI_DEFAULT
            model = DEFAULT_XAI_MODEL
        else:
            endpoint = GROQ_ENDPOINT
            model = DEFAULT_GROQ_MODEL
        return key, endpoint, model
    _failed_keys.clear()
    key = GROK_API_KEYS[0]
    endpoint = GROQ_ENDPOINT if key.startswith('gsk_') else (XAI_ENDPOINT or XAI_DEFAULT)
    model = DEFAULT_GROQ_MODEL if key.startswith('gsk_') else DEFAULT_XAI_MODEL
    return key, endpoint, model


MAX_REQUESTS_PER_MINUTE = int(os.getenv('GROK_RPM', '60'))
MAX_CONCURRENT = int(os.getenv('GROK_CONCURRENCY', '4'))
REQUEST_TIMEOUT = float(os.getenv('GROK_TIMEOUT', '40'))
CACHE_MAX = 512
CACHE_TTL = 60 * 10

_semaphore: Optional[asyncio.Semaphore] = None
_rate_lock = asyncio.Lock()
_rate_state = {'window_start': 0.0, 'count': 0}
_cache: 'OrderedDict[str, tuple[float, str]]' = OrderedDict()
_session: Optional[aiohttp.ClientSession] = None


def is_enabled() -> bool:
    return bool(GROK_API_KEYS)


def _cache_key(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _cache_get(key: str) -> Optional[str]:
    item = _cache.get(key)
    if not item:
        return None
    ts, value = item
    if time.time() - ts > CACHE_TTL:
        _cache.pop(key, None)
        return None
    _cache.move_to_end(key)
    return value


def _cache_put(key: str, value: str) -> None:
    _cache[key] = (time.time(), value)
    _cache.move_to_end(key)
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)


async def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(max(1, MAX_CONCURRENT))
    return _semaphore


async def _get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            headers={'Content-Type': 'application/json'},
            trust_env=True,
        )
    return _session


def status_summary() -> str:
    n = len(GROK_API_KEYS)
    proxy = GROK_PROXY or '(none)'
    return f'AI enabled={is_enabled()} keys={n} proxy={proxy}'


async def close() -> None:
    global _session
    if _session and not _session.closed:
        await _session.close()
    _session = None


async def _rate_limit() -> None:
    async with _rate_lock:
        now = time.time()
        if now - _rate_state['window_start'] >= 60:
            _rate_state['window_start'] = now
            _rate_state['count'] = 0
        if _rate_state['count'] >= MAX_REQUESTS_PER_MINUTE:
            wait = 60 - (now - _rate_state['window_start']) + 0.5
            logger.warning('AI rate limit reached, sleeping %.1fs', wait)
            await asyncio.sleep(wait)
            _rate_state['window_start'] = time.time()
            _rate_state['count'] = 0
        _rate_state['count'] += 1


async def _chat(prompt: str, system: str = '', image_url: str = None, history: list | None = None) -> Optional[str]:
    if not is_enabled():
        return None
    hist_key = ''
    if history:
        hist_key = '\n'.join(str(m.get('role', '')) + ':' + str(m.get('content', '')) for m in history)
    key = _cache_key(system + '\n' + prompt + '\n' + (image_url or '') + '\n' + hist_key)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    await _rate_limit()
    sem = await _get_semaphore()
    async with sem:
        session = await _get_session()
        for attempt in range(4):
            api_key, endpoint, model = _pick_key()
            if not api_key:
                return None

            messages = [{'role': 'system', 'content': system or 'You are a helpful assistant.'}]
            if history:
                for _m in history[-8:]:
                    _role = _m.get('role')
                    _content = _m.get('content')
                    if _role in ('user', 'assistant') and _content:
                        messages.append({'role': _role, 'content': _content})

            if image_url:
                messages.append({
                    'role': 'user',
                    'content': [
                        {'type': 'text', 'text': prompt},
                        {'type': 'image_url', 'image_url': {'url': image_url}},
                    ],
                })
                if model in ['openai/gpt-oss-20b', 'openai/gpt-oss-120b']:
                    model = 'llama-3.2-11b-vision-preview'
            else:
                messages.append({'role': 'user', 'content': prompt})

            payload = {
                'model': model,
                'messages': messages,
                'temperature': 0.75,
                'max_tokens': 2048,
            }
            headers = {'Authorization': f'Bearer {api_key}'}
            post_kwargs = {'json': payload, 'headers': headers}
            if GROK_PROXY:
                post_kwargs['proxy'] = GROK_PROXY
            try:
                async with session.post(endpoint, **post_kwargs) as resp:
                    if resp.status in (401, 403):
                        body = await resp.text()
                        logger.warning('AI key invalid/forbidden (%s): %.120s', resp.status, body)
                        _failed_keys.add(api_key)
                        if len(_failed_keys) >= len(GROK_API_KEYS):
                            logger.warning('All AI keys failed. Falling back to Pollinations.ai')
                            return await _pollinations_chat(prompt, system, image_url)
                        continue
                    if resp.status == 404:
                        body = await resp.text()
                        logger.warning('AI 404 model not found (%s): %.200s', model, body)
                        _failed_models.add(model)
                        continue
                    if resp.status == 429:
                        retry = min(20, 2 ** attempt * 2)
                        logger.warning('AI 429, retry in %ss', retry)
                        await asyncio.sleep(retry)
                        continue
                    if resp.status >= 500:
                        await asyncio.sleep(min(10, 2 ** attempt))
                        continue
                    if resp.status != 200:
                        body = await resp.text()
                        logger.warning('AI HTTP %s: %.200s', resp.status, body)
                        return None
                    data = await resp.json()
                    msg = (data.get('choices') or [{}])[0].get('message', {}).get('content', '')
                    if not msg:
                        return None
                    _cache_put(key, msg)
                    return msg
            except asyncio.TimeoutError:
                logger.warning('AI timeout (attempt %s)', attempt + 1)
            except aiohttp.ClientError as e:
                logger.warning('AI client error: %s', e)
            except Exception as e:
                logger.exception('AI unexpected error: %s', e)
                return None
    return None


async def chat_with_system(system: str, user: str, image_url: str = None, history: list | None = None) -> Optional[str]:
    """Generic chat with a custom system prompt, optional image and history."""
    if image_url:
        return await _chat(user, system=system, image_url=image_url, history=history)
    return await _chat(user, system=system, history=history)


async def _pollinations_chat(prompt: str, system: str = '', image_url: str = None) -> Optional[str]:
    import urllib.parse
    session = await _get_session()
    full_prompt = f"{system}\n\nUser: {prompt}\nAssistant:"
    if image_url:
        full_prompt += f"\n[Image: {image_url}]"
    encoded_prompt = urllib.parse.quote(full_prompt)
    url = f"https://text.pollinations.ai/{encoded_prompt}?model=openai"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=45)) as resp:
            if resp.status == 200:
                return await resp.text()
            logger.error(f'Pollinations GET failed: {resp.status}')
            return None
    except Exception as e:
        logger.error(f'Pollinations GET exception: {e}')
        return None


async def classify_message_quality(text: str) -> Optional[float]:
    if not text or len(text.strip()) < 3:
        return 0.0
    prompt = (
        'Classify the following Telegram group message. Reply with a single JSON '
        'object: {"score": <number between 0 and 1>, "spam": <true|false>, '
        '"reason": "<short>"}. Score 0 means spam/useless, 1 means genuine '
        'meaningful contribution. Message: ' + text[:1500]
    )
    raw = await _chat(prompt, system='You output strict JSON only, no prose.')
    if not raw:
        return None
    try:
        start = raw.find('{')
        end = raw.rfind('}')
        if start < 0 or end < 0:
            return None
        data = json.loads(raw[start:end + 1])
        return max(0.0, min(1.0, float(data.get('score', 0))))
    except Exception:
        return None


async def batch_quality(texts: list[str]) -> Optional[list[float]]:
    if not texts:
        return []
    texts = texts[:20]
    joined = '\n---\n'.join(f'[{i}] {t[:400]}' for i, t in enumerate(texts))
    prompt = (
        'For each bracketed message, output a JSON array of objects '
        '[{"i": <index>, "score": <0..1>, "spam": <bool>}, ...] using only '
        'valid JSON. Messages:\n' + joined
    )
    raw = await _chat(prompt, system='You output strict JSON only, no prose.')
    if not raw:
        return None
    try:
        start = raw.find('[')
        end = raw.rfind(']')
        if start < 0 or end < 0:
            return None
        arr = json.loads(raw[start:end + 1])
        scores = [0.0] * len(texts)
        for row in arr:
            i = int(row.get('i', -1))
            if 0 <= i < len(texts):
                scores[i] = max(0.0, min(1.0, float(row.get('score', 0))))
        return scores
    except Exception:
        return None
