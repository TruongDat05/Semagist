"""Transactional messages retain security content and require verified SMTP TLS."""

import smtplib
import ssl

from fastapi import HTTPException
import httpx
import pytest

from backend.app.core.config import get_settings
from backend.app import transactional_email as mail


@pytest.fixture
def email_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, 'auth_frontend_url', 'https://semagist.example')
    monkeypatch.setattr(settings, 'smtp_from', 'Semagist <noreply@semagist.example>')
    monkeypatch.setattr(settings, 'smtp_host', 'smtp.semagist.example')
    monkeypatch.setattr(settings, 'smtp_ca_file', '')
    return settings


@pytest.mark.parametrize(('kind', 'subject', 'action'), [
    ('verification', 'Verify your Semagist account', 'Verify my account'),
    ('welcome', 'Welcome to Semagist', 'Open Semagist'),
    ('password_reset', 'Reset your Semagist password', 'Reset password'),
    ('password_changed', 'Your password has been changed', 'Secure my account'),
])
def test_branded_multipart_messages_have_exact_subject_and_escape_user_input(email_settings, kind, subject, action):
    message = mail.render_email(kind, 'researcher@example.com', name='<script>alert("x")</script>', code='012345', token='a' * 43)
    assert message['Subject'] == subject
    assert str(message['To']) == 'researcher@example.com'
    assert str(message['From']) == 'Semagist <noreply@semagist.example>'
    plain, html = message.get_body(preferencelist=('plain',)), message.get_body(preferencelist=('html',))
    assert plain and html
    assert '====' not in plain.get_content()
    assert '====' not in html.get_content()
    assert action in plain.get_content() and action in html.get_content()
    assert '<script>' not in html.get_content()
    assert '&lt;script&gt;' in html.get_content()
    assert 'max-width:600px' in html.get_content()
    assert 'cid:semagist-logo' in html.get_content()
    logo = next(part for part in message.walk() if part.get_content_type() == 'image/png')
    assert logo['Content-ID'] == '<semagist-logo>'
    assert logo.get_payload(decode=True).startswith(b'\x89PNG\r\n\x1a\n')
    if kind == 'verification':
        plain_text, html_text = plain.get_content(), html.get_content()
        assert '012345' in plain_text and '012345' in html_text
        assert '5 minutes' in plain_text and '5 minutes' in html_text
        assert 'Never share' in plain_text and 'Never share' in html_text
        assert '#faf8f5' in html_text and '#2563eb' in html_text
        assert 'v:roundrect' in html_text and 'X-Auto-Response-Suppress' in message
    if kind == 'password_reset':
        assert 'https://semagist.example/?auth=reset#reset_token=' + 'a' * 43 in plain.get_content()
        assert '30 minutes' in plain.get_content()
        assert 'only be used once' in plain.get_content()
    assert message['Auto-Submitted'] == 'auto-generated'
    assert message['Date'] and message['Message-ID']


@pytest.mark.parametrize('recipient', ['victim@example.com\r\nBcc: attacker@example.com', 'a@example.com,b@example.com', 'not-an-email'])
def test_reject_header_injection_and_multiple_recipients(email_settings, recipient):
    with pytest.raises(ValueError):
        mail.render_email('welcome', recipient)


@pytest.mark.parametrize('url', ['https://attacker@example.com', 'javascript:alert(1)', 'https://semagist.example/?next=evil', 'https://semagist.example/#evil', 'http://semagist.example', 'https://semagist.example/\nthing'])
def test_security_links_use_valid_configured_frontend_url(email_settings, monkeypatch, url):
    monkeypatch.setattr(email_settings, 'auth_frontend_url', url)
    with pytest.raises(ValueError):
        mail.render_email('welcome', 'researcher@example.com')


def test_production_never_sends_plain_http_links(email_settings, monkeypatch):
    monkeypatch.setattr(email_settings, 'auth_frontend_url', 'http://localhost:5173')
    assert 'http://localhost:5173/' in mail.render_email('welcome', 'researcher@example.com').get_body(('plain',)).get_content()
    monkeypatch.setattr(email_settings.app, 'environment', 'production')
    with pytest.raises(ValueError):
        mail.render_email('welcome', 'researcher@example.com')


@pytest.mark.parametrize('mode', ['ssl', 'starttls'])
def test_smtp_authentication_and_delivery_require_verified_tls(email_settings, monkeypatch, mode):
    monkeypatch.setattr(email_settings, 'smtp_security', mode)
    monkeypatch.setattr(email_settings, 'smtp_username', 'smtp-user')
    monkeypatch.setattr(email_settings, 'smtp_password', 'smtp-secret')
    events = []

    class SMTP:
        def __init__(self, host, port, **kwargs):
            assert host == email_settings.smtp_host
            assert port == email_settings.smtp_port
            if mode == 'ssl':
                assert kwargs['context'].verify_mode == ssl.CERT_REQUIRED
                assert kwargs['context'].check_hostname
                events.append('tls')

        def __enter__(self): return self
        def __exit__(self, *args): pass

        def starttls(self, *, context):
            assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
            events.append('tls')

        def login(self, username, password):
            assert events == ['tls']
            assert (username, password) == ('smtp-user', 'smtp-secret')
            events.append('login')

        def send_message(self, message):
            assert events == ['tls', 'login']
            assert message['Subject'] == 'Welcome to Semagist'
            events.append('send')
            return {}

    monkeypatch.setattr(mail.smtplib, 'SMTP_SSL', SMTP)
    monkeypatch.setattr(mail.smtplib, 'SMTP', SMTP)
    mail.deliver_email('welcome', 'researcher@example.com')
    assert events == ['tls', 'login', 'send']


