"""Gmail API with a desktop OAuth client and a short-lived loopback callback."""

from __future__ import annotations

import base64
import email.policy
import hashlib
import http.server
import json
import os
import secrets
import socketserver
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from . import errors, mailapi, mailsort
from .shapes import MailItem, MailSettings

MESSAGES = '/messages/'
JSON = 'application/json'


if TYPE_CHECKING:
    from email.message import EmailMessage


def encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def authorization(client_id: str, remember: bool | None) -> dict[str, str]:
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = encoded(hashlib.sha256(verifier.encode()).digest())
    result = {}

    class Callback(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def log_message(self, *args):  # type: ignore
            pass  # the request line contains the code

        def do_GET(self):
            path = urlsplit(self.path)
            params = parse_qs(path.query)
            if path.path != '/' or params.get('state') != [state]:
                self.send_error(400, 'Invalid sign-in request')
                return
            result['code'] = params.get('code', [''])[0]
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(b'Return to the terminal to check your sign-in. You can close this page.')

    class LoopbackServer(http.server.HTTPServer):
        def server_bind(self):
            # The redirect always uses the numeric loopback address. HTTPServer's
            # reverse DNS lookup can block sign-in on a machine without local DNS.
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address  # type: ignore

    with LoopbackServer(('127.0.0.1', 0), Callback) as server:
        redirect = 'http://127.0.0.1:' + str(server.server_port) + '/'
        args = {'client_id': client_id, 'redirect_uri': redirect, 'response_type': 'code', 'state': state,
                'scope': 'https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/' + ('gmail.modify' if mailsort.write_needed() else 'gmail.readonly'),
                'code_challenge': challenge, 'code_challenge_method': 'S256'}
        if remember:
            args.update(access_type='offline', prompt='consent')
        print('Open this Google sign-in link on this computer. Keep it private.\nhttps://accounts.google.com/o/oauth2/v2/auth?' + urlencode(args))
        end = time.monotonic() + 300
        server.timeout = 1
        while not result and time.monotonic() < end:
            server.handle_request()
    if not result.get('code'):
        raise errors.Oops('Google sign-in was declined or expired.')
    return {'code': result['code'], 'code_verifier': verifier, 'redirect_uri': redirect, 'grant_type': 'authorization_code'}


def google(settings: MailSettings, refresh: str | None = None) -> dict[str, Any]:
    secret = os.environ.get('FDB_GMAIL_CLIENT_SECRET')
    if not secret:
        raise errors.Oops('Set FDB_GMAIL_CLIENT_SECRET from your Google desktop client registration.')
    fields = {'client_id': settings['client_id'], 'client_secret': secret}
    if refresh:
        fields.update(grant_type='refresh_token', refresh_token=refresh)
    else:
        fields.update(authorization(settings['client_id'], settings.get('remember')))
    return mailapi.request('oauth2.googleapis.com', '/token', {'Content-Type': 'application/x-www-form-urlencoded'}, urlencode(fields).encode())


class Gmail:
    host = 'gmail.googleapis.com'
    base = '/gmail/v1/users/me'

    def __init__(self, token: str) -> None:
        self.headers = {'Authorization': 'Bearer ' + token}
        self.address: str | None = mailapi.request(self.host, self.base + '/profile', self.headers).get('emailAddress')
        self.labels: dict[str, str] | None = None
        self.listed_under: dict[str, set[str]] = {}  # status labels each message was listed under, by its id
        self.moved_to = ''  # the id the last message filed has now, which Gmail keeps

    def send(self, message: EmailMessage) -> None:
        raw = encoded(message.as_bytes(policy=email.policy.SMTP))
        result = mailapi.request(self.host, self.base + '/messages/send', {**self.headers, 'Content-Type': 'application/json'},
                                 json.dumps({'raw': raw}).encode())
        if not result.get('id'):
            raise errors.Oops('Gmail did not confirm acceptance. Check Sent before trying again.')

    def download(self, path: str) -> bytes:
        result = mailapi.request(self.host, path + '?format=raw', self.headers, limit=24 * 1024 * 1024)
        raw = result.get('raw')
        if not isinstance(raw, str) or not raw:
            raise mailapi.Unreadable(self.host, 'Gmail did not return the requested message.')
        try:
            return base64.b64decode(raw + '=' * (-len(raw) % 4), altchars=b'-_', validate=True)
        except ValueError:
            raise mailapi.Unreadable(self.host, 'Gmail returned unreadable mail.') from None

    @mailapi.message_list
    def messages(self, since: float) -> Iterator[MailItem]:
        metadata = urlencode({'format': 'metadata', 'metadataHeaders': ['From', 'Subject', 'Message-ID', 'In-Reply-To', 'References']}, doseq=True)
        # Brokers' replies land in spam too, as the IMAP reader already allows for with the junk folder.
        for label in ('INBOX', 'SPAM'):
            query = {'labelIds': label, 'q': 'after:' + str(max(0, int(since))), 'maxResults': 100}
            if label == 'SPAM':
                query['includeSpamTrash'] = 'true'  # the API leaves spam out of results without it
            visited = set()
            while True:
                page = mailapi.request(self.host, self.base + '/messages?' + urlencode(query), self.headers)
                for item in page.get('messages', []):
                    path = self.base + '/messages/' + mailapi.message_id(item['id'])
                    head = mailapi.request(self.host, path + '?' + metadata, self.headers)
                    fields = {entry['name'].lower(): entry['value'] for entry in head['payload']['headers']}
                    thread = ' '.join(entry['value'] for entry in head['payload']['headers'] if entry['name'].lower() in ('in-reply-to', 'references'))
                    yield (fields.get('from'), fields.get('subject'), fields.get('message-id'), int(head['internalDate']) / 1000, thread,
                           lambda path=path: self.download(path), item['id'])
                token = page.get('nextPageToken')
                if not token:
                    break
                if token in visited:
                    raise errors.Oops('Gmail repeated a page of mail.')
                visited.add(token)
                query['pageToken'] = token

    @mailapi.message_list
    def filed_messages(self, since: float) -> Iterator[MailItem]:
        """Mail under the status labels, listed apart so that a fault here costs none of the replies read from the inbox."""
        metadata = urlencode({'format': 'metadata', 'metadataHeaders': ['From', 'Subject', 'Message-ID', 'In-Reply-To', 'References']}, doseq=True)
        self.listed_under = {}
        for label in self.sort_labels():
            query = {'labelIds': label, 'q': 'after:' + str(max(0, int(since))), 'maxResults': 100}
            visited = set()
            while True:
                page = mailapi.request(self.host, self.base + '/messages?' + urlencode(query), self.headers)
                for item in page.get('messages', []):
                    path = self.base + MESSAGES + mailapi.message_id(item['id'])
                    head = mailapi.request(self.host, path + '?' + metadata, self.headers)
                    fields = {entry['name'].lower(): entry['value'] for entry in head['payload']['headers']}
                    thread = ' '.join(entry['value'] for entry in head['payload']['headers'] if entry['name'].lower() in ('in-reply-to', 'references'))
                    self.listed_under.setdefault(item['id'], set()).add(label)
                    yield (fields.get('from'), fields.get('subject'), fields.get('message-id'), int(head['internalDate']) / 1000, thread,
                           lambda path=path: self.download(path), item['id'])
                token = page.get('nextPageToken')
                if not token:
                    break
                if token in visited:
                    raise errors.Oops('Gmail repeated a page of mail.')
                visited.add(token)
                query['pageToken'] = token

    def in_place(self, message_id: str, _parent: str, leaf: str) -> bool:
        """Whether the message already carries this status label and no other, as its own listing showed."""
        known = {ident: name for name, ident in (self.labels or {}).items()}
        leaves = {known.get(ident, '').rsplit('/', 1)[-1].casefold() for ident in self.listed_under.get(message_id, ())}
        return leaves == {leaf}

    def listed_labels(self) -> dict[str, str]:
        if self.labels is not None:
            return self.labels
        page = mailapi.request(self.host, self.base + '/labels', self.headers)
        found: dict[str, str] = {}
        for item in page.get('labels', []) if isinstance(page.get('labels'), list) else ():
            if isinstance(item, dict) and isinstance(item.get('id'), str) and isinstance(item.get('name'), str):
                found[item['name']] = item['id']
        self.labels = found
        return found

    def sort_labels(self, parent: str = '') -> list[str]:
        parent = parent or mailsort.config()['parent']
        wanted = {(parent + '/' + key).casefold() for key in mailsort.status_keys()}
        return [ident for name, ident in self.listed_labels().items() if name.casefold() in wanted]

    def ensure_label(self, name: str) -> str:
        # Gmail holds "Done" and "done" for one label and refuses to make the second.
        known = next((ident for shown, ident in self.listed_labels().items() if shown.casefold() == name.casefold()), '')
        if known:
            return known
        created = mailapi.request(self.host, self.base + '/labels', {**self.headers, 'Content-Type': JSON},
                                  json.dumps({'name': name, 'labelListVisibility': 'labelShow', 'messageListVisibility': 'show'}).encode())
        ident = created.get('id')
        if not isinstance(ident, str) or not ident:
            raise errors.Oops('Gmail did not create the folder for filing mail.')
        self.listed_labels()[name] = ident
        return ident

    def file(self, message_id: str, parent: str, leaf: str) -> bool:
        """Put one message under the parent label and take it out of the inbox, spam, and any earlier status label.
        Returns whether the message moved."""
        self.moved_to = message_id
        self.ensure_label(parent)
        label = self.ensure_label(parent + '/' + leaf)
        path = self.base + MESSAGES + mailapi.message_id(message_id)
        current = mailapi.request(self.host, path + '?format=minimal', self.headers).get('labelIds') or []
        if not isinstance(current, list):
            current = []
        stale = [ident for ident in self.sort_labels(parent) if ident != label]
        add = [] if label in current else [label]
        remove = [ident for ident in ['INBOX', 'SPAM', *stale] if ident in current]
        if not add and not remove:
            return False
        mailapi.request(self.host, path + '/modify',
                        {**self.headers, 'Content-Type': JSON},
                        json.dumps({'addLabelIds': add, 'removeLabelIds': remove}).encode())
        return True
