"""
Shared asynchronous Telegram Bot HTTP transport and unified TelegramSender service.
Features:
- message_thread_id support across commands, alerts, and reports
- HTML-safe >4096-character splitting on clean newline boundaries
- Bounded retry on HTTP 429 (honoring retry_after) and transient 5xx/timeouts
- Structured error logging (status + Telegram description, never bot tokens)
"""

import asyncio
import html
import logging
import re
from typing import Optional, Dict, Any, List
import httpx

logger = logging.getLogger("WarEraTelegramBase")

TELEGRAM_MAX_LEN = 4096
_HTML_TAG_RE = re.compile(r"<(/?)([a-zA-Z0-9]+)(?:\s[^>]*)?>")
_TRACKED_TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "a", "blockquote"}


def escape_html(value: Any) -> str:
    """Safely escapes untrusted/dynamic text for Telegram HTML parse_mode."""
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def format_int(value: Any) -> str:
    """Formats an integer with space thousand separators without mutating prose commas."""
    if value is None:
        return "—"
    try:
        return f"{int(value):,}".replace(",", " ")
    except (ValueError, TypeError):
        return str(value)


def pluralize_uk(n: int, one: str, few: str, many: str) -> str:
    """Ukrainian grammatical pluralization helper."""
    abs_n = abs(int(n))
    mod100 = abs_n % 100
    mod10 = abs_n % 10
    if 11 <= mod100 <= 19:
        return many
    if mod10 == 1:
        return one
    if 2 <= mod10 <= 4:
        return few
    return many


def _update_open_tags(text: str, open_tags: List[tuple[str, str]]) -> List[tuple[str, str]]:
    stack = list(open_tags)
    for m in _HTML_TAG_RE.finditer(text):
        is_close = m.group(1) == "/"
        tag = m.group(2).lower()
        if tag not in _TRACKED_TAGS:
            continue
        if not is_close:
            stack.append((tag, m.group(0)))
        else:
            for idx in range(len(stack) - 1, -1, -1):
                if stack[idx][0] == tag:
                    stack.pop(idx)
                    break
    return stack


def split_telegram_message(
    text: str,
    max_len: int = TELEGRAM_MAX_LEN,
    parse_mode: Optional[str] = "HTML",
) -> List[str]:
    """Splits a message cleanly on newline boundaries under max_len.

    When parse_mode == 'HTML', closes open formatting tags at the end of each
    chunk and reopens them at the start of the next chunk.
    """
    if not text:
        return [""]
    if len(text) <= max_len:
        return [text]

    is_html = (parse_mode or "").upper() == "HTML"
    raw_chunks: List[str] = []
    current = ""
    effective_limit = max(200, max_len - (128 if is_html else 0))

    for line in text.splitlines(keepends=True):
        if len(line) > effective_limit:
            if current:
                raw_chunks.append(current.rstrip("\n"))
                current = ""
            start = 0
            while start < len(line):
                piece = line[start : start + effective_limit]
                raw_chunks.append(piece.rstrip("\n") if start + effective_limit >= len(line) else piece)
                start += effective_limit
            continue
        if len(current) + len(line) > effective_limit:
            if current:
                raw_chunks.append(current.rstrip("\n"))
            current = line
        else:
            current += line
    if current:
        raw_chunks.append(current.rstrip("\n"))

    if not is_html or len(raw_chunks) <= 1:
        return [c for c in raw_chunks if c] or [""]

    balanced: List[str] = []
    open_tags: List[tuple[str, str]] = []
    for chunk in raw_chunks:
        prefix = "".join(open_tag for _, open_tag in open_tags)
        open_tags = _update_open_tags(chunk, open_tags)
        suffix = "".join(f"</{tag}>" for tag, _ in reversed(open_tags))
        balanced.append(f"{prefix}{chunk}{suffix}")
    return balanced


