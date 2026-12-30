# coding: utf-8
"""
Run with: python tests/test_chaptarr_client.py (Python 2.7 or 3)
All of the data in here is made up.
"""
import json
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'Contents', 'Code'))

import chaptarr_client as cc  # noqa: E402


class FakeChaptarr(object):
    def __init__(self, files=None, answers=None, missing=()):
        # files: {book_id: [(author_id, path)]}
        self.files = files or {}
        self.answers = answers or {}
        self.missing = missing
        self.error = None
        self.requests = []

    def fetch(self, path):
        self.requests.append(path)
        if self.error:
            raise self.error
        if path in self.answers:
            return json.dumps(self.answers[path])
        if path.startswith('/api/v1/book/ids?'):
            return json.dumps(sorted(self.files))
        if path.startswith('/api/v1/bookfile?'):
            found = []
            for part in path.split('?')[1].split('&'):
                book_id = int(part.split('=')[1])
                if book_id in self.missing:
                    raise cc.ChaptarrError('gone', 404)
                for author_id, name in self.files[book_id]:
                    found.append({'bookId': book_id, 'authorId': author_id,
                                  'path': name})
            return json.dumps(found).encode('utf-8')
        raise cc.ChaptarrError('no answer for ' + path, 404)

    def count(self, start):
        return len([r for r in self.requests if r.startswith(start)])


class ClientCase(unittest.TestCase):
    def make(self, server, plex=None, chaptarr=None):
        self.now = 1000.0
        self.logs = []
        return cc.ChaptarrClient(
            fetch=server.fetch, quote=lambda text: text.replace(' ', '%20'),
            clock=lambda: self.now, lock=threading.Lock(),
            log=lambda level, message: self.logs.append((level, message)),
            plex_prefix=plex, chaptarr_prefix=chaptarr)


class PathTests(unittest.TestCase):
    def test_blank_leaves_path_alone(self):
        self.assertEqual(cc.translate_path('/a/b.m4b', None, None), '/a/b.m4b')
        self.assertEqual(cc.translate_path('/a/b.m4b', '', ''), '/a/b.m4b')

    def test_one_sided_leaves_path_alone(self):
        self.assertEqual(cc.translate_path('/a/b', '/a', None), '/a/b')
        self.assertEqual(cc.translate_path('/a/b', None, '/c'), '/a/b')

    def test_translates_with_or_without_trailing_slash(self):
        for old in ['/plex', '/plex/']:
            for new in ['/books', '/books/']:
                self.assertEqual(
                    cc.translate_path('/plex/A/b.m4b', old, new),
                    '/books/A/b.m4b')

    def test_only_whole_folder_names(self):
        self.assertEqual(
            cc.translate_path('/data/audiobooks/x', '/data/audio', '/other'),
            '/data/audiobooks/x')

    def test_root_folder(self):
        self.assertEqual(
            cc.translate_path('/A/b', '/', '/books'), '/books/A/b')
        self.assertEqual(
            cc.translate_path('/books/A/b', '/books', '/'), '/A/b')

    def test_windows_paths(self):
        self.assertEqual(
            cc.translate_path('D:\\Books\\A\\b.m4b', 'D:\\Books\\', '/books'),
            '/books/A/b.m4b')
        self.assertEqual(
            cc.translate_path('\\\\nas\\books\\b', '\\\\nas\\books', '/b'),
            '/b/b')

    def test_backslash_in_linux_name_is_kept(self):
        self.assertEqual(cc.normalise_path('/a/b\\c'), '/a/b\\c')

    def test_accents_as_bytes_or_text(self):
        text = u'/data/Zo\xeb/\u0391.m4b'
        self.assertEqual(cc.normalise_path(text.encode('utf-8')), text)
        self.assertEqual(cc.normalise_path(text), text)


