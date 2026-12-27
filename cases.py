"""Table of cases of pjp-MV1: prints «case<TAB>result» for the kit of fork_proof.py."""
import array
import collections
import copy
import json
import os
import re
import subprocess
import sys
from collections.abc import MutableSequence, Sequence

import jsonpatch

FAIL = {'op': 'test', 'path': '/missing', 'value': 1}


def move(from_, path):
    return {'op': 'move', 'from': from_, 'path': path}


def show(doc):
    return json.dumps(doc, default=lambda value: value.data if hasattr(value, 'data') else dict(value) if isinstance(value, collections.ChainMap) else list(value))


class Store:
    def __init__(self, **data):
        self.data = data

    def __getitem__(self, key):
        return self.data[key]

    def __delitem__(self, key):
        del self.data[key]


class WritableStore(Store):
    def __setitem__(self, key, value):
        self.data[key] = value


class OddSequence(Sequence):
    """Can delete and assign, but is not a MutableSequence."""

    def __init__(self, *data):
        self.data = list(data)

    def __getitem__(self, index):
        return self.data[index]

    def __len__(self):
        return len(self.data)

    def __delitem__(self, index):
        del self.data[index]

    def __setitem__(self, index, value):
        self.data[index] = value


class WriteOnce(dict):
    def __setitem__(self, key, value):
        raise TypeError('write once')

    def __deepcopy__(self, memo):
        return type(self)(self)


class RaisesAfterWrite(dict):
    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        raise RuntimeError('callback failed')

    def __deepcopy__(self, memo):
        return type(self)(self)


