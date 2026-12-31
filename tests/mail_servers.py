"""Mail servers that misbehave the way real ones do, for the sorting tests.

The IMAP server speaks over a socket, so the real ``imaplib`` client in ``inbound`` drives it: a refusal is a ``NO``/``BAD``
tagged response (``imaplib`` raises on ``BAD``), and a dropped connection is a closed socket (``imaplib`` raises ``abort``).
The earlier hand-written stand-in returned tuples where ``imaplib`` raises and never failed on close, so whole classes of
bug were invisible to it. The Gmail and Graph fakes keep their own mail and labels/folders, so a second run sees the result
of the first, and either can refuse a call.
"""

from __future__ import annotations

import base64
import hashlib
import imaplib
import json
import re
import socket
import threading
from urllib.parse import parse_qs, unquote, urlsplit

from fuck_data_brokers import clock, mailapi


# ---------------------------------------------------------------------------
# A real IMAP server over a socket
# ---------------------------------------------------------------------------

DROP = 'DROP'  # close the socket: imaplib raises IMAP4.abort
NO = 'NO'      # a tagged NO: imaplib returns it (login/select/create) or passes it on
BAD = 'BAD'    # a tagged BAD: imaplib raises IMAP4.error


class Message:
    __slots__ = ('uid', 'raw', 'flags')

    def __init__(self, uid: int, raw: bytes, flags=()):
        self.uid = uid
        self.raw = raw
        self.flags = set(flags)