class TelegramSender:
    """Unified async Telegram Bot API sender with retry, topic support, and splitting."""

    def __init__(self, token: Optional[str] = None, timeout: float = 35.0):
        self.token = (token or "").strip()
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.token else ""
        self._timeout = timeout
        self._http_client: Optional[httpx.AsyncClient] = None

    async def get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=self._timeout)
        return self._http_client

    async def close(self):
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    @staticmethod
    def _extract_error_description(resp: httpx.Response) -> str:
        try:
            body = resp.json()
            if isinstance(body, dict):
                return str(body.get("description") or "")[:300]
        except Exception:
            pass
        return (getattr(resp, "text", "") or "")[:300]

    @staticmethod
    def _extract_retry_after(resp: httpx.Response) -> float:
        try:
            body = resp.json()
            if isinstance(body, dict):
                val = (body.get("parameters") or {}).get("retry_after")
                if val is not None:
                    return max(0.2, min(10.0, float(val)))
        except Exception:
            pass
        return 1.0

    async def _post_with_retry(
        self,
        method_name: str,
        payload: Dict[str, Any],
        max_attempts: int = 3,
    ) -> Optional[httpx.Response]:
        if not self.token:
            return None
        client = await self.get_client()
        url = f"{self.base_url}/{method_name}"

        for attempt in range(max_attempts):
            try:
                resp = await client.post(url, json=payload)
                if resp.status_code == 200:
                    return resp
                if resp.status_code == 429 and attempt < max_attempts - 1:
                    wait_s = self._extract_retry_after(resp)
                    logger.warning(
                        "Telegram %s HTTP 429 (chat_id=%s); retrying in %.2fs (%d/%d).",
                        method_name,
                        payload.get("chat_id"),
                        wait_s,
                        attempt + 1,
                        max_attempts,
                    )
                    await asyncio.sleep(wait_s)
                    continue
                if 500 <= resp.status_code < 600 and attempt < max_attempts - 1:
                    wait_s = min(4.0, 0.5 * (2 ** attempt))
                    logger.warning(
                        "Telegram %s HTTP %d (chat_id=%s); retrying in %.2fs (%d/%d).",
                        method_name,
                        resp.status_code,
                        payload.get("chat_id"),
                        wait_s,
                        attempt + 1,
                        max_attempts,
                    )
                    await asyncio.sleep(wait_s)
                    continue

                desc = self._extract_error_description(resp)
                logger.error(
                    "Telegram %s failed (status=%s, chat_id=%s, desc=%r).",
                    method_name,
                    resp.status_code,
                    payload.get("chat_id"),
                    desc,
                )
                return None
            except Exception as e:
                if attempt < max_attempts - 1:
                    await asyncio.sleep(min(4.0, 0.5 * (2 ** attempt)))
                    continue
                logger.error(
                    "Telegram %s exception (chat_id=%s): %s",
                    method_name,
                    payload.get("chat_id"),
                    e,
                )
                return None
        return None

    async def send_message(
        self,
        chat_id: str,
        text: str,
        reply_markup: Optional[dict] = None,
        message_thread_id: Optional[int] = None,
        parse_mode: Optional[str] = "HTML",
        disable_web_page_preview: bool = True,
        link_preview_options: Optional[Dict[str, Any]] = None,
    ) -> Optional[int]:
        if not self.token:
            return None
        chunks = split_telegram_message(text, TELEGRAM_MAX_LEN, parse_mode=parse_mode)
        last_msg_id: Optional[int] = None
        for idx, chunk in enumerate(chunks):
            payload: Dict[str, Any] = {
                "chat_id": chat_id,
                "text": chunk,
            }
            if link_preview_options is not None:
                payload["link_preview_options"] = link_preview_options
            else:
                payload["disable_web_page_preview"] = disable_web_page_preview
            if parse_mode:
                payload["parse_mode"] = parse_mode
            if message_thread_id is not None:
                payload["message_thread_id"] = message_thread_id
            # Attach reply_markup only to the final chunk
            if reply_markup and idx == len(chunks) - 1:
                payload["reply_markup"] = reply_markup
            resp = await self._post_with_retry("sendMessage", payload)
            if resp is None:
                return None
            try:
                last_msg_id = resp.json().get("result", {}).get("message_id")
            except Exception:
                last_msg_id = last_msg_id
        return last_msg_id

    async def edit_message(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: Optional[dict] = None,
        parse_mode: Optional[str] = "HTML",
        disable_web_page_preview: bool = True,
    ) -> bool:
        if not self.token:
            return False
        chunks = split_telegram_message(text, TELEGRAM_MAX_LEN, parse_mode=parse_mode)
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": chunks[0],
            "disable_web_page_preview": disable_web_page_preview,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        client = await self.get_client()
        url = f"{self.base_url}/editMessageText"
        try:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                return True
            desc = self._extract_error_description(resp)
            if resp.status_code == 400 and "message is not modified" in desc.lower():
                return True
            if resp.status_code == 429 or (500 <= resp.status_code < 600):
                retry_resp = await self._post_with_retry("editMessageText", payload)
                return retry_resp is not None
            logger.error(
                "Telegram editMessageText failed (status=%s, chat_id=%s, desc=%r).",
                resp.status_code,
                chat_id,
                desc,
            )
            return False
        except Exception as e:
            logger.error("Telegram editMessageText exception (chat_id=%s): %s", chat_id, e)
            return False

    async def answer_callback(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ):
        if not self.token:
            return
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
            payload["show_alert"] = show_alert
        await self._post_with_retry("answerCallbackQuery", payload, max_attempts=1)


class BaseTelegramBot:
    def __init__(self, token: Optional[str] = None):
        self.token = (token or "").strip()
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.token else ""
        self._sender = TelegramSender(token=self.token)

    @property
    def _http_client(self) -> Optional[httpx.AsyncClient]:
        return self._sender._http_client

    @_http_client.setter
    def _http_client(self, value: Optional[httpx.AsyncClient]):
        self._sender._http_client = value

    async def get_client(self) -> httpx.AsyncClient:
        return await self._sender.get_client()

    async def close(self):
        await self._sender.close()

    async def send_message(
        self,
        chat_id: str,
        text: str,
        reply_markup: Optional[dict] = None,
        message_thread_id: Optional[int] = None,
        parse_mode: Optional[str] = "HTML",
        disable_web_page_preview: bool = True,
        link_preview_options: Optional[Dict[str, Any]] = None,
    ) -> Optional[int]:
        return await self._sender.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            message_thread_id=message_thread_id,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
            link_preview_options=link_preview_options,
        )

    async def edit_message(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: Optional[dict] = None,
        parse_mode: Optional[str] = "HTML",
        disable_web_page_preview: bool = True,
    ) -> bool:
        return await self._sender.edit_message(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        )

    async def answer_callback(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ):
        await self._sender.answer_callback(
            callback_query_id=callback_query_id,
            text=text,
            show_alert=show_alert,
        )
