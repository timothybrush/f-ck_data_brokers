"""Delegated mail APIs for a person's own mailbox, using their own app registration."""

from __future__ import annotations

import base64
import datetime
import email.policy
import json
import os
import re
import time
from urllib.parse import quote, unquote, urlencode, urlsplit
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from . import errors, gmail, mailapi, mailsettings, mailsort, prompts, vault
from .shapes import MailItem, MailSettings, Profile


if TYPE_CHECKING:
    from email.message import EmailMessage


def form(host: str, path: str, fields: dict[str, str]) -> dict[str, Any]:
    return mailapi.request(host, path, {'Content-Type': 'application/x-www-form-urlencoded'}, urlencode(fields).encode())


def microsoft(settings: MailSettings, refresh: str | None = None) -> dict[str, Any]:
    tenant = settings['tenant']
    if not re.fullmatch('[a-zA-Z0-9-]+(?:[.][a-zA-Z0-9-]+)*', tenant):
        raise errors.Oops('Enter a Microsoft tenant ID or domain.')
    host, path = 'login.microsoftonline.com', '/' + tenant + '/oauth2/v2.0/'
    fields = {'client_id': settings['client_id']}
    if refresh:
        return form(host, path + 'token', dict(fields, grant_type='refresh_token', refresh_token=refresh))
    scope = 'User.Read Mail.Send ' + ('Mail.ReadWrite' if mailsort.write_needed() else 'Mail.Read') + (' offline_access' if settings.get('remember') else '')
    grant = form(host, path + 'devicecode', dict(fields, scope=scope))
    try:
        code, device = grant['user_code'], grant['device_code']
        if not re.fullmatch(r'[A-Za-z0-9-]{4,24}', code) or not device:
            raise ValueError()
        delay = max(1, int(grant.get('interval', 5)))
        end = time.monotonic() + min(int(grant['expires_in']), 900)
    except (KeyError, ValueError, TypeError):
        raise errors.Oops('Microsoft did not return a usable sign-in code.') from None
    print('Open https://microsoft.com/devicelogin and enter ' + code + ' for this request. Keep the code private.')
    fields.update(grant_type='urn:ietf:params:oauth:grant-type:device_code', device_code=device)
    while time.monotonic() + delay < end:
        time.sleep(delay)
        try:
            return form(host, path + 'token', fields)
        except mailapi.Rejected as problem:
            if problem.code == 'slow_down':
                delay += 5
            elif problem.code != 'authorization_pending':
                raise errors.Oops('Microsoft sign-in stopped. Check the app permissions and try again.') from None
    raise errors.Oops('The Microsoft sign-in code expired. Try again.')


GRAPH_HOST = 'graph.microsoft.com'
GRAPH_MESSAGE = '/v1.0/me/messages/'
# One folder's list, in either way Microsoft writes it: /mailFolders/ID/messages or /mailfolders('ID')/messages.
GRAPH_LIST = re.compile(r"/v1\.0/me/mailfolders(?:/([^/]+)|\((?:'|%27)([^/()]+?)(?:'|%27)\))/(messages|childfolders)", re.I)


def graph_place(path: str) -> tuple[str, str] | None:
    """The folder and the list a Graph path names, however it is spelled."""
    if path.lower() == '/v1.0/me/mailfolders':
        return '', 'mailfolders'
    found = GRAPH_LIST.fullmatch(path)
    if not found:
        return None
    folder = unquote(found.group(1) or found.group(2))
    return (folder.lower() if folder.lower() in ('inbox', 'junkemail') else folder), found.group(3).lower()


def next_page(link: object, base: str) -> str:
    """The path of the next page of the list at `base`. The sign-in goes along, so only to Microsoft over https, and
    only within the same folder."""
    try:
        page = urlsplit(link) if isinstance(link, str) else None
    except ValueError:
        page = None
    place = graph_place(page.path) if page else None
    if page is None or page.scheme != 'https' or page.netloc != GRAPH_HOST or place is None or place != graph_place(base):
        raise errors.Oops('Unexpected Microsoft Graph page link. Stopped reading mail.')
    return page.path + '?' + page.query


def graph_arrived(item: dict[str, Any]) -> tuple[str, str | None, str | None, float]:
    """Sender, subject, Message-ID and arrival time from one Graph list item."""
    sender = ((item.get('from') or {}).get('emailAddress') or {}).get('address', '')
    stamp = re.sub(r'\.\d+(?=[Z+-])', '', item['receivedDateTime'])
    date = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    if date.tzinfo is None:
        raise ValueError()
    return sender, item.get('subject'), item.get('internetMessageId'), date.timestamp()


