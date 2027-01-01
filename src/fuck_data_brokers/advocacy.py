"""Letters to representatives. Only the person writing one can say it went or was answered."""

from __future__ import annotations

import re
import secrets
import webbrowser
from typing import Any
from urllib.parse import quote

from . import clock, coverage, errors, laws, person, prompts, storage
from .shapes import Profile


# Look up the current office on the day, without sending anyone's profile to a directory.
US = ('state legislator', 'https://www.usa.gov/elected-officials',
      'Does our state have a public data broker registry and a free, single opt-out? Would you support introducing any missing protections and making existing ones easier to use?')
DC = ('Councilmember', 'https://dccouncil.gov/councilmembers/',
      'Would you ask the Council to review how District residents can find data brokers and opt out of data sales?')
AUSTRALIA = ('MP', 'https://www.aph.gov.au/Senators_and_Members',
             'Would you ask the minister responsible for privacy how Australians can identify data brokers and stop the resale of their details?')
UK = ('MP', 'https://members.parliament.uk/FindYourMP',
      'Would you ask the government how people can find which brokers hold their details and exercise their rights in one place?')
CANADA = ('MP', 'https://www.ourcommons.ca/members/en',
          'Would you raise a common opt-out for data brokers with the federal minister and ask how it could work across provinces?')
OTHER = ('representative', '',
         'Would you raise the need for a public list of data brokers and a free way to stop them selling personal information?')


def route(profile: Profile) -> tuple[str, str, str]:
    place = profile['place']
    if place in laws.US_PLACES:
        return DC if coverage.state_code(profile.get('region') or profile.get('batch_state')) == 'DC' else US
    if place == 'australia':
        return AUSTRALIA
    if place in ('canada_other', 'quebec'):
        return CANADA
    return UK if place == 'uk' else OTHER


def draft(profile: Profile, office: str, detail: str) -> dict[str, Any]:
    ref = 'adv-' + secrets.token_hex(6)
    region = profile.get('region') or profile.get('batch_state') or profile.get('country') or profile.get('batch_country')
    area = ', '.join(filter(None, (profile.get('city'), region)))
    if not area or not profile.get('name'):
        raise errors.Oops('Run "setup" to add your name and location before writing a letter.')
    office, detail = person.shown(office).strip(), person.shown(detail).strip()
    if not office:
        raise errors.Oops('Enter the name of the office.')
    request = route(profile)[2]
    if profile['place'] == 'california':
        request = 'How is California measuring whether DROP requests lead to deletion? Would you support public reporting on compliance and enforcement?'
    elif profile['place'] in ('oregon', 'texas'):
        request = 'How can residents use the state registry to reach every listed broker? Would you support a single free opt-out across the registry?'
    body = [f'Dear {office},', f'I live in {area}. I am concerned about companies selling personal information without our knowledge.',
            detail, request, 'What protections apply here today, and what steps will you take to address any gaps?',
            'Thank you,\n' + profile['name']]
    return dict(ref=ref, office=office, area=area, created=clock.now(), subject=f'Data broker privacy in {area} [{ref}]',
                body='\n\n'.join(filter(None, body)), sent=0, answered=0, matches={})


def summary(letters: dict[str, Any]) -> dict[str, int]:
    counts = {}
    for letter in letters.values():
        if letter.get('closed'):
            key = 'closed'
        elif letter['answered']:
            key = 'answered'
        elif not letter['sent']:
            key = 'draft'
        elif len(letter['matches']) > letter.get('reviewed', 0):
            key = 'possible_reply'
        else:
            key = 'waiting'
        counts[key] = counts.get(key, 0) + 1
    return counts


def status(letter: dict[str, Any]) -> str:
    if letter.get('closed'):
        return 'Closed ' + clock.day(letter['closed'])
    if letter['answered']:
        return 'Sent ' + clock.day(letter['sent']) + ' | Answered ' + clock.day(letter['answered'])
    if not letter['sent']:
        return 'Draft ' + clock.day(letter['created'])
    line = 'Sent ' + clock.day(letter['sent'])
    if len(letter['matches']) > letter.get('reviewed', 0):
        line += ' | Possible reply ' + clock.day(max(letter['matches'].values())) + ' - search your mailbox for ' + letter['ref']
    return line


