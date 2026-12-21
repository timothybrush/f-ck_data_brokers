"""A blank regional template must stay separate from profiles, brokers and sending."""

import contextlib
import io
import json
import runpy
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fuck_data_brokers import cli, optouts, storage


class OptOutTests(unittest.TestCase):
    def test_all_variants_are_copy_only_and_have_matching_placeholders(self):
        expected = {
            'cn': ['zh-Hans', 'en'], 'hk': ['zh-Hant', 'en'],
            'mo': ['zh-Hant', 'pt', 'en'], 'tw': ['zh-Hant', 'en'],
            'general': ['en', 'zh-Hans', 'zh-Hant', 'pt'],
        }
        self.assertEqual({key: list(langs) for key, langs in optouts.REQUESTS.items()}, expected)
        with mock.patch.object(storage, 'one_at_a_time', side_effect=AssertionError('locked state')), \
                mock.patch.object(storage, 'load', side_effect=AssertionError('read profile')), \
                mock.patch.object(storage, 'save', side_effect=AssertionError('wrote state')), \
                mock.patch('socket.socket', side_effect=AssertionError('network access')):
            for region, languages in expected.items():
                for lang in languages:
                    kinds = ['marketing', 'removal', 'profile', 'followup', 'verify']
                    if region == 'cn':
                        kinds += ['listing', 'device']
                    for kind in kinds:
                        with self.subTest(region=region, lang=lang, kind=kind), contextlib.redirect_stdout(io.StringIO()) as out:
                            self.assertEqual(cli.main(['optout', region, '--lang', lang, '--kind', kind]), 0)
                            subject, body = optouts.template(region, lang, kind)
                            self.assertEqual(out.getvalue(), subject + '\n\n' + body + '\n')
                            self.assertTrue(subject and body)
                            self.assertNotIn('\n', subject)
                            self.assertNotRegex(out.getvalue(), r'@|https?://|\ufffd')
                            self.assertEqual(body.count('['), 2 if kind == 'listing' else 1)
                            self.assertEqual(body.count('['), body.count(']'))
                            if lang.startswith('zh'):
                                self.assertRegex(subject, '[一-鿿]')

    def test_the_default_does_not_ask_for_account_or_record_deletion(self):
        for region, fragment in [('cn', '第四十四条'), ('hk', '35L'), ('mo', '第十二條'), ('tw', '立即停止'), ('general', 'marketing')]:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(['optout', region]), 0)
            self.assertIn(fragment, out.getvalue())
            self.assertNotRegex(out.getvalue(), r'删除|刪除|erase|delete|30日')
        for region, languages in optouts.REQUESTS.items():
            for lang in languages:
                _, request = optouts.template(region, lang, 'removal')
                self.assertRegex(request, '保留我的账号|保留我的帳戶|保留本人的帳號|Keep my account|Mantenham a minha conta')
                self.assertTrue(request.startswith(optouts.template(region, lang)[1].split('\n\n')[0]))
                _, profile = optouts.template(region, lang, 'profile')
                self.assertTrue(profile.startswith(optouts.template(region, lang)[1].split('\n\n')[0]))
                self.assertRegex(profile, '接口|介面|API')
                self.assertRegex(profile, '同名|namesakes|mesmo nome')
                self.assertRegex(profile, '公开职业档案|公開職業檔案|public profile|perfil público')
                if region == 'cn':
                    self.assertRegex(profile, '第二十七条|Article 27')

    def test_the_language_does_not_choose_a_law(self):
        for lang in optouts.REQUESTS['general']:
            self.assertNotRegex(optouts.template('general', lang, 'removal')[1], r'\d|第.+[条條]|Article')
        self.assertIn('第四十七条', optouts.template('cn', kind='removal')[1])
        self.assertIn('in writing', optouts.template('hk', 'en')[1])
        self.assertIn('私隱政策', optouts.template('hk', kind='removal')[1])
        self.assertIn('第十二條第二款', optouts.template('mo')[1])
        self.assertIn('artigo 12.º', optouts.template('mo', 'pt')[1])
        self.assertIn('第11條的請求於受理後30日', optouts.template('tw', kind='removal')[1])
        self.assertIn('書面通知延長理由', optouts.template('tw', kind='removal')[1])

    def test_offline_page_texts_and_zip_use_the_cli_letters_and_reviewed_links(self):
        root = Path(__file__).resolve().parents[1]
        builder = runpy.run_path(str(root / 'docs/regional-guide/build.py'))
        with tempfile.TemporaryDirectory() as temp, mock.patch('socket.socket', side_effect=AssertionError('network')):
            path = builder['build'](Path(temp))
            with zipfile.ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                page = archive.read('Start here.html').decode()
                data = json.loads(page.split('<script id="data" type="application/json">')[1].split('</script>')[0])
                self.assertEqual(set(data['providers']), {'cn', 'hk', 'mo', 'tw'})
                for code, rows in data['providers'].items():
                    self.assertEqual(len(rows), {'cn': 23, 'hk': 12, 'mo': 8, 'tw': 13}[code])
                    for route, title, category, notes in rows:
                        self.assertTrue(route.startswith(code + '-'))
                        command = data['commands'][route]
                        self.assertTrue(command.startswith(('letters --match "', 'forms --match "', 'control "')))
                        self.assertEqual('--my-number' in command, title in ('Whoscall', 'HKJunkCall'))
                        self.assertEqual(set(notes), {'zh-Hans', 'zh-Hant', 'pt', 'en'})
                        self.assertTrue(data['links'][route].startswith('https://'))
                        self.assertTrue(data['links'][route + '-coverage'].startswith('https://'))
                    self.assertEqual(any(title == 'Wiza' for _, title, _, _ in rows), code != 'mo')
                    self.assertEqual(any('Coresignal' in title for _, title, _, _ in rows), code == 'cn')
                    self.assertEqual(any(title == 'The Trade Desk' for _, title, _, _ in rows), code in ('hk', 'tw'))
                self.assertEqual(data['routes']['general'], [])
                files = [n for n in archive.namelist() if n.endswith('.txt')]
                self.assertEqual(len(files), 69)
                for name in files:
                    _, code, lang, kind = name[:-4].split('/')
                    subject, body = optouts.template(code, lang, kind)
                    self.assertEqual(data['texts'][code][lang][kind], [subject, body])
                    self.assertEqual(archive.read(name).decode(), subject + '\n\n' + body + '\n')

    def test_invalid_combinations_do_not_fall_back_to_another_region(self):
        for args in [['cn', '--lang', 'pt'], ['mo', '--lang', 'zh-Hans'], ['general', '--kind', 'listing'],
                     ['tw', '--kind', 'device'], ['hk', '--send']]:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stopped:
                cli.main(['optout'] + args)
            self.assertEqual(stopped.exception.code, 2)
            self.assertEqual(out.getvalue(), '')

    def test_a_legacy_windows_pipe_gets_intact_utf8(self):
        with io.TextIOWrapper(io.BytesIO(), encoding='cp1252') as pipe, contextlib.redirect_stdout(pipe):
            self.assertEqual(cli.main(['optout', 'cn']), 0)
            self.assertIn('请停止营销', pipe.buffer.getvalue().decode('utf-8'))
            self.assertEqual(pipe.encoding, 'cp1252')
