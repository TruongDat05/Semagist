"""Semagist transactional email rendering (Jinja2) and provider-agnostic delivery.

Supports verified TLS SMTP (default, e.g. Gmail SMTP) and Resend HTTP API so
migrating to Resend with a custom domain only requires environment configuration.
Delivery never logs message bodies, codes, tokens, recipients, or credentials.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, replace
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid
import logging
from pathlib import Path
import re
import smtplib
import ssl
from typing import Literal, Protocol
from urllib.parse import quote, urlsplit

from fastapi import HTTPException
import httpx
from jinja2 import Environment, FileSystemLoader, select_autoescape

from backend.app.core.config import DEFAULT_MAIL_FROM_NAME, get_settings

logger = logging.getLogger(__name__)

EmailKind = Literal['verification', 'welcome', 'password_reset', 'password_changed']
SUBJECTS: dict[EmailKind, str] = {
    'verification': 'Verify your Semagist account',
    'welcome': 'Welcome to Semagist',
    'password_reset': 'Reset your Semagist password',
    'password_changed': 'Your password has been changed',
}

TEMPLATES_DIR = Path(__file__).resolve().parent / 'templates' / 'email'
_TEMPLATE_ENV = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(['html', 'html.j2', 'xml']),
    trim_blocks=True,
    lstrip_blocks=True,
)

# PNG rendition of web/src/components/BrandMark.tsx, attached by content ID for
# clients that block external images. Rendering needs no image dependency.
_LOGO = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAYAAADimHc4AAAB5klEQVR4nO3cW1KrUABE'
    '0dZyrBmUk8UPK4rmAZxguhv3+rZuQW9CYuqKBAAAAAAAAOApXhZ/4jRNTziOb+8vy8'
    'f0iGefj3T3nN6eeRyrzAfaK4Zj9JXyAsydhxsNETz82fUTSz3wtSFSj1+6OIdX13EM'
    'WTNs8vhXdAWQ7g9cNr7UGEC6PnTh+NLIm3DKx8TTNH0dy9bxU85BiZ+C5uMsnciW4'
    'f969EF5AeZGr/Br/0aojveA0RHDx5daAkjbxywYX2oKcFDHDFBy9UtNAba8ERf9Tt'
    'ARYGTQkgj5AR4ZsiBCfoCDyw6wxxUc/irIDvAPEMCMAGYEMCOAWXaAPb5SCP9aIjvA'
    'P5Af4JErOPzqlxoCSGNDFowvtQSQtg1aMr7UFED6HHZp3KLxpbYAB0QAMwKYEcCMAG'
    'YEMCOAGQHMCGBGADMCmBHAjABmBDAjgBkBzAhgRgAzApgRwIwAZgQwI4AZAcwIYEYA'
    's+2Pq2l7jmj4X0lmPy9IGnuOaPjoc123IJ6aGKBs4CW3X9IHO1G7G7fP26+Asv9nH'
    '+3OlvdvQUT4c/kD73ErDL6QYg/swkiI4OHPej4F8dTEAGtHLRlfagtwQH0B+DNV7Ik'
    'AZgQwq7pf/vD794Kye/8xnKaJLw0BAAAAAJt8AFJaf9M4+9YkAAAAAElFTkSuQmCC'
)


@dataclass(frozen=True)
class InlineImage:
    content_id: str
    filename: str
    maintype: str
    subtype: str
    data: bytes


@dataclass(frozen=True)
class RenderedEmail:
    kind: EmailKind
    subject: str
    sender: Address
    recipient: Address
    reply_to: Address
    text_body: str
    html_body: str
    inline_images: tuple[InlineImage, ...]
    headers: dict[str, str]
    idempotency_key: str = ''

    def to_email_message(self) -> EmailMessage:
        message = EmailMessage()
        message['Subject'] = self.subject
        message['From'] = self.sender
        message['To'] = self.recipient
        message['Reply-To'] = self.reply_to
        message['Date'] = formatdate(localtime=False, usegmt=True)
        message['Message-ID'] = make_msgid(domain=self.sender.domain)
        for header_name, header_value in self.headers.items():
            message[header_name] = header_value
        message.set_content(self.text_body)
        message.add_alternative(self.html_body, subtype='html')
        html_part = message.get_payload()[-1]
        for image in self.inline_images:
            html_part.add_related(
                image.data,
                maintype=image.maintype,
                subtype=image.subtype,
                cid=f'<{image.content_id}>',
                disposition='inline',
                filename=image.filename,
            )
        return message


class EmailTransport(Protocol):
    """Transport interface so SMTP and API providers (e.g. Resend) are interchangeable."""

    def send(self, payload: RenderedEmail) -> None:
        ...


def _frontend_url() -> str:
    settings = get_settings()
    value = getattr(settings, 'auth_frontend_url', '').rstrip('/')
    parsed = urlsplit(value)
    if (
        not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.scheme not in ('https', 'http')
        or (
            parsed.scheme == 'http'
            and not (
                settings.app.environment == 'development'
                and parsed.hostname in ('localhost', '127.0.0.1', '::1')
            )
        )
    ):
        raise ValueError('Configure a secure AUTH_FRONTEND_URL.')
    # Reject malformed ports and control characters rather than sending an unusable link.
    parsed.port
    if any(ord(character) < 33 for character in value):
        raise ValueError('Invalid AUTH_FRONTEND_URL.')
    return value


def _mailbox(value: str, *, display_name: bool = False, default_display_name: str = '') -> Address:
    if not value or '\r' in value or '\n' in value:
        raise ValueError('Invalid email header.')
    if display_name:
        addresses = getaddresses([value])
        if len(addresses) != 1:
            raise ValueError('Exactly one sender is required.')
        name, address = addresses[0]
        resolved_name = name.strip() or default_display_name.strip()
        result = Address(display_name=resolved_name, addr_spec=address)
    else:
        result = Address(addr_spec=value)
    if not result.username or not result.domain:
        raise ValueError('A complete email address is required.')
    return result


def _mask_recipient(email: str) -> str:
    local, _, domain = str(email or '').partition('@')
    if not domain:
        return 'invalid-recipient'
    prefix = local[:2] + '***' if len(local) > 2 else '***'
    return f'{prefix}@{domain}'


def _build_template_context(
    kind: EmailKind,
    *,
    name: str,
    code: str,
    token: str,
    app_url: str,
) -> dict[str, object]:
    settings = get_settings()
    clean_name = name.strip()
    greeting = f'Hi {clean_name},' if clean_name else 'Hello,'
    context: dict[str, object] = {
        'subject': SUBJECTS[kind],
        'greeting': greeting,
        'app_url': app_url,
    }
    if kind == 'verification':
        if not re.fullmatch(rf'[0-9]{{{settings.otp_length}}}', code):
            raise ValueError('A six-digit verification code is required.')
        context.update({
            'code': code,
            'expiration_minutes': settings.otp_expiration_minutes,
            'action_label': 'Verify my account',
            'action_url': f'{app_url}/?auth=verify',
        })
    elif kind == 'welcome':
        context.update({
            'action_label': 'Open Semagist',
            'action_url': f'{app_url}/',
        })
    elif kind == 'password_reset':
        if not re.fullmatch(r'[A-Za-z0-9_-]{32,512}', token):
            raise ValueError('A secure password reset token is required.')
        context.update({
            'action_label': 'Reset password',
            'action_url': f"{app_url}/?auth=reset#reset_token={quote(token, safe='')}",
        })
    else:
        context.update({
            'action_label': 'Secure my account',
            'action_url': f'{app_url}/?auth=forgot',
        })
    return context


def render_email_payload(
    kind: EmailKind,
    email: str,
    *,
    name: str = '',
    code: str = '',
    token: str = '',
) -> RenderedEmail:
    """Render Jinja2 HTML + plain-text versions and validate headers/inputs."""
    if kind not in SUBJECTS:
        raise ValueError('Unknown transactional email kind.')
    settings = get_settings()
    app_url = _frontend_url()
    context = _build_template_context(kind, name=name, code=code, token=token, app_url=app_url)

    default_name = getattr(settings, 'mail_from_name', '') or DEFAULT_MAIL_FROM_NAME
    sender = _mailbox(settings.smtp_from, display_name=True, default_display_name=default_name)
    recipient = _mailbox(email)
    reply_to_raw = getattr(settings, 'email_reply_to', '').strip()
    reply_to = _mailbox(reply_to_raw, display_name=True, default_display_name=default_name) if reply_to_raw else sender

    text_body = _TEMPLATE_ENV.get_template(f'{kind}.txt.j2').render(**context).strip() + '\n'
    html_body = _TEMPLATE_ENV.get_template(f'{kind}.html.j2').render(**context)

    return RenderedEmail(
        kind=kind,
        subject=SUBJECTS[kind],
        sender=sender,
        recipient=recipient,
        reply_to=reply_to,
        text_body=text_body,
        html_body=html_body,
        inline_images=(
            InlineImage(
                content_id='semagist-logo',
                filename='semagist-logo.png',
                maintype='image',
                subtype='png',
                data=_LOGO,
            ),
        ),
        headers={
            'Auto-Submitted': 'auto-generated',
            'X-Auto-Response-Suppress': 'OOF, AutoReply',
        },
    )


def render_email(
    kind: EmailKind,
    email: str,
    *,
    name: str = '',
    code: str = '',
    token: str = '',
) -> EmailMessage:
    """Build a multipart message with a plain alternative and an embedded logo."""
    return render_email_payload(kind, email, name=name, code=code, token=token).to_email_message()


class SmtpEmailTransport:
    """Verified TLS SMTP transport (supports Gmail SMTP SSL/465 and STARTTLS/587)."""

    def __init__(self, settings):
        self.settings = settings

    def send(self, payload: RenderedEmail) -> None:
        settings = self.settings
        recipient_hint = _mask_recipient(str(payload.recipient))
        message = payload.to_email_message()
        context = ssl.create_default_context(cafile=settings.smtp_ca_file or None)
        if settings.smtp_security == 'ssl':
            connection = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30, context=context)
        elif settings.smtp_security == 'starttls':
            connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
        else:
            raise ValueError('SMTP requires verified TLS.')
        with connection as smtp:
            if settings.smtp_security == 'starttls':
                if hasattr(smtp, 'ehlo'):
                    smtp.ehlo()
                smtp.starttls(context=context)
                if hasattr(smtp, 'ehlo'):
                    smtp.ehlo()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
            refused = smtp.send_message(message)
            if refused:
                raise smtplib.SMTPException(f'Recipient refused ({len(refused)})')
        logger.info(
            'Transactional email delivered (provider=smtp, kind=%s, recipient=%s, host=%s:%s, security=%s).',
            payload.kind,
            recipient_hint,
            settings.smtp_host,
            settings.smtp_port,
            settings.smtp_security,
        )


class ResendEmailTransport:
    """Resend REST API transport for custom-domain production delivery."""

    def __init__(self, settings):
        self.settings = settings

    def send(self, payload: RenderedEmail) -> None:
        settings = self.settings
        recipient_hint = _mask_recipient(str(payload.recipient))
        body: dict[str, object] = {
            'from': str(payload.sender),
            'to': [str(payload.recipient)],
            'reply_to': str(payload.reply_to),
            'subject': payload.subject,
            'html': payload.html_body,
            'text': payload.text_body,
            'headers': payload.headers,
            'attachments': [
                {
                    'filename': image.filename,
                    'content': base64.b64encode(image.data).decode('ascii'),
                    'content_id': image.content_id,
                    'content_type': f'{image.maintype}/{image.subtype}',
                }
                for image in payload.inline_images
            ],
        }
        response = httpx.post(
            settings.resend_api_url,
            headers={
                'Authorization': f'Bearer {settings.resend_api_key}',
                'Content-Type': 'application/json',
                **({'Idempotency-Key': payload.idempotency_key} if payload.idempotency_key else {}),
            },
            json=body,
            timeout=30.0,
        )
        response.raise_for_status()
        logger.info(
            'Transactional email delivered (provider=resend, kind=%s, recipient=%s).',
            payload.kind,
            recipient_hint,
        )


def get_email_transport(settings=None) -> EmailTransport:
    """Select the active email provider from configuration and validate credentials."""
    settings = settings or get_settings()
    provider = getattr(settings, 'email_provider', 'smtp')
    if provider == 'resend':
        if not getattr(settings, 'resend_api_key', '') or not settings.smtp_from:
            logger.warning('Transactional email skipped (provider=resend): RESEND_API_KEY or sender address not configured.')
            raise HTTPException(503, 'Account email is temporarily unavailable. Please try again later.')
        return ResendEmailTransport(settings)
    if provider == 'smtp':
        if not settings.smtp_host or not settings.smtp_from:
            logger.warning('Transactional email skipped (provider=smtp): SMTP_HOST or SMTP_FROM not configured.')
            raise HTTPException(503, 'Account email is temporarily unavailable. Please try again later.')
        return SmtpEmailTransport(settings)
    raise ValueError(f'Unsupported email provider: {provider}')


def deliver_email(
    kind: EmailKind,
    email: str,
    *,
    name: str = '',
    code: str = '',
    token: str = '',
    idempotency_key: str = '',
) -> None:
    """Send transactional email via configured transport; failures never masquerade as delivery."""
    settings = get_settings()
    transport = get_email_transport(settings)
    recipient_hint = _mask_recipient(email)
    try:
        payload = render_email_payload(kind, email, name=name, code=code, token=token)
        if idempotency_key:
            payload = replace(payload, idempotency_key=idempotency_key)
        transport.send(payload)
    except (OSError, smtplib.SMTPException, httpx.HTTPError, ValueError) as error:
        logger.warning(
            'Transactional email delivery failed (provider=%s, kind=%s, recipient=%s, error=%s).',
            getattr(settings, 'email_provider', 'smtp'),
            kind,
            recipient_hint,
            type(error).__name__,
        )
        raise HTTPException(503, 'We could not deliver your account email. Please try again later.') from error