class IndexTests(ClientCase):
    def test_finds_book_and_only_loads_once(self):
        server = FakeChaptarr({1: [(7, u'/b/\xe9.m4b')], 2: [(8, '/b/2.m4b')]})
        client = self.make(server)
        self.assertEqual(client.find_book([u'/b/\xe9.m4b'.encode('utf-8')]), 1)
        self.assertEqual(client.find_book(['/b/2.m4b']), 2)
        self.assertEqual(server.count('/api/v1/book/ids'), 1)

    def test_translates_before_looking(self):
        client = self.make(FakeChaptarr({1: [(7, '/b/1.m4b')]}), '/plex', '/b')
        self.assertEqual(client.find_book(['/plex/1.m4b']), 1)

    def test_one_path_setting_is_reported(self):
        self.make(FakeChaptarr(), '/plex', None)
        self.assertEqual(self.logs[0][0], 'error')

    def test_batches(self):
        files = dict((i, [(1, '/b/%d' % i)]) for i in range(1, 251))
        server = FakeChaptarr(files)
        client = self.make(server)
        self.assertEqual(client.find_book(['/b/250']), 250)
        self.assertEqual(server.count('/api/v1/bookfile'), 3)
        self.assertEqual(len(client.index), 250)

    def test_deleted_book_only_loses_itself(self):
        files = dict((i, [(1, '/b/%d' % i)]) for i in range(1, 101))
        client = self.make(FakeChaptarr(files, missing=(42,)))
        self.assertEqual(client.find_book(['/b/41']), 41)
        self.assertEqual(len(client.index), 99)

    def test_miss_reloads_only_after_a_while(self):
        server = FakeChaptarr({1: [(7, '/b/1')]})
        client = self.make(server)
        self.assertEqual(client.find_book(['/b/2']), None)
        server.files[2] = [(7, '/b/2')]
        self.assertEqual(client.find_book(['/b/2']), None)
        self.now += cc.INDEX_MISS_AGE + 1
        self.assertEqual(client.find_book(['/b/2']), 2)
        self.assertEqual(server.count('/api/v1/book/ids'), 2)

    def test_old_index_reloads(self):
        server = FakeChaptarr({1: [(7, '/b/1')]})
        client = self.make(server)
        client.find_book(['/b/1'])
        server.files = {9: [(7, '/b/1')]}
        self.now += cc.INDEX_MAX_AGE + 1
        self.assertEqual(client.find_book(['/b/1']), 9)

    def test_offline_from_the_start(self):
        server = FakeChaptarr({1: [(7, '/b/1')]})
        server.error = cc.ChaptarrError('offline')
        client = self.make(server)
        for _ in range(3):
            self.assertRaises(cc.ChaptarrError, client.find_book, ['/b/1'])
        self.assertEqual(len(server.requests), 1)
        server.error = None
        self.now += cc.INDEX_RETRY_AGE + 1
        self.assertEqual(client.find_book(['/b/1']), 1)

    def test_offline_later_uses_old_index(self):
        server = FakeChaptarr({1: [(7, '/b/1')]})
        client = self.make(server)
        client.find_book(['/b/1'])
        server.error = cc.ChaptarrError('offline')
        self.now += cc.INDEX_MAX_AGE + 1
        self.assertEqual(client.find_book(['/b/1']), 1)
        self.assertEqual(self.logs[-1][0], 'error')

    def test_wrong_key_keeps_its_code(self):
        server = FakeChaptarr()
        server.error = cc.ChaptarrError('refused', 401)
        try:
            self.make(server).find_book(['/b/1'])
        except cc.ChaptarrError as error:
            self.assertEqual(error.code, 401)
        else:
            self.fail('no error')

    def test_login_page_is_an_error(self):
        client = self.make(FakeChaptarr())
        client.fetch = lambda path: '<html>Log in</html>'
        self.assertRaises(cc.ChaptarrError, client.find_book, ['/b/1'])
        self.assertFalse(client.lock.locked())