def stores_then_raises(error):
    class Dict(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            raise error

    class List(list):
        def insert(self, index, value):
            super().insert(index, value)
            raise error

        def append(self, value):
            super().append(value)
            raise error

        def __deepcopy__(self, memo):
            return type(self)(self)

    Dict.__deepcopy__ = List.__deepcopy__
    return Dict(), List()


class MakesRoom(collections.deque):
    """Drops its last item when it is full, stores the new one and then raises."""

    def insert(self, index, value):
        if len(self) == self.maxlen:
            self.pop()
        super().insert(index, value)
        raise IndexError('late')


class PlainSubclass(collections.deque):
    pass


class RefusesInsert(list):
    """Bounded by its own rule: raises IndexError and stores nothing."""

    def insert(self, index, value):
        raise IndexError('full')

    def __deepcopy__(self, memo):
        return type(self)(self)


class InstanceInsert(collections.deque):
    """Its insert is set on the instance: stores the value and then raises."""

    def __init__(self, *args):
        super().__init__(*args)

        def insert(index, value):
            collections.deque.insert(self, index, value)
            raise IndexError('late')

        self.insert = insert

    def __deepcopy__(self, memo):
        return type(self)(self, self.maxlen)


@MutableSequence.register
class Proxy:
    """Passes everything on; its type has no insert."""

    def __init__(self, data):
        self.data = data

    def __getattr__(self, name):
        return getattr(self.data, name)

    def __getitem__(self, index):
        return self.data[index]

    def __delitem__(self, index):
        del self.data[index]

    def __len__(self):
        return len(self.data)

    def __deepcopy__(self, memo):
        return type(self)(copy.deepcopy(self.data, memo))


class LookupRaises:
    """Reading a member with a string key raises TypeError."""

    data = [[0]]

    def __getitem__(self, key):
        return self.data[key]


shared = [1, 2]
CASES = {
    # everyday moves that succeed
    'object member to a new name': ({'a': 1, 'b': 2}, [move('/a', '/c')]),
    'object member over another': ({'a': 1, 'b': 2}, [move('/a', '/b')]),
    'array item forward': ([1, 2, 3], [move('/0', '/2')]),
    'array item to the end': ([1, 2, 3], [move('/0', '/-')]),
    'member to its parent': ({'a': {'b': 1}}, [move('/a/b', '/a')]),
    'member to the root': ({'a': [1]}, [move('/a', '')]),
    'onto itself': ({'a': 1}, [move('/a', '/a')]),
    # the add of the move fails
    'array index one too high': ([1, 2, 3], [move('/0', '/3')]),
    'last array item, missing parent': ([1, 2, 3], [move('/2', '/x/y')]),
    'first member, missing parent': ({'a': 1, 'b': 2, 'c': 3}, [move('/a', '/x/y')]),
    'last member, missing parent': ({'a': 1, 'b': 2}, [move('/b', '/x/y')]),
    'null value': ({'a': None, 'l': []}, [move('/a', '/l/1')]),
    'target in a string': ({'a': 1, 's': 'x'}, [move('/a', '/s/0')]),
    'target in a tuple': ({'a': 1, 't': (1,)}, [move('/a', '/t/0')]),
    'target index is a word': ({'a': 1, 'l': []}, [move('/a', '/l/x')]),
    'full bounded deque': ({'a': 1, 'd': collections.deque([1], maxlen=1)}, [move('/a', '/d/0')]),
    'same list under two names': ({'x': shared, 'y': shared}, [move('/x/0', '/y/2')]),
    'store without setitem': ({'s': Store(a=1), 'l': []}, [move('/s/a', '/l/1')]),
    'store with setitem': ({'s': WritableStore(a=1), 'l': []}, [move('/s/a', '/l/1')]),
    'sequence that is not mutable by type': ({'s': OddSequence(1, 2, 3)}, [move('/s/0', '/x/0')]),
    'source refuses writes': ({'s': [WriteOnce(a=1)], 'l': []}, [move('/s/0/a', '/l/1')]),
    'target raises after it wrote': ({'a': 1, 'o': RaisesAfterWrite()}, [move('/a', '/o/b')]),
    'missing member of a defaultdict': ({'d': collections.defaultdict(list), 'l': []}, [move('/d/x', '/l/1')]),
    'ChainMap': ({'c': collections.ChainMap({'a': 1}, {'b': 2}), 'l': []}, [move('/c/a', '/l/1')]),
    # added by the review
    'target in a number': ({'a': 1, 'n': 5}, [move('/a', '/n/x')]),
    'target under null': ({'a': 1, 'n': None}, [move('/a', '/n/x')]),
    'target after the end marker': ({'a': 1, 'l': [1]}, [move('/a', '/l/-/x')]),
    'array index of 25 digits': ({'a': 1, 'l': []}, [move('/a', '/l/' + '9' * 25)]),
    'array index of 5000 digits': ({'a': 1, 'l': []}, [move('/a', '/l/' + '9' * 5000)]),
    'array index 0x': ({'a': 1, 'l': []}, [move('/a', '/l/0x')]),
    'target refuses the value': ({'a': 1, 'o': WriteOnce()}, [move('/a', '/o/b')]),
    'middle array item, index too high': ([1, 2, 3], [move('/1', '/3')]),
    'item into the item that takes its place': ([1, 2, 3], [move('/0', '/1/x')]),
    'object value, missing parent': ({'a': {'b': [1]}}, [move('/a/b', '/x/y')]),
    'from the end marker': ([1, 2], [move('/-', '/0')]),
    'whole document to a member': ({'a': 1}, [move('', '/b')]),
    'whole document onto itself': ({'a': 1}, [move('', '')]),
    'deque as source': ({'d': collections.deque([1, 2, 3])}, [move('/d/1', '/d/3')]),
    'full bounded deque as source': ({'d': collections.deque([1, 2], maxlen=2)}, [move('/d/0', '/x/y')]),
    'Counter as source': ({'c': collections.Counter(a=2, b=1)}, [move('/c/a', '/x/y')]),
    'OrderedDict as source': (collections.OrderedDict(a=1, b=2), [move('/a', '/x/y')]),
    'member of the second map of a ChainMap': ({'c': collections.ChainMap({'a': 1}, {'b': 2})}, [move('/c/b', '/x/y')]),
    'missing parent in a defaultdict': ({'a': 1, 'd': collections.defaultdict(list)}, [move('/a', '/d/x/1')]),
    # other steps around it
    'earlier replace stays': ({'a': 1, 'b': 2}, [{'op': 'replace', 'path': '/b', 'value': 3}, move('/a', '/x/y')]),
    'good move, later test fails': ({'a': 1}, [move('/a', '/b'), FAIL]),
    'two moves, second fails': ([1, 2, 3], [move('/0', '/2'), move('/0', '/3')]),
    # the move fails before it changes anything
    'missing source': ({'a': 1}, [move('/x', '/b')]),
    'source in a tuple': ({'t': (1, 2), 'l': []}, [move('/t/0', '/l/-')]),
    'into its own child': ({'a': {'b': 1}}, [move('/a', '/a/b')]),
    # the other operations
    'copy fails': ({'a': 1}, [{'op': 'copy', 'from': '/a', 'path': '/x/y'}]),
    'add fails': ({'a': 1}, [{'op': 'add', 'path': '/x/y', 'value': 1}]),
    'replace fails': ({'a': 1}, [{'op': 'replace', 'path': '/x', 'value': 1}]),
    'remove fails': ({'a': 1}, [{'op': 'remove', 'path': '/x'}]),
}

# added by respuestas-38: a target that stores the value and then raises an error of the library or IndexError
for error in (IndexError('late'), jsonpatch.JsonPatchConflict('late'), jsonpatch.JsonPointerException('late')):
    kind = type(error).__name__
    CASES['object stores, then ' + kind] = ({'a': 1, 't': stores_then_raises(error)[0]}, [move('/a', '/t/b')])
    CASES['array insert stores, then ' + kind] = ({'a': 1, 't': stores_then_raises(error)[1]}, [move('/a', '/t/0')])
    CASES['array append stores, then ' + kind] = ({'a': 1, 't': stores_then_raises(error)[1]}, [move('/a', '/t/-')])
CASES['array that refuses the insert with IndexError'] = ({'a': 1, 't': RefusesInsert()}, [move('/a', '/t/0')])
CASES['deque that makes room, then IndexError'] = ({'a': 1, 't': MakesRoom([9], 1)}, [move('/a', '/t/0')])
CASES['full deque of a plain subclass'] = ({'a': 1, 't': PlainSubclass([9], 1)}, [move('/a', '/t/0')])
CASES['append to a full bounded deque'] = ({'a': 1, 'd': collections.deque([1], maxlen=1)}, [move('/a', '/d/-')])
CASES['insert into a deque with room'] = ({'a': 1, 'd': collections.deque([1], maxlen=2)}, [move('/a', '/d/0')])
CASES['insert into a deque without bound'] = ({'a': 1, 'd': collections.deque([1])}, [move('/a', '/d/0')])

# added by respuestas-40: insert is not looked up on the type
CASES['deque with insert set on the instance, then IndexError'] = ({'a': 1, 't': InstanceInsert([9])}, [move('/a', '/t/0')])
CASES['insert through a proxy'] = ({'a': 1, 't': Proxy([9])}, [move('/a', '/t/0')])
CASES['append through a proxy'] = ({'a': 1, 't': Proxy([9])}, [move('/a', '/t/-')])
CASES['full deque behind a proxy'] = ({'a': 1, 't': Proxy(collections.deque([9], 1))}, [move('/a', '/t/0')])
CASES['string into a bytearray'] = ({'a': 'x', 't': bytearray(b'z')}, [move('/a', '/t/0')])
CASES['string into an array.array'] = ({'a': 'x', 't': array.array('i', [1])}, [move('/a', '/t/0')])
CASES['lookup of the target raises TypeError'] = ({'a': 1, 't': LookupRaises()}, [move('/a', '/t/0/x')])
CASES['proxy as source, missing parent'] = ({'s': Proxy([1, 2])}, [move('/s/0', '/x/y')])

for name, (source, patch) in CASES.items():
    for mode in ({}, {'in_place': True}, {'in_place': True, 'atomic': True}):
        doc = copy.deepcopy(source)
        try:
            outcome = 'returns ' + show(jsonpatch.apply_patch(doc, patch, **mode))
        except Exception as ex:
            outcome = type(ex).__name__ + ': ' + re.sub(' at 0x[0-9a-f]+', '', str(ex))[:160]
        print('{} [{}]\t{} | doc {}'.format(name, '+'.join(mode) or 'copy', outcome, show(doc)))

# mutants of the repair: each must make a named test fail
FLAG = "        self.reached = True\n        super().{}("
MUTANTS = {
    'setitem does not mark': (FLAG.format('setitem'), "        super().setitem("),
    'append does not mark': (FLAG.format('append'), "        super().append("),
    'insert never marks': ('self.reached = type(container)', 'self.reached = False and type(container)'),
    'insert always marks': ('self.reached = type(container)', 'self.reached = True or type(container)'),
    'every deque refuses before a change': ('type(container) is not collections.deque', 'not isinstance(container, collections.deque)'),
    'the mark is not read': ('if tracker and not tracker.reached:', 'if tracker:'),
    'never put back': ('if tracker and not tracker.reached:', 'if False:'),
    'put back in atomic mode too': ('if tracker and not tracker.reached:', 'if not (tracker and tracker.reached):'),
}
with open('jsonpatch.py', encoding='utf-8') as file:
    original = file.read()
for name, (old, new) in MUTANTS.items():
    if original.count(old) != 1:
        print('mutant: {}\tnot in this version'.format(name))
        continue
    try:
        with open('jsonpatch.py', 'w', encoding='utf-8') as file:
            file.write(original.replace(old, new))
        run = subprocess.run([sys.executable, 'tests.py'], capture_output=True, text=True,
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    finally:
        with open('jsonpatch.py', 'w', encoding='utf-8') as file:
            file.write(original)
    failed = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', run.stderr, re.M)))
    print('mutant: {}\t{}'.format(name, 'killed by ' + ', '.join(failed) if failed else 'SURVIVES, exit {}'.format(run.returncode)))
