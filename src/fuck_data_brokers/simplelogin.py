"""SimpleLogin turns a broker contact into a reverse alias at send time only."""

from __future__ import annotations

import json
import os
import re
import secrets
from typing import Any

from . import addresses, errors, mailapi, person, storage, templates
from .shapes import State


def configure(state: State, choice: str) -> None:
    if choice == 'off':
        state.pop('simplelogin', None)
        print('SimpleLogin is off. Future direct mail uses your normal sender.')
        return
    profile = person.need_profile(state)
    if profile.get('alias_domain'):
        raise errors.Oops('Clear the catch-all domain in setup before enabling SimpleLogin.')
    if choice != 'auto' and not re.fullmatch('[1-9][0-9]{0,17}', choice):
        raise errors.Oops('Use setup --simplelogin auto, a numeric alias ID, or off.')
    state['simplelogin'] = {'mailbox': profile['email'], 'choice': choice}
    print('SimpleLogin is on for send and auto --send. Set FDB_SIMPLELOGIN_API_KEY before sending. '
          'SimpleLogin receives the broker address and relays the letter. Manual drafts still go directly to the broker.')
    if not profile.get('reply_only'):
        print('Your first mailbox is listed in the letter for lookup. Mark it reply-only in setup to leave it out.')


def api(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    token = os.environ.get('FDB_SIMPLELOGIN_API_KEY')
    if not token:
        raise errors.Oops('SimpleLogin is on. Set FDB_SIMPLELOGIN_API_KEY before sending. No direct mail was attempted.')
    return mailapi.request('app.simplelogin.io', '/api/' + path, {'Authentication': token, 'Content-Type': 'application/json'},
                           json.dumps(payload).encode() if payload is not None else None, expect=(200, 201))


def plain(value: object) -> str | bool:
    return isinstance(value, str) and bool(value) and addresses.clean_email(value) == value.lower() and addresses.plain_domain(value)


def mailbox_id(mailbox: str) -> tuple[int, bool]:
    """The SimpleLogin mailbox for this address, and whether it is the default.

    A random alias is always assigned to the default mailbox, so a sender
    that is not the default needs a custom alias naming the mailbox instead.
    """
    result = api('v2/mailboxes')  # the first version leaves out the ones still to be verified
    entries = result.get('mailboxes') if isinstance(result, dict) else None
    matches = [entry for entry in entries or [] if isinstance(entry, dict)
               and str(entry.get('email', '')).lower() == mailbox.lower()]
    if len(matches) != 1 or type(matches[0].get('id')) is not int or matches[0]['id'] <= 0:
        raise errors.Oops('Add ' + mailbox + ' as a mailbox in SimpleLogin before sending. '
                         'It is not there, or more than one entry matches it.')
    if matches[0].get('verified') is not True:
        raise errors.Oops('Verify ' + mailbox + ' in SimpleLogin before sending. '
                          'An unverified mailbox cannot own an alias.')
    return matches[0]['id'], bool(matches[0].get('default'))


def custom_alias(number: int) -> dict[str, Any]:
    """A custom alias owned only by the given mailbox, instead of the default.

    The custom endpoint takes mailbox_ids; the random endpoint does not.
    The name is random here too: one made from the broker would be the same
    for everybody who uses this tool, and at your own domain a second try
    after a lost answer would find it taken. Your own domains are listed
    first, and an alias there shows every broker whose it is, so one of
    SimpleLogin's is used where it offers one.
    """
    options = api('v5/alias/options')
    suffixes = [suffix for suffix in (options.get('suffixes') or []) if isinstance(suffix, dict)
                and isinstance(suffix.get('signed_suffix'), str) and suffix['signed_suffix']]
    if not suffixes:
        raise errors.Oops('SimpleLogin did not offer any alias suffix. Check the account can create aliases.')
    suffix = next((suffix for suffix in suffixes if not suffix.get('is_custom')), suffixes[0])
    return api('v3/alias/custom/new', {'alias_prefix': secrets.token_hex(6), 'signed_suffix': suffix['signed_suffix'], 'mailbox_ids': [number]})


def route(state: State, item: dict[str, Any]) -> dict[str, Any]:
    config = state.get('simplelogin')
    if not config:
        return item
    profile = state['profile']
    mailbox = profile['email']
    if mailbox.lower() != config['mailbox'].lower() or profile.get('alias_domain'):
        raise errors.Oops('Your sender changed. Configure SimpleLogin again before sending.')
    request = state['requests'][item['ref']]
    broker = request['broker']
    known = state.get('simplelogin_aliases', {}).get(broker, {}) if config['choice'] == 'auto' else {}
    number = known.get('id') or (int(config['choice']) if config['choice'] != 'auto' else None)
    if number is not None and (type(number) is not int or number <= 0):
        raise errors.Oops('Invalid saved SimpleLogin alias ID.')
    if number is not None:
        alias = api('aliases/' + str(number))
    else:
        # Random aliases always land on the default mailbox. If the sender
        # is not the default, make a custom alias owned only by it instead.
        # Keep this separate from `number`, which tracks the alias ID.
        mailbox_number, is_default = mailbox_id(mailbox)
        alias = api('alias/random/new', {}) if is_default else custom_alias(mailbox_number)
    forward = alias.get('mailboxes') or [alias.get('mailbox')]
    source: Any = alias.get('email')
    if (not plain(source) or alias.get('enabled') is not True or type(alias.get('id')) is not int or alias['id'] <= 0
            or (number and number != alias['id']) or (known and known['email'] != source)
            or not isinstance(forward, list) or len(forward) != 1 or not isinstance(forward[0], dict)
            or str(forward[0].get('email')).lower() != mailbox.lower()):
        raise errors.Oops('SimpleLogin must return an enabled alias forwarding only to your configured mailbox. '
                         'Check that the alias is enabled, that it forwards only to ' + mailbox + ', '
                         'and that the mailbox is added and verified in SimpleLogin.')
    if not number:
        # Persist before asking for a contact, so retrying a failed send reuses this broker's identity.
        state.setdefault('simplelogin_aliases', {})[broker] = {'id': alias['id'], 'email': source}
        storage.save(state)
    if profile.get('reply_only') and profile.get('own_domain') and source.lower().endswith('@' + profile['own_domain']):
        raise errors.Oops('This SimpleLogin alias is at ' + profile['own_domain'] + ', where the letter asks for every address. Use an alias at another domain, or clear that domain in setup.')
    contact = api('aliases/' + str(alias['id']) + '/contacts', {'contact': item['to']})
    reverse: Any = contact.get('reverse_alias_address')
    if (not plain(reverse) or addresses.sender(contact.get('contact')) != item['to'].lower()
            or contact.get('block_forward') or reverse.lower() in (item['to'].lower(), mailbox.lower(), source.lower())):
        raise errors.Oops('SimpleLogin did not return a usable reverse alias for this broker. The letter is still queued.')
    # A reply comes back from this address, and a refusal names this alias: that is how the inbox knows them again.
    request['relay'] = {'alias': source.lower(), 'reverse': reverse.lower(), 'to': item['to'].lower()}
    body = item['body']
    if profile.get('reply_only'):
        for note, with_alias in zip(templates.reply_only_notes(profile), templates.reply_only_notes(dict(profile, email=source))):
            body = body.replace(note, with_alias)
        if mailbox.lower() in body.lower():
            raise errors.Oops('This letter contains your reply-only mailbox. Review it before sending.')
    return dict(item, sender=mailbox, to=reverse, body=body, relay=True)