class ImapServer:
    """A minimal IMAP4 server for exactly the commands ``inbound`` sends, with fault injection per command."""

    def __init__(self, folders, delimiter='/', validity=1, capabilities=('IMAP4REV1', 'MOVE', 'UIDPLUS'),
                 junk=('Junk',), readonly_boxes=(), before_login=('IMAP4REV1',), uid_last=False, no_uid=False, copyuid=True, under='', literal_names=False):
        self.delimiter = delimiter
        self.validity = validity
        self.capabilities = tuple(capabilities)
        self.before_login = tuple(before_login)  # many servers name MOVE only once you are signed in
        self.uid_last = uid_last  # UID and INTERNALDATE after the literal, as RFC 3501 allows
        self.no_uid = no_uid
        self.copyuid = copyuid
        self.under = under  # where personal folders must live, such as "INBOX."
        self.literal_names = literal_names
        self.subscribed = set()
        self.junk = set(junk)
        self.readonly_boxes = set(readonly_boxes)
        self.boxes: dict[str, list[Message]] = {}
        self._next_uid: dict[str, int] = {}  # each folder counts its own UIDs, so two folders share numbers
        for name, messages in folders.items():
            self.boxes[name] = []
            for raw in (messages.values() if isinstance(messages, dict) else messages):
                self._add(name, raw)
        self.faults: dict[str, object] = {}  # token -> action, or (action, nth-occurrence)
        self.fault_at = None  # (index in the log, action)
        self.fault_on = None  # function of the log entry -> action or None
        self.hooks: dict[str, object] = {}  # token -> something another mail app does just before that command
        self._counts: dict[str, int] = {}
        self.log: list[tuple[str, ...]] = []  # every client command, verb first
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(('127.0.0.1', 0))
        self._sock.listen(1)
        self.port = self._sock.getsockname()[1]
        self._thread = None
        self._stop = False

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self):
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *problem):
        self._stop = True
        try:  # closing the socket alone does not wake a waiting accept everywhere
            socket.create_connection(('127.0.0.1', self.port), timeout=1).close()
        except OSError:
            pass
        self._sock.close()
        if self._thread:
            self._thread.join(timeout=5)
        return False

    def connect(self, host, ssl_context=None, port=None):
        """A drop-in for inbound's ``connect`` param: a real imaplib client aimed at this server."""
        return imaplib.IMAP4('127.0.0.1', self.port)

    # -- store -------------------------------------------------------------
    def _add(self, name: str, raw: bytes, uid: int | None = None) -> int:
        if uid is None:
            uid = self._next_uid[name] = self._next_uid.get(name, 100) + 1
        self.boxes.setdefault(name, []).append(Message(uid, raw))
        return uid

    def _find(self, uid: int):
        """A UID names a message in the open folder only."""
        for index, message in enumerate(self.boxes.get(self.selected, [])):
            if message.uid == uid:
                return index + 1, message
        return 0, None

    def by_hand(self, source, dest, raw):
        """The person drags a message to another folder in their mail app."""
        self.boxes[source].remove(next(m for m in self.boxes[source] if m.raw == raw))
        self._add(dest, raw)

    def contents(self, name):
        return [message.raw for message in self.boxes.get(name, [])]

    # -- faults ------------------------------------------------------------
    def _action(self, token: str):
        rule = self.faults.get(token)
        if rule is None:
            return None
        self._counts[token] = self._counts.get(token, 0) + 1
        if isinstance(rule, tuple):
            action, nth = rule
            return action if self._counts[token] == nth else None
        return rule

    # -- serving -----------------------------------------------------------
    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            if self._stop:
                conn.close()
                return
            try:
                self._session(conn)
            except (OSError, BrokenConnection):
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _session(self, conn):
        conn.sendall(b'* OK mail-servers test IMAP ready\r\n')
        self.selected = None
        self.readonly = False
        self.signed_in = False
        buf = b''
        while not self._stop:
            while b'\r\n' not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
            line, buf = buf.split(b'\r\n', 1)
            self._out = b''  # one write per answer, or TCP holds the later pieces back
            self._handle(conn, line.decode('utf-8', 'replace'))
            conn.sendall(self._out)

    def _send(self, conn, text: str):
        self._out += text.encode('utf-8')

    def _handle(self, conn, line: str):
        tag, _, rest = line.partition(' ')
        verb, _, args_text = rest.partition(' ')
        verb = verb.upper()
        args = _tokenize(args_text)
        token = verb
        if verb == 'UID' and args:
            token = args[0].upper()
            self.log.append(('UID', token, *args[1:]))
        else:
            self.log.append((verb, *args))

        hook = self.hooks.pop(token, None)
        if hook:
            hook(self)
        if token in ('SELECT', 'EXAMINE', 'CREATE', 'SUBSCRIBE', 'MOVE') and args and not args[-1].startswith('"') and re.search(r'[(){%*\\"]', args[-1]):
            self._send(conn, '%s BAD a name like this must be quoted\r\n' % tag)
            return
        action = self._action(token)
        if self.fault_at and self.fault_at[0] == len(self.log) - 1:
            action = self.fault_at[1]
        if self.fault_on:
            action = self.fault_on(self.log[-1]) or action
        if action == DROP:
            raise BrokenConnection()
        if action in (NO, BAD):
            self._send(conn, '%s %s %s refused by test\r\n' % (tag, action, verb))
            return

        handler = getattr(self, '_do_' + verb.lower(), None)
        if verb == 'UID':
            self._do_uid(conn, tag, args)
        elif handler:
            handler(conn, tag, args)
        else:
            self._send(conn, '%s BAD unknown command %s\r\n' % (tag, verb))

    # -- commands ----------------------------------------------------------
    def _do_capability(self, conn, tag, args):
        self._send(conn, '* CAPABILITY ' + ' '.join(self.capabilities if self.signed_in else self.before_login) + '\r\n')
        self._send(conn, '%s OK CAPABILITY done\r\n' % tag)

    def _do_login(self, conn, tag, args):
        self.signed_in = True
        self._send(conn, '%s OK LOGIN done\r\n' % tag)

    def _do_logout(self, conn, tag, args):
        self._send(conn, '* BYE logging out\r\n')
        self._send(conn, '%s OK LOGOUT done\r\n' % tag)

    def _do_list(self, conn, tag, args):
        for name in list(self.boxes):
            flags = r'\HasNoChildren'
            if name in self.junk:
                flags += r' \Junk'
            delim = '"' + self.delimiter.replace('\\', '\\\\') + '"' if self.delimiter else 'NIL'
            shown = '{%d}\r\n%s' % (len(name), name) if self.literal_names else _quote(name)
            self._send(conn, '* LIST (%s) %s %s\r\n' % (flags, delim, shown))
        self._send(conn, '%s OK LIST done\r\n' % tag)

    def _select(self, conn, tag, args, readonly):
        name = _unquote(args[0]) if args else 'INBOX'
        if name not in self.boxes:
            self.selected = None
            self._send(conn, '%s NO [NONEXISTENT] no such mailbox\r\n' % tag)
            return
        self.selected = name
        self.readonly = readonly or name in self.readonly_boxes
        self._send(conn, '* %d EXISTS\r\n' % len(self.boxes[name]))
        self._send(conn, '* 0 RECENT\r\n')
        if self.validity:
            self._send(conn, '* OK [UIDVALIDITY %d] validity\r\n' % self.validity)
        if readonly or name in self.readonly_boxes:
            self._send(conn, '* OK [READ-ONLY] opened read-only\r\n')
            self._send(conn, '%s OK [READ-ONLY] EXAMINE done\r\n' % tag)
        else:
            self._send(conn, '%s OK [READ-WRITE] SELECT done\r\n' % tag)

    def _do_select(self, conn, tag, args):
        self._select(conn, tag, args, readonly=False)

    def _do_examine(self, conn, tag, args):
        self._select(conn, tag, args, readonly=True)

    def _do_namespace(self, conn, tag, args):
        self._send(conn, '* NAMESPACE (("%s" "%s")) NIL NIL\r\n' % (self.under, self.delimiter))
        self._send(conn, '%s OK NAMESPACE done\r\n' % tag)

    def _do_create(self, conn, tag, args):
        name = _unquote(args[0]) if args else ''
        if not name.startswith(self.under):
            self._send(conn, '%s NO Client tried to access nonexistent namespace\r\n' % tag)
            return
        if name in self.boxes:
            self._send(conn, '%s NO [ALREADYEXISTS] exists\r\n' % tag)
            return
        self.boxes[name] = []
        self._send(conn, '%s OK CREATE done\r\n' % tag)

    def _do_subscribe(self, conn, tag, args):
        self.subscribed.add(_unquote(args[0]))
        self._send(conn, '%s OK SUBSCRIBE done\r\n' % tag)

    def _do_search(self, conn, tag, args):
        messages = self.boxes.get(self.selected, [])
        self._send(conn, '* SEARCH ' + ' '.join(str(i + 1) for i in range(len(messages))) + '\r\n')
        self._send(conn, '%s OK SEARCH done\r\n' % tag)

    def _fetch(self, conn, messages, att: str, by_uid: bool):
        want_uid = (by_uid or 'UID' in att.upper()) and not self.no_uid
        header_only = 'HEADER' in att.upper()
        for seq, message in messages:
            extra = ['UID %d' % message.uid] if want_uid else []
            if header_only:
                data = re.split(b'\r?\n\r?\n', message.raw, maxsplit=1)[0] + b'\r\n\r\n'
                extra.append('INTERNALDATE ' + imaplib.Time2Internaldate(clock.now()))
                part = 'BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES)]'
            else:
                data, part = message.raw, 'BODY[]'
            lead = '' if self.uid_last else ''.join(item + ' ' for item in extra)
            tail = ''.join(' ' + item for item in extra) if self.uid_last else ''
            self._out += (('* %d FETCH (%s%s {%d}' % (seq, lead, part, len(data))).encode() + b'\r\n' + data + (tail + ')\r\n').encode())

    def _selected_set(self, spec: str):
        messages = self.boxes.get(self.selected, [])
        chosen = []
        for part in spec.replace(' ', ',').split(','):
            if part.isdigit():
                index = int(part) - 1
                if 0 <= index < len(messages):
                    chosen.append((int(part), messages[index]))
        return chosen

    def _do_fetch(self, conn, tag, args):
        spec = args[0] if args else ''
        att = ' '.join(args[1:])
        self._fetch(conn, self._selected_set(spec), att, by_uid=False)
        self._send(conn, '%s OK FETCH done\r\n' % tag)

    def _do_uid(self, conn, tag, args):
        sub = args[0].upper()
        rest = args[1:]
        messages = self.boxes.get(self.selected, [])
        if sub == 'SEARCH':
            uids = [str(m.uid) for m in messages]
            if rest and rest[0].upper() == 'UID':
                uids = [uid for uid in uids if uid in rest[1].split(',')]
            self._send(conn, '* SEARCH ' + ' '.join(uids) + '\r\n')
            self._send(conn, '%s OK UID SEARCH done\r\n' % tag)
            return
        if sub == 'FETCH':
            wanted = rest[0].split(',')
            self._fetch(conn, [(i + 1, m) for i, m in enumerate(messages) if str(m.uid) in wanted], ' '.join(rest[1:]), by_uid=True)
            self._send(conn, '%s OK UID FETCH done\r\n' % tag)
            return
        if sub == 'MOVE' and not {'MOVE', 'IMAP4REV2'} & {c.upper() for c in self.capabilities}:
            self._send(conn, '%s BAD unknown UID command\r\n' % tag)
            return
        if self.readonly:
            self._send(conn, '%s NO [READ-ONLY] mailbox is read-only\r\n' % tag)
            return
        seq, message = self._find(int(rest[0]))
        if sub in ('MOVE', 'COPY'):
            dest = _unquote(rest[1])
            if dest not in self.boxes:
                self._send(conn, '%s NO [TRYCREATE] no such mailbox\r\n' % tag)
                return
            if message is None:  # a UID that is gone is passed over without an error (RFC 3501, 6.4.8)
                self._send(conn, '%s OK nothing to do\r\n' % tag)
                return
            new = self._add(dest, message.raw)
            if sub == 'MOVE':
                if self.copyuid:
                    self._send(conn, '* OK [COPYUID %d %d %d] moved\r\n' % (self.validity, message.uid, new))
                self._send(conn, '* %d EXPUNGE\r\n' % seq)
                messages.remove(message)
            self._send(conn, '%s OK %s done\r\n' % (tag, sub))
            return
        if sub == 'STORE':
            if message is not None and 'DELETED' in ' '.join(rest).upper():
                message.flags.add('\\Deleted')
            self._send(conn, '%s OK STORE done\r\n' % tag)
            return
        if sub == 'EXPUNGE':
            if message is not None and '\\Deleted' in message.flags:
                messages.remove(message)
            self._send(conn, '%s OK EXPUNGE done\r\n' % tag)
            return
        self._send(conn, '%s BAD unknown UID command\r\n' % tag)

    # -- inspection --------------------------------------------------------
    def fingerprints(self) -> dict[str, list[str]]:
        """Each message's body digest to the folders it is in, so a test can assert it exists once and unchanged."""
        where: dict[str, list[str]] = {}
        for name, messages in self.boxes.items():
            for message in messages:
                where.setdefault(hashlib.sha256(message.raw).hexdigest(), []).append(name)
        return where

    def never_destructive(self) -> bool:
        """Sorting must file with MOVE only: it must never copy, flag deleted or expunge."""
        # CLOSE expunges too, and a FETCH without PEEK marks mail as read.
        return not any(verb in ('COPY', 'STORE', 'EXPUNGE', 'CLOSE', 'APPEND', 'DELETE', 'RENAME') for verb in self.verbs()) and not any(
            re.search(r'BODY\[|RFC822(?!\.)', ' '.join(entry)) for entry in self.log)

    def writes(self) -> list[tuple[str, ...]]:
        """The commands that change the mailbox, so a sort-off run can be shown to send none."""
        change = {'CREATE', 'SUBSCRIBE', 'DELETE', 'RENAME', 'APPEND', 'STORE', 'EXPUNGE', 'SELECT', 'COPY', 'MOVE', 'CLOSE'}
        out = []
        for entry in self.log:
            if entry[0] == 'UID' and entry[1] in change:
                out.append(entry[:2])
            elif entry[0] in change:
                out.append(entry[:1])
        return out

    def verbs(self) -> list[str]:
        return [entry[1] if entry[0] == 'UID' else entry[0] for entry in self.log]

    def body_fetches(self) -> int:
        """Full-message downloads (``BODY[]``), as opposed to the header-only fetch the matching uses."""
        return sum(1 for verb, entry in zip(self.verbs(), self.log) if verb == 'FETCH' and '[]' in ' '.join(entry))