def graph_query(since: float) -> str:
    date = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(max(0, since)))
    # The list is asked for the same few fields as before. Every header of a hundred messages a page is a far larger
    # answer, and Microsoft documents asking for them on one message only; a reply found here by its sender or its
    # subject is still checked for the letter's ID once it is downloaded.
    return urlencode({'$select': 'id,subject,from,internetMessageId,receivedDateTime',
                      '$filter': 'receivedDateTime ge ' + date, '$top': 100}, quote_via=quote)


class Graph:
    host = GRAPH_HOST
    inbox = '/v1.0/me/mailFolders/inbox/messages'
    # Brokers' replies land in junk email too, as the IMAP reader already allows for with the junk folder.
    junk = '/v1.0/me/mailFolders/junkemail/messages'
    folders = (inbox, junk)

    def __init__(self, token: str) -> None:
        self.headers = {'Authorization': 'Bearer ' + token}
        me = mailapi.request(self.host, '/v1.0/me?$select=mail,userPrincipalName', self.headers)
        self.address: str | None = me.get('mail') or me.get('userPrincipalName')
        self.folders_by_name: dict[str, str] = {}
        self.moved_to = ''  # the id the last message filed has now: Graph gives a moved message a new one
        self.listed_under: dict[str, set[str]] = {}  # status folders each message was listed in, by its id

    def send(self, message: EmailMessage) -> None:
        data = base64.b64encode(message.as_bytes(policy=email.policy.SMTP))
        mailapi.request(self.host, '/v1.0/me/sendMail', {**self.headers, 'Content-Type': 'text/plain'},
                        data, expect=(202,), raw=True)

    @mailapi.message_list
    def messages(self, since: float) -> Iterator[MailItem]:
        query = graph_query(since)
        for folder in self.folders:
            yield from self.folder_messages(folder, query)

    @mailapi.message_list
    def filed_messages(self, since: float) -> Iterator[MailItem]:
        """Mail in the status folders, listed apart so that a fault here costs none of the replies read from the inbox."""
        query = graph_query(since)
        self.listed_under = {}
        for folder in self.sort_folders():
            for item in self.folder_messages(folder, query):
                self.listed_under.setdefault(item[6], set()).add(folder)
                yield item

    def in_place(self, message_id: str, _parent: str, leaf: str) -> bool:
        """Whether the message already sits in this status folder, as its own listing showed."""
        folders = self.listed_under.get(message_id, set())
        return len(folders) == 1 and next(iter(folders)) in self.sort_paths.get(leaf, ())

    def folder_messages(self, folder: str, query: str) -> Iterator[MailItem]:
        path = folder + '?' + query
        visited = set()
        while path:
            if path in visited:
                raise errors.Oops('Microsoft Graph repeated a page of mail.')
            visited.add(path)
            try:
                page = mailapi.request(self.host, path, self.headers)
            except mailapi.Rejected as problem:
                if folder == self.junk and problem.status == 404:  # a mailbox without one still has its inbox read, as over IMAP
                    break
                raise
            if not isinstance(page.get('value'), list):
                raise errors.Oops('Microsoft Graph returned no message list.')
            for item in page['value']:
                sender, subject, ident, arrived = graph_arrived(item)
                url = GRAPH_MESSAGE + mailapi.message_id(item['id']) + '/$value'
                yield (sender, subject, ident, arrived, '',
                       lambda url=url: mailapi.request(self.host, url, self.headers, raw=True, limit=16 * 1024 * 1024), item['id'])
            link = page.get('@odata.nextLink')
            if not link:
                break
            path = next_page(link, folder)

    def json_headers(self) -> dict[str, str]:
        return {**self.headers, 'Content-Type': 'application/json'}

    def folder_list(self, parent: str | None = None) -> str:
        return '/v1.0/me/mailFolders' + ('/' + mailapi.message_id(parent) + '/childFolders' if parent else '')

    def listed(self, parent: str | None, query: str = '') -> list[tuple[str, str]]:
        """Name and id of each folder at the top or under `parent`, over every page."""
        base = self.folder_list(parent)
        path = base + ('?' + query if query else '')
        found, visited = [], set()
        while path:
            if path in visited:
                raise errors.Oops('Microsoft Graph repeated a page of folders.')
            visited.add(path)
            page = mailapi.request(self.host, path, self.headers)
            if not isinstance(page.get('value'), list):
                raise errors.Oops('Microsoft Graph returned no folder list.')
            found += [(item['displayName'], item['id']) for item in page['value']
                      if isinstance(item, dict) and isinstance(item.get('displayName'), str) and isinstance(item.get('id'), str)]
            link = page.get('@odata.nextLink')
            if not link:
                break
            path = next_page(link, base)
        return found

    def find_folder(self, name: str, parent: str | None = None) -> str:
        key = (parent or '') + '/' + name
        if key not in self.folders_by_name:
            query = urlencode({'$filter': "displayName eq '" + name.replace("'", "''") + "'"}, quote_via=quote)
            # Outlook holds "Done" and "done" for one folder and refuses to make the second.
            self.folders_by_name[key] = next((ident for shown, ident in self.listed(parent, query) if shown.casefold() == name.casefold()), '')
        return self.folders_by_name[key]

    def ensure_folder(self, name: str, parent: str | None = None) -> str:
        found = self.find_folder(name, parent)
        if found:
            return found
        body = json.dumps({'displayName': name}).encode()
        created = mailapi.request(self.host, self.folder_list(parent), self.json_headers(), body, expect=(200, 201))
        ident = created.get('id')
        if not isinstance(ident, str) or not ident:
            raise errors.Oops('Microsoft Graph did not create the folder for filing mail.')
        self.folders_by_name[(parent or '') + '/' + name] = ident
        return ident

    def sort_folders(self) -> list[str]:
        parent = self.find_folder(mailsort.config()['parent'])
        if not parent:
            return []
        wanted, found = set(mailsort.status_keys()), []
        self.sort_paths: dict[str, set[str]] = {}
        for shown, ident in self.listed(parent):
            if shown.casefold() in wanted:
                self.folders_by_name[parent + '/' + shown.casefold()] = ident
                path = '/v1.0/me/mailFolders/' + mailapi.message_id(ident) + '/messages'
                self.sort_paths.setdefault(shown.casefold(), set()).add(path)
                found.append(path)
        return found

    def file(self, message_id: str, parent: str, leaf: str) -> bool:
        """Move one message into the status folder. Returns whether the message moved."""
        root = self.ensure_folder(parent)
        dest = self.ensure_folder(leaf, root)
        current = mailapi.request(self.host, GRAPH_MESSAGE + mailapi.message_id(message_id) + '?$select=parentFolderId', self.headers)
        self.moved_to = message_id
        if current.get('parentFolderId') == dest:
            return False
        moved = mailapi.request(self.host, GRAPH_MESSAGE + mailapi.message_id(message_id) + '/move',
                                self.json_headers(), json.dumps({'destinationId': dest}).encode(), expect=(200, 201))
        now = moved.get('id')
        self.moved_to = now if isinstance(now, str) else ''
        return True