def notice(letters: dict[str, Any], subject: str, key: str, arrived: float) -> str | None:
    """None for unrelated mail, an empty string for an old or inactive match."""
    for ref in re.findall(r'\badv-[0-9a-f]{12}\b', subject.lower()):
        letter = letters.get(ref)
        if not letter:
            continue
        if not waiting(letter) or arrived < letter['created'] - 300 or key in letter['matches']:
            return ''
        letter['matches'][key] = int(arrived)
        return 'Possible reply about your letter to ' + letter['office'] + '. Search your mailbox for ' + ref + ' and review it in advocate.'
    return None


def waiting(letter: dict[str, Any]) -> bool:
    return bool(letter['sent'] and not letter['answered'] and not letter.get('closed'))


def review(letter: dict[str, Any]) -> None:
    print('\nSubject: ' + letter['subject'] + '\n\n' + letter['body'])
    if letter.get('closed') or letter['answered']:
        if prompts.ask('Reopen this letter? (y/N)').lower() in ('y', 'yes'):
            letter.update(closed=0, answered=0)
        return
    if letter['sent']:
        action = prompts.ask('Y. Mark answered   C. Close without an answer   Enter to keep waiting').lower()
        if action == 'c':
            letter['closed'] = clock.now()
        elif action in ('y', 'yes'):
            letter['answered'] = clock.now()
        elif len(letter['matches']) > letter.get('reviewed', 0) and prompts.ask('Dismiss current alerts and keep waiting? (y/N)').lower() in ('yes', 'y'):
            letter['reviewed'] = len(letter['matches'])
        return
    print('\nCopy into the official form or use your mail app. Keep the reference in the subject if possible.')
    action = prompts.ask('Y. Open mail app and add the verified address   C. Close draft   Enter to skip').lower()
    if action == 'c':
        letter['closed'] = clock.now()
        return
    if action in ('y', 'yes'):
        body = letter['body'].replace('\n', '\r\n')
        link = 'mailto:?subject=' + quote(letter['subject'], safe='') + '&body=' + quote(body, safe='')
        if len(link) > 2000 or not webbrowser.open(link):
            print('Could not open a mail app. Copy the text above.')
    if prompts.ask('Already sent or submitted this letter? (y/N)').lower() in ('y', 'yes'):
        letter['sent'] = clock.now()


def record(profile: Profile, letter: dict[str, Any], before: dict[str, Any] | None = None) -> None:
    # Keep mailbox matches and other work completed while the letter was open.
    with storage.one_at_a_time():
        state = storage.load()
        if profile != state.get('profile'):
            raise errors.Oops('Your profile changed. Open advocate again before saving this letter.')
        letters = state.setdefault('advocacy', {})
        if before is None:
            letters[letter['ref']] = letter
        else:
            saved = letters.get(letter['ref'])
            fields = ('sent', 'answered', 'closed', 'reviewed')
            if not saved or any(saved.get(field) != before.get(field) for field in fields):
                raise errors.Oops('This letter changed in another session. Reopen it to review its status.')
            for field in fields:
                if field in letter:
                    saved[field] = letter[field]
        storage.save(state)


def do_advocate() -> None:
    while True:
        with storage.one_at_a_time():
            state = storage.load()
        profile = person.need_profile(state)
        role, url, _ = route(profile)
        items = list(state.get('advocacy', {}).values())
        print('\nPrivacy letters to representatives')
        for number, letter in enumerate(items, 1):
            print(f"{number}. {letter['office']} ({letter['area']}) - {status(letter)}")
        choice = prompts.ask('N. New letter   I. Check FDB inbox   Number to review   Enter to return').lower()
        if not choice:
            return
        if choice == 'i':
            from . import commands
            with storage.one_at_a_time():
                state = storage.load()
                commands.attempt(lambda: commands.do_inbox(state))
                storage.save(state)
            continue
        elif choice == 'n':
            print('Check local rules and the office contact instructions. Use your own words and leave out sensitive details.')
            if url:
                print('Find your ' + role + ': ' + url)
                if prompts.ask('Open the official directory? (y/N)').lower() in ('y', 'yes'):
                    webbrowser.open(url)
            else:
                print('No directory configured here. Check your legislature website for the right office and permitted contact method.')
            office = prompts.ask('Name and title of your ' + role + ' (blank to cancel)')
            if not office or not office.isprintable():
                continue
            detail = prompts.ask('How has this affected you? (optional)')
            letter = draft(profile, office, detail)
            record(profile, letter)
        else:
            index = prompts.menu_number(choice, len(items))
            if not index:
                print('Choose a letter number, N or I.')
                continue
            letter = items[index - 1]
        before = letter.copy()
        review(letter)
        if letter != before:
            record(profile, letter, before)