class BrokenConnection(Exception):
    """Raised inside the server thread to drop the socket."""


def _tokenize(text: str) -> list[str]:
    """Split a command's arguments, keeping quoted strings and parenthesised groups whole."""
    out, depth, current, in_quote = [], 0, [], False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_quote:
            current.append(ch)
            if ch == '\\' and i + 1 < len(text):
                current.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_quote = False
            i += 1
            continue
        if ch == '"':
            in_quote = True
            current.append(ch)
        elif ch == '(':
            depth += 1
            current.append(ch)
        elif ch == ')':
            depth -= 1
            current.append(ch)
        elif ch == ' ' and depth == 0:
            if current:
                out.append(''.join(current))
                current = []
        else:
            current.append(ch)
        i += 1
    if current:
        out.append(''.join(current))
    return out


def _quote(name: str) -> str:
    if re.search(r'[ "\\(){%*]', name):
        return '"' + name.replace('\\', '\\\\').replace('"', '\\"') + '"'
    return name


def _unquote(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].replace('\\"', '"').replace('\\\\', '\\')
    return token


# ---------------------------------------------------------------------------
# Gmail and Graph fakes that remember their mail
# ---------------------------------------------------------------------------

class GmailFake:
    """A stateful Gmail API: messages keep their labels between runs, and any call can be made to fail."""

    host = 'gmail.googleapis.com'

    def __init__(self, address='avery@example.com'):
        self.address = address
        self.messages: dict[str, dict] = {}
        self.labels: dict[str, str] = {'INBOX': 'INBOX', 'SPAM': 'SPAM'}
        self._label_seq = 0
        self.faults: dict[str, object] = {}  # path-substring -> Exception or (Exception, nth)
        self._counts: dict[str, int] = {}
        self.calls: list[str] = []

    def add(self, ident, sender, subject, body, message_id, labels=('INBOX',), when=1780000000):
        raw = ('From: %s\r\nSubject: %s\r\nMessage-ID: %s\r\n\r\n%s' % (sender, subject, message_id, body)).encode()
        self.messages[ident] = {'id': ident, 'from': sender, 'subject': subject, 'message_id': message_id,
                                'raw': raw, 'labelIds': set(labels), 'internalDate': str(when * 1000)}
        return ident

    def label_id(self, name):
        if name not in self.labels:
            self._label_seq += 1
            self.labels[name] = 'Label_%d' % self._label_seq
        return self.labels[name]

    def _maybe_fail(self, path):
        for needle, rule in self.faults.items():
            if needle in path:
                self._counts[needle] = self._counts.get(needle, 0) + 1
                nth = None
                exc = rule
                if isinstance(rule, tuple):
                    exc, nth = rule
                if nth is None or self._counts[needle] == nth:
                    raise exc

    def request(self, host, path, headers, body=None, expect=(200,), raw=False, limit=0):
        self.calls.append(path)
        self._maybe_fail(path)
        split = urlsplit(path)
        query = parse_qs(split.query)
        if split.path.endswith('/profile'):
            return {'emailAddress': self.address}
        if split.path.endswith('/messages') and body is None:
            label = query.get('labelIds', [''])[0]
            ids = [{'id': ident} for ident, m in self.messages.items() if label in m['labelIds']]
            return {'messages': ids}
        if split.path.endswith('/labels') and body is None:
            return {'labels': [{'id': ident, 'name': name} for name, ident in self.labels.items()]}
        if split.path.endswith('/labels') and body is not None:
            name = json.loads(body)['name']
            if name.lower() in {known.lower() for known in self.labels}:
                raise mailapi.Rejected(self.host, 409, b'')  # Gmail tells labels apart without regard to case
            return {'id': self.label_id(name), 'name': name}
        if split.path.endswith('/modify') and body is not None:
            ident = split.path.split('/messages/')[1].split('/')[0]
            change = json.loads(body)
            labels = self.messages[ident]['labelIds']
            labels.difference_update(change.get('removeLabelIds', []))
            labels.update(change.get('addLabelIds', []))
            return {'id': ident}
        if '/messages/' in split.path:
            ident = split.path.split('/messages/')[1].split('/')[0].split('?')[0]
            message = self.messages[ident]
            fmt = query.get('format', [''])[0]
            if fmt == 'raw':
                return {'raw': base64.urlsafe_b64encode(message['raw']).decode().rstrip('=')}
            if fmt == 'minimal':
                return {'labelIds': sorted(message['labelIds'])}
            headers_out = [{'name': 'From', 'value': message['from']}, {'name': 'Subject', 'value': message['subject']},
                           {'name': 'Message-ID', 'value': message['message_id']}]
            return {'payload': {'headers': headers_out}, 'internalDate': message['internalDate']}
        raise AssertionError('unexpected Gmail path ' + path)

    def fingerprints(self) -> dict[str, set[str]]:
        where: dict[str, set[str]] = {}
        names = {ident: name for name, ident in self.labels.items()}
        for message in self.messages.values():
            where[message['message_id']] = {names.get(label, label) for label in message['labelIds']}
        return where