def test_unconfigured_or_failed_smtp_fails_closed_without_leaking_secrets(email_settings, monkeypatch):
    monkeypatch.setattr(email_settings, 'smtp_host', '')
    with pytest.raises(HTTPException) as error:
        mail.deliver_email('password_reset', 'researcher@example.com', token='a' * 43)
    assert error.value.status_code == 503
    monkeypatch.setattr(email_settings, 'smtp_host', 'smtp.semagist.example')
    monkeypatch.setattr(email_settings, 'smtp_security', 'ssl')

    def refused(*args, **kwargs):
        raise smtplib.SMTPAuthenticationError(535, b'private SMTP information')

    monkeypatch.setattr(mail.smtplib, 'SMTP_SSL', refused)
    with pytest.raises(HTTPException) as error:
        mail.deliver_email('password_reset', 'researcher@example.com', token='a' * 43)
    assert error.value.status_code == 503
    assert 'private SMTP information' not in error.value.detail
    assert 'a' * 43 not in error.value.detail


def test_invalid_codes_or_tokens_are_never_rendered(email_settings):
    for invalid in ('12345', '1234567', '１２３４５６', '<b>12</b>'):
        with pytest.raises(ValueError):
            mail.render_email('verification', 'researcher@example.com', code=invalid)
    for invalid in ('short', 'a' * 40 + '\n', 'a' * 40 + '<script>'):
        with pytest.raises(ValueError):
            mail.render_email('password_reset', 'researcher@example.com', token=invalid)


def test_default_sender_display_name_is_semagist_security(monkeypatch):
    monkeypatch.setenv('AUTH_FRONTEND_URL', 'https://semagist.example')
    monkeypatch.setenv('MAIL_FROM_EMAIL', 'security@semagist.example')
    monkeypatch.delenv('MAIL_FROM_NAME', raising=False)
    monkeypatch.delenv('SMTP_FROM', raising=False)
    get_settings.cache_clear()

    settings = get_settings()
    assert settings.mail_from_name == 'Semagist Security'
    assert settings.smtp_from == 'Semagist Security <security@semagist.example>'

    message = mail.render_email('verification', 'researcher@example.com', code='654321')
    assert str(message['From']) == 'Semagist Security <security@semagist.example>'
    assert str(message['Reply-To']) == 'Semagist Security <security@semagist.example>'

    monkeypatch.setattr(settings, 'smtp_from', 'bare@semagist.example')
    bare_message = mail.render_email('verification', 'researcher@example.com', code='654321')
    assert str(bare_message['From']) == 'Semagist Security <bare@semagist.example>'


def test_resend_transport_migration_path_and_fail_closed(email_settings, monkeypatch):
    monkeypatch.setattr(email_settings, 'email_provider', 'resend')
    monkeypatch.setattr(email_settings, 'smtp_from', 'Semagist Security <security@semagist.ai>')
    monkeypatch.setattr(email_settings, 'resend_api_key', '')

    with pytest.raises(HTTPException) as missing_key:
        mail.deliver_email('verification', 'researcher@example.com', code='123456')
    assert missing_key.value.status_code == 503

    monkeypatch.setattr(email_settings, 'resend_api_key', 're_test_secret_key')
    captured = []

    class FakeResponse:
        def raise_for_status(self):
            return None

    def fake_post(url, *, headers, json, timeout):
        captured.append((url, headers, json, timeout))
        return FakeResponse()

    monkeypatch.setattr(mail.httpx, 'post', fake_post)
    mail.deliver_email('verification', 'researcher@example.com', name='Ada', code='123456')

    assert len(captured) == 1
    url, headers, payload, timeout = captured[0]
    assert url == 'https://api.resend.com/emails'
    assert headers['Authorization'] == 'Bearer re_test_secret_key'
    assert payload['from'] == 'Semagist Security <security@semagist.ai>'
    assert payload['to'] == ['researcher@example.com']
    assert payload['subject'] == 'Verify your Semagist account'
    assert '123456' in payload['html'] and '123456' in payload['text']
    assert payload['attachments'][0]['content_id'] == 'semagist-logo'
    assert timeout == 30.0

    def failing_post(*args, **kwargs):
        request = httpx.Request('POST', 'https://api.resend.com/emails')
        response = httpx.Response(401, request=request, text='re_test_secret_key invalid')
        raise httpx.HTTPStatusError('Unauthorized', request=request, response=response)

    monkeypatch.setattr(mail.httpx, 'post', failing_post)
    with pytest.raises(HTTPException) as failed:
        mail.deliver_email('verification', 'researcher@example.com', code='123456')
    assert failed.value.status_code == 503
    assert 're_test_secret_key' not in failed.value.detail
    assert '123456' not in failed.value.detail
