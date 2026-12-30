"""Permanent KM document identifiers. All paths in results are disposable hints."""
import csv
import io
import re
from collections import defaultdict

REPO = r'(?:app|corelib|builder)'
ID = re.compile(REPO + r'/(?:D[A-F0-9]{12}|T[A-F0-9]{12}(?:/[A-Za-z0-9_-]+)?)')
TAG = re.compile(r'<!--km:(D[A-F0-9]{12})-->')


def valid(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def markdown(text):
    """A marker is attached to the actual heading, row or paragraph, not the next line."""
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        boundary = re.match(r'^ {0,3}(\x60{3,}|~{3,})(.*)$', line)
        if boundary:
            run, tail = boundary.groups()
            if not fence:
                fence = run
            elif run.startswith(fence) and not tail.strip():
                fence = None
            continue
        if fence or '<!--km:' not in line:
            continue
        content = TAG.sub('', line).strip(' \t|#')
        if not content or '<!--km:' in content:
            raise ValueError(f'空白或损坏的文档编号，位置 {number}')
        for token in TAG.findall(line):
            yield token, number


def resolve(rows, cards, files, tables):
    """files yields (repo, POSIX relative path, UTF-8 text). No board or Git I/O here."""
    wanted = defaultdict(set)
    for row in rows:
        for ref in [row['spec'], *row.get('refs', [])]:
            wanted[ref].add(row['project'] + '/' + row['id'])
    for card in cards.values():
        for ref in card.get('docs', []):
            wanted[ref].add(card['key'])
    if not all(valid(x) for x in wanted):
        raise ValueError('存在未转换的文档引用')
    found = defaultdict(list)
    selectors = defaultdict(list)
    for name, catalog in tables.items():
        for token, selector in catalog.items():
            if not re.fullmatch('T[A-F0-9]{12}', token) or set(selector) != {'columns', 'examples'}:
                raise ValueError('无效表格标识 ' + token)
            header, examples = selector['columns'], selector['examples']
            if (not isinstance(header,list) or not header or not isinstance(examples,list)
                    or not all(isinstance(v,str) and v for v in header+examples)):
                raise ValueError('无效表格选择条件 ' + token)
            selectors[name, tuple(header)].append((name+'/'+token, set(examples)))

    for name, path, text in files:
        location = name + '/' + path
        if path.lower().endswith('.md'):
            try:
                for token, number in markdown(text):
                    found[name+'/'+token].append(f'{location}:{number}')
            except ValueError as error:
                raise ValueError(location + ' ' + str(error)) from error
        elif path.lower().endswith('.csv'):
            reader = csv.reader(io.StringIO(text, newline=''))
            header = tuple(next(reader, []))
            candidates = selectors.get((name, header))
            if not candidates:
                continue
            keys = defaultdict(list)
            for row in reader:
                if row:
                    keys[row[0]].append(reader.line_num)
            for table, examples in candidates:
                if examples and examples.isdisjoint(keys):
                    continue
                found[table].append(location)
                for key, numbers in keys.items():
                    ref = table+'/'+key
                    if ref in wanted:
                        found[ref].extend(f'{location}:{n}' for n in numbers)
    issues = {}
    for ref in sorted(set(found) | set(wanted)):
        hits = found[ref]
        if len(hits) != 1 or (ref.count('/')==2 and len(found[ref.rsplit('/',1)[0]])!=1):
            issues[ref] = dict(reason='编号重复或表格不唯一' if hits else '依据缺失',
                               candidates=sorted(hits), affected=sorted(wanted[ref]))
    # Fail closed on genuine orphaning. Never silently use a nearby paragraph.
    if issues:
        raise ValueError('文档定位需核对 ' + str(issues))
    return {ref:found[ref][0] for ref in sorted(wanted)}

if __name__ == '__main__':
    # Print a fresh anchor. Does not write to the repository or start the board.
    import uuid
    print('<!--km:D' + uuid.uuid4().hex[:12].upper() + '-->')