class GraphFake:
    """A stateful Microsoft Graph: messages keep their folder between runs, ids change on move, and calls can fail."""

    host = 'graph.microsoft.com'

    def __init__(self, address='avery@example.com'):
        self.address = address
        self.messages: dict[str, dict] = {}
        self.folders: dict[str, dict] = {'inbox': {'id': 'inbox', 'name': 'Inbox', 'parent': None},
                                         'junkemail': {'id': 'junkemail', 'name': 'Junk Email', 'parent': None}}
        self._seq = 0
        self.page_size = 0
        self.link_form = 'plain'
        self.id_end = ''
        self.faults: dict[str, object] = {}
        self._counts: dict[str, int] = {}
        self.calls: list[str] = []

    def add(self, ident, sender, subject, body, message_id, folder='inbox', when='2099-01-01T00:00:00Z'):
        raw = ('From: %s\r\nMessage-ID: %s\r\nSubject: %s\r\n\r\n%s' % (sender, message_id, subject, body)).encode()
        self.messages[ident] = {'id': ident, 'from': sender, 'subject': subject, 'message_id': message_id,
                                'raw': raw, 'folder': folder, 'received': when}
        return ident

    def _maybe_fail(self, path):
        for needle, rule in self.faults.items():
            if needle in path:
                self._counts[needle] = self._counts.get(needle, 0) + 1
                nth, exc = None, rule
                if isinstance(rule, tuple):
                    exc, nth = rule
                if nth is None or self._counts[needle] == nth:
                    raise exc

    def _meta(self, message):
        return {'from': {'emailAddress': {'address': message['from']}}, 'subject': message['subject'],
                'id': message['id'], 'internetMessageId': message['message_id'], 'receivedDateTime': message['received']}

    def _page(self, path, value):
        """One page of a list, linked to the next the way Microsoft writes such links."""
        if not self.page_size:
            return {'value': value}
        split = urlsplit(path)
        start = int(parse_qs(split.query).get('$skip', ['0'])[0])
        page = {'value': value[start:start + self.page_size]}
        if start + self.page_size < len(value):
            plain = unquote(split.path)
            if self.link_form == 'key':
                plain = re.sub(r"/mailFolders/([^/]+)", r"/mailfolders('\1')", plain)
            query = '&'.join(part for part in split.query.split('&') if part and not part.startswith('$skip='))
            page['@odata.nextLink'] = 'https://' + self.host + plain + '?' + (query + '&' if query else '') + '$skip=' + str(start + self.page_size)
        return page

    def _folders(self, path, parent, query):
        value = [{'id': f['id'], 'displayName': f['name']} for f in self.folders.values() if f['parent'] == parent]
        wanted = re.fullmatch(r"displayName eq '(.*)'", query.get('$filter', [''])[0])
        if wanted:
            name = wanted.group(1).replace("''", "'").lower()
            value = [f for f in value if f['displayName'].lower() == name]
        return self._page(path, value)

    def request(self, host, path, headers, body=None, expect=(200,), raw=False, limit=0):
        self.calls.append(path)
        self._maybe_fail(path)
        split = urlsplit(path)
        p, query = unquote(split.path), parse_qs(split.query)
        p = re.sub(r"/mailfolders\('([^']*)'\)", r'/mailFolders/\1', p, flags=re.I)
        if p.startswith('/v1.0/me') and p.count('/') == 2:
            return {'mail': self.address}
        if '/mailFolders/' in p and p.endswith('/messages'):
            folder = p.split('/mailFolders/')[1].split('/messages')[0]
            return self._page(path, [self._meta(m) for m in self.messages.values() if m['folder'] == folder])
        if p.endswith('/$value'):
            ident = p.split('/messages/')[1].split('/$value')[0]
            return self.messages[ident]['raw']
        if p.endswith('/childFolders') and body is None:
            return self._folders(path, p.split('/mailFolders/')[1].split('/childFolders')[0], query)
        if p.endswith('/childFolders') and body is not None:
            parent = p.split('/mailFolders/')[1].split('/childFolders')[0]
            return self._make_folder(json.loads(body)['displayName'], parent)
        if p == '/v1.0/me/mailFolders' and body is None:
            return self._folders(path, None, query)
        if p == '/v1.0/me/mailFolders' and body is not None:
            return self._make_folder(json.loads(body)['displayName'], None)
        if '/messages/' in p and p.endswith('/move') and body is not None:
            ident = p.split('/messages/')[1].split('/move')[0]
            dest = json.loads(body)['destinationId']
            message = self.messages.pop(ident)
            self._seq += 1
            message['id'] = 'moved_%d' % self._seq
            message['folder'] = dest
            self.messages[message['id']] = message
            return {'id': message['id']}
        if '/messages/' in p and '$select=parentFolderId' in split.query:
            ident = p.split('/messages/')[1]
            return {'parentFolderId': self.messages[ident]['folder']}
        raise AssertionError('unexpected Graph path ' + path)

    def _make_folder(self, name, parent):
        if any(f['parent'] == parent and f['name'].lower() == name.lower() for f in self.folders.values()):
            raise mailapi.Rejected(self.host, 409, b'')
        self._seq += 1
        ident = 'folder_%d%s' % (self._seq, self.id_end)
        self.folders[ident] = {'id': ident, 'name': name, 'parent': parent}
        return {'id': ident, 'displayName': name}

    def fingerprints(self) -> dict[str, str]:
        names = {ident: f['name'] for ident, f in self.folders.items()}
        return {m['message_id']: names.get(m['folder'], m['folder']) for m in self.messages.values()}