PROVIDERS = {'graph': (microsoft, Graph), 'gmail': (gmail.google, gmail.Gmail)}


def verify_mailbox(actual: object, expected: str) -> None:
    if not isinstance(actual, str) or actual.lower() != expected.lower():
        raise errors.Oops('The signed-in mailbox does not match your first email in setup. Sign in with the correct account.')


def configure(profile: Profile, provider: str, remember: bool) -> None:
    settings = {'transport': provider, 'email': profile['email'], 'client_id': prompts.ask('OAuth application client ID')}
    if not settings['client_id']:
        raise errors.Oops('Enter the client ID from your own app registration.')
    if provider == 'graph':
        settings['tenant'] = prompts.ask('Microsoft tenant ID or domain', 'common')
    refresh = None
    if remember:
        settings['remember'] = True
        _, refresh = sign_in(settings)
        if not refresh:
            raise errors.Oops('No refresh token was issued. Check the app permissions and sign in again.')
    mailsettings.save(settings, refresh)
    print('Saved the mail settings for ' + provider + '. Use setup --mail clear to remove them.')


def sign_in(settings: MailSettings, refresh: str | None = None, access: str | None = None) -> tuple[gmail.Gmail | Graph, str | None]:
    authorize, client = PROVIDERS[settings['transport']]
    tokens = {'access_token': access} if access else authorize(settings, refresh)
    token = tokens.get('access_token')
    if not isinstance(token, str) or not token:
        raise errors.Oops('Sign-in did not provide an access token. Check the app permissions.')
    mailbox = client(token)
    verify_mailbox(mailbox.address, settings['email'])
    renewed = tokens.get('refresh_token')
    if renewed is not None and not isinstance(renewed, str):
        raise errors.Oops('Sign-in returned an invalid refresh token.')
    return mailbox, renewed


def connect(settings: MailSettings, interactive: bool = False) -> gmail.Gmail | Graph:
    key = 'FDB_' + settings['transport'].upper() + '_ACCESS_TOKEN'
    access = os.environ.get(key)
    if access:
        return sign_in(settings, access=access)[0]
    if settings.get('remember'):
        saved = vault.access(settings)
        if not saved:
            raise errors.Oops('No saved sign-in. Run setup --mail again.')
        client, renewed = sign_in(settings, saved)
        if renewed and renewed != saved:
            vault.access(settings, 'save', renewed)
        return client
    if interactive:
        return sign_in(settings)[0]
    raise errors.Oops('For unattended mail, run setup --mail ' + settings['transport'] + ' --remember or set ' + key + '.')
