"""Exercise the read-only catalog against synthetic documents and a disposable board."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import board as b


class Registry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='TEST-registry-')
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.folder = root / 'board'
        self.file = root / 'TEST-register.json'
        self.db = self.folder / 'baseline.sqlite3'
        self.pins = dict(app='TEST-A', corelib='TEST-C', builder='TEST-B')
        self.base = dict(project='app', id='TEST-1', kind='goal', revision=1,
                         title='合成目标', owner='模拟岗', state='gap', detail='仅测试',
                         spec='docs/TEST.md', criteria=['TEST-1@1'], depends=[])
        self.child = dict(self.base, id='TEST-2', parent='app/TEST-1', scope='hold',
                          acceptance=['核对合成数据'], refs=['app/docs/TEST.md:2-4'],
                          aliases=['TEST-ALIAS'])
        self.items = b.validate([self.base, self.child])
        self.doc = dict(meta=dict(base=b.digest(self.items), read_only=True), rows=[
            dict(key='old/TEST-1', state='history', title='合成旧号', refs=['TEST:1'],
                 links=['app/TEST-1', 'ref/TEST-2']),
            dict(key='ref/TEST-2', state='reference', title='合成来源', refs=['TEST:2']),
        ])
        with b.database(self.folder, 'new') as c:
            b.plan(c, self.pins, self.items, 'init')

    def load(self, doc, items=None):
        self.file.write_text(b.encode(doc), encoding='utf8')
        return b.read_catalog(self.file, self.items if items is None else items)

    def plan(self, register=None, items=None, expected=None):
        mode = 'diff' if expected is None else 'sync'
        with b.database(self.folder, 'ro' if mode == 'diff' else 'rw') as c:
            return b.plan(c, self.pins, self.items if items is None else items,
                          mode, expected=expected, register=register)

    def sync(self, register=None, items=None):
        preview = self.plan(register, items)
        return self.plan(register, items, expected=preview['expected'])

    def test_initial_board_has_no_history(self):
        with b.database(self.folder) as c:
            self.assertEqual(b.catalog(c), {})
            data = b.fetch(c)
        self.assertEqual(data['register'], {})
        self.assertIsNone(data['register_hash'])
        self.assertFalse(data['stale'])
        other = self.folder.parent / 'TEST-other' / 'board'
        with self.assertRaises(ValueError):
            with b.database(other, 'new') as c:
                b.plan(c, self.pins, self.items, 'init', register=self.load(self.doc))

    def test_optional_fields_and_parent_graph(self):
        self.assertNotIn('scope', self.items['app/TEST-1'])
        for field in ('parent', 'scope', 'acceptance', 'refs', 'aliases'):
            self.assertEqual(self.items['app/TEST-2'][field], self.child[field])
            partial = self.child.copy()
            del partial[field]
            with self.subTest(missing=field), self.assertRaises(ValueError):
                b.validate([self.base, partial])
        for change in (dict(scope='verified'), dict(acceptance=[]), dict(refs=[]),
                       dict(refs=['docs/../TEST.md:1']), dict(refs=['docs/TEST.md:0']),
                       dict(aliases=['TEST', 'TEST']), dict(parent='app/TEST-missing'),
                       dict(parent='app/TEST-2'), dict(dispatch=True), dict(kind='task')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                b.validate([self.base, dict(self.child, **change)])
        with self.assertRaises(ValueError):
            b.validate([dict(self.base, depends=['app/TEST-2']), self.child])

    def test_catalog_rejects_bad_bindings_and_business_fields(self):
        self.assertEqual(self.load(self.doc), self.doc)
        for change in (dict(key='ref/TEST-2'), dict(key='app/TEST-1'),
                       dict(links=['old/TEST-missing']), dict(refs=[]), dict(state='claimed'),
                       dict(kind='task'), dict(dispatch=True), dict(revision=1)):
            doc = copy.deepcopy(self.doc)
            doc['rows'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load(doc)
        for change in (dict(base=b.digest({})), dict(read_only=False), dict(read_only=1),
                       dict(dispatch=True)):
            doc = copy.deepcopy(self.doc)
            doc['meta'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load(doc)
        with self.assertRaises(ValueError):
            self.load(dict(self.doc, tasks=[]))

    def test_direct_plan_revalidates_catalog(self):
        raw = self.db.read_bytes()
        for section, change in (('meta', dict(dispatch=True)), ('meta', dict(read_only=False)),
                                ('meta', dict(base=b.digest({}))), ('row', dict(kind='task')),
                                ('row', dict(links=['old/TEST-missing']))):
            doc = self.load(self.doc)
            target = doc['meta'] if section == 'meta' else doc['rows'][0]
            target.update(change)
            with self.subTest(section=section, change=change):
                with self.assertRaises(ValueError):
                    self.plan(doc)
                self.assertEqual(self.db.read_bytes(), raw)

    def test_preview_and_sync_preserve_cards_and_notes(self):
        with b.database(self.folder, 'rw') as c:
            b.note(c, 'app/TEST-1', 1, '保留这条测试备注')
        before = b.view(self.folder)
        raw = self.db.read_bytes()
        reg = self.load(self.doc)
        preview = self.plan(reg)
        self.assertTrue(preview['register_changed'])
        self.assertEqual(preview['changed'], [])
        self.assertEqual(self.db.read_bytes(), raw)
        other = copy.deepcopy(reg)
        other['rows'][0]['title'] = '另一合成标题'
        with self.assertRaises(ValueError):
            self.plan(self.load(other), expected=preview['expected'])
        self.assertEqual(self.db.read_bytes(), raw)
        self.plan(reg, expected=preview['expected'])
        synced = self.db.read_bytes()
        with self.assertRaises(ValueError):
            self.plan(reg, expected=preview['expected'])
        self.assertFalse(self.sync(reg)['register_changed'])
        self.assertEqual(self.db.read_bytes(), synced)
        with b.database(self.folder) as c:
            self.assertEqual(b.catalog(c), self.doc)
            data = b.fetch(c)
        self.assertEqual(data['register'], self.doc)
        self.assertEqual(data['register_hash'], b.digest(reg))
        self.assertEqual(data['cards'], before['cards'])
        self.assertEqual(data['notes'], before['notes'])
        self.assertTrue(data['paused'])
        self.assertFalse(data['dispatch'] or data['live'] or data['stale'])
        with self.assertRaises(ValueError):
            with b.database(self.folder, 'rw') as c:
                b.note(c, 'old/TEST-1', 1, '不能作任务')

    def test_revision_change_marks_old_catalog_stale_until_replaced(self):
        self.sync(self.load(self.doc))
        for change in (dict(scope='deferred'), dict(parent=''), dict(acceptance=['新测试验标'])):
            same = b.validate([self.base, dict(self.child, **change)])
            with self.subTest(change=change):
                self.assertEqual(self.plan(items=same)['conflict'], ['app/TEST-2'])
                with self.assertRaises(ValueError):
                    self.sync(items=same)
        new = b.validate([self.base, dict(self.child, scope='deferred', revision=2)])
        with self.assertRaises(ValueError):
            self.load(self.doc, new)
        self.sync(items=new)
        data = b.view(self.folder)
        self.assertTrue(data['stale'])
        self.assertEqual(data['register'], self.doc)
        updated = copy.deepcopy(self.doc)
        updated['meta']['base'] = b.digest(new)
        self.sync(self.load(updated, new), new)
        data = b.view(self.folder)
        self.assertFalse(data['stale'])
        self.assertEqual(data['register'], updated)

    def test_tampered_register_keys_and_positions_fail_closed(self):
        self.sync(self.load(self.doc))
        with b.database(self.folder, 'rw') as c:
            # Move the last row without reordering the payloads covered by the digest.
            for sql in ("UPDATE register_rows SET key='old/TEST-other' WHERE key='old/TEST-1'",
                        "UPDATE register_rows SET pos=17 WHERE key='ref/TEST-2'"):
                with self.subTest(sql=sql):
                    c.execute('SAVEPOINT mutation')
                    try:
                        self.assertEqual(c.execute(sql).rowcount, 1)
                        for read in (b.catalog, b.fetch):
                            with self.assertRaises(ValueError):
                                read(c)
                    finally:
                        c.execute('ROLLBACK TO mutation')
                        c.execute('RELEASE mutation')
            self.assertEqual(b.catalog(c), self.doc)

    def test_tampered_register_body_fails_closed(self):
        self.sync(self.load(self.doc))
        with b.database(self.folder, 'rw') as c:
            body = b.encode(dict(self.doc['rows'][0], title='合成篡改'))
            c.execute('UPDATE register_rows SET body=? WHERE key=?', (body, 'old/TEST-1'))
        with b.database(self.folder) as c:
            for read in (b.catalog, b.fetch):
                with self.subTest(read=read.__name__), self.assertRaises(ValueError):
                    read(c)
        with self.assertRaises(ValueError):
            self.plan(self.load(self.doc))


if __name__ == '__main__':
    unittest.main(verbosity=2)