class AuthorTests(ClientCase):
    def server(self):
        return FakeChaptarr(
            {1: [(7, '/b/1')], 2: [(8, '/b/2')], 3: [(8, '/b/3')]},
            {'/api/v1/author/7': {'authorName': u'Zo\xeb A. Writer'},
             '/api/v1/author/8': {'authorName': 'Bob'}})

    def test_one_author_needs_no_lookup(self):
        server = self.server()
        self.assertEqual(self.make(server).find_author(['/b/2'], 'X'), 8)
        self.assertEqual(server.count('/api/v1/author'), 0)

    def test_name_wins_over_count(self):
        client = self.make(self.server())
        paths = ['/b/1', '/b/2', '/b/3']
        self.assertEqual(client.find_author(paths, u'zo\xeb a writer'), 7)
        self.assertEqual(
            client.find_author(paths, u'Zo\xeb A Writer'.encode('utf-8')), 7)

    def test_otherwise_most_files(self):
        client = self.make(self.server())
        self.assertEqual(
            client.find_author(['/b/1', '/b/2', '/b/3'], 'Various'), 8)

    def test_unknown(self):
        client = self.make(self.server())
        self.assertEqual(client.find_author(['/x'], 'A'), None)
        self.assertEqual(client.find_author([], 'A'), None)


class DetailTests(ClientCase):
    def details(self, book, editions=(), limit=0):
        server = FakeChaptarr(answers={
            '/api/v1/book/1': book, '/api/v1/edition?bookId=1': list(editions)})
        return self.make(server).book_details(1, limit)

    def test_everything(self):
        found = self.details({
            'title': 'A Tale', 'seriesTitle': 'Tales, Tall #4',
            'overview': '<p>One &amp; two</p><p>Three</p>',
            'foreignEditionId': 'x:2', 'releaseDate': '2019-05-14T00:00:00Z',
            'ratings': {'value': 4.7}, 'author': {'authorName': 'Bob'},
            'genres': ['Fantasy', 'Audiobook', 'fantasy', 'Magic', 'War'],
            'images': [{'coverType': 'cover',
                        'url': '/MediaCover/Books/1/cover.jpg?v=5'}],
        }, [
            {'foreignEditionId': 'x:1', 'monitored': True, 'publisher': 'No'},
            {'foreignEditionId': 'x:2', 'publisher': 'Yes', 'subtitle': 'Sub',
             'narratorNames': ['Ann', 'Ann']},
        ], limit=2)
        self.assertEqual(found, {
            'title': 'A Tale', 'subtitle': 'Sub', 'author': 'Bob',
            'narrators': ['Ann'], 'series': 'Tales, Tall', 'position': '4',
            'all_series': ['Tales, Tall'],
            'summary': 'One & two\nThree', 'publisher': 'Yes',
            'date': '2019-05-14', 'rating': 9.4,
            'genres': ['Fantasy', 'Magic'],
            'cover': '/api/v1/mediacover/book/1/cover.jpg?v=5'})
        self.assertEqual(cc.book_title(found, True), 'A Tale')
        self.assertEqual(cc.book_title(found, False), 'A Tale: Sub')
        self.assertEqual(cc.book_sort_title(found, 'A Tale'),
                         'Tales, Tall, Book 4 - A Tale')

    def test_missing_and_null_fields(self):
        empty = dict((key, None) for key in [
            'title', 'seriesTitle', 'overview', 'releaseDate', 'ratings',
            'author', 'genres', 'images', 'narratorNames'])
        for book in [{}, empty]:
            found = self.details(book)
            self.assertEqual(found['title'], '')
            self.assertEqual(found['narrators'], [])
            self.assertEqual(found['cover'], None)
            self.assertEqual(found['rating'], 0)
        self.assertEqual(self.details(
            {'releaseDate': '0001-01-01T00:00:00Z'})['date'], '')

    def test_monitored_edition_is_second_choice(self):
        editions = [{'publisher': 'A'}, {'publisher': 'B', 'monitored': True}]
        self.assertEqual(cc.pick_edition({}, editions)['publisher'], 'B')
        self.assertEqual(cc.pick_edition({}, editions[:1]), {})

    def test_narrator_order(self):
        book = {'narratorNames': ['A'], 'availableNarrators': ['C']}
        edition = {'narratorNames': ['B']}
        self.assertEqual(cc.pick_narrators(book, edition), ['A'])
        del book['narratorNames']
        self.assertEqual(cc.pick_narrators(book, edition), ['B'])
        self.assertEqual(cc.pick_narrators(book, {'narrator': 'D'}), ['D'])
        self.assertEqual(cc.pick_narrators(book, {}), ['C'])
        book['availableNarrators'] = ['C', 'D']
        self.assertEqual(cc.pick_narrators(book, {}), [])

    def test_author(self):
        server = FakeChaptarr(answers={'/api/v1/author/5': {
            'authorName': 'Ann Bee', 'authorNameLastFirst': 'Bee, Ann',
            'images': [
                {'coverType': 'poster', 'url': 'https://example.com/a.jpg'},
                {'coverType': 'poster',
                 'url': '/base/MediaCover/5/poster-250.jpg?v=1'}]}})
        found = self.make(server).author_details(5)
        self.assertEqual(found['sort_name'], 'Bee, Ann')
        self.assertEqual(
            found['cover'], '/api/v1/mediacover/author/5/poster-500.jpg?v=1')

    def test_series(self):
        self.assertEqual(cc.split_series('A #1.5'), ('A', '1.5'))
        self.assertEqual(cc.split_series('A'), ('A', ''))
        self.assertEqual(cc.split_series(None), ('', ''))
        for position, wanted in [
                ('7, 7 pt. 1/2', '7'), ('1, 1.5, 2.5', '1'), ('1-3', '1-3'),
                ('4A', '4A'), ('2.5-4', '2.5-4'), ('Special', 'Special')]:
            self.assertEqual(
                cc.split_series('A #' + position), ('A', wanted))

    def pick(self, labels, title='A Tale'):
        return cc.pick_series({'title': title, 'seriesLabels': labels})

    def test_main_series_is_not_a_wide_one(self):
        self.assertEqual(
            self.pick(['Big Universe #1', 'Realm - Publication Order #2',
                       'Small #3', 'Loose']),
            ('Small', '3', ['Big Universe', 'Realm - Publication Order',
                            'Small', 'Loose']))
        self.assertEqual(
            self.pick(['Loose', 'Big Universe #1'])[:2], ('Big Universe', '1'))
        self.assertEqual(self.pick(['Loose'])[:2], ('Loose', ''))

    def test_split_and_translated_series_are_left_out(self):
        self.assertEqual(
            self.pick([u'\u05d0\u05d1 #1', 'Tales Split-Volume Edition #1',
                       'Tales (1-in-2) #1', 'Tales #1', u'T\xe4les #2']),
            ('Tales', '1', ['Tales', u'T\xe4les']))
        self.assertEqual(
            self.pick([u'\u05d0\u05d1 #1', 'B #2'], u'\u05d2')[0],
            u'\u05d0\u05d1')
        self.assertEqual(
            self.pick([u'\u05d0\u05d1 #1'])[:2], (u'\u05d0\u05d1', '1'))
        self.assertEqual(self.pick([]), ('', '', []))

    def test_titles(self):
        self.assertEqual(cc.simplify_title('A, Book One'), 'A')
        self.assertEqual(cc.simplify_title('A (Unabridged)'), 'A')
        self.assertEqual(cc.simplify_title('Unabridged'), 'Unabridged')
        self.assertEqual(cc.simplify_title('The Bridge'), 'The Bridge')

    def test_text_with_less_than_sign_is_kept(self):
        self.assertEqual(cc.clean_html('1 < 2 > 0'), '1 < 2 > 0')


class SearchTests(ClientCase):
    def test_only_audiobooks(self):
        server = FakeChaptarr(answers={
            '/api/v1/library/search?limit=20&term=red%20sun': {
                'authors': [{'id': 3, 'name': 'Red'}],
                'books': [
                    {'id': 1, 'title': 'Red Sun', 'authorName': 'Bob',
                     'localAudiobookBooks': [{'id': 1, 'narrator': 'Ann'}],
                     'localEbookBooks': [{'id': 2}]},
                    {'id': 4, 'title': 'Red', 'localAudiobookBooks': []}]}})
        client = self.make(server)
        self.assertEqual(client.search_books('red sun'), [{
            'id': 1, 'title': 'Red Sun', 'author': 'Bob', 'narrator': 'Ann'}])
        self.assertEqual(
            client.search_authors('red sun'), [{'id': 3, 'name': 'Red'}])


if __name__ == '__main__':
    unittest.main()
