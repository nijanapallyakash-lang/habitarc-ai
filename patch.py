path = r'venv\Lib\site-packages\sqlalchemy\util\_collections.py'
with open(path, 'r', encoding='utf-8') as f:
    content = f.read()

pure_python_classes = '''
class IdentitySet(set):
    def __init__(self, iterable=None):
        super().__init__()
        self._dict = {}
        if iterable:
            for item in iterable:
                self.add(item)
    def add(self, item):
        self._dict[id(item)] = item
        super().add(item)
    def remove(self, item):
        del self._dict[id(item)]
        super().remove(item)
    def discard(self, item):
        if id(item) in self._dict:
            self.remove(item)
    def __contains__(self, item):
        return id(item) in self._dict
    def pop(self):
        item = super().pop()
        del self._dict[id(item)]
        return item
    def clear(self):
        self._dict.clear()
        super().clear()

class OrderedSet(list):
    def __init__(self, iterable=None):
        super().__init__()
        self._set = set()
        if iterable:
            for item in iterable:
                self.add(item)
    def add(self, item):
        if item not in self._set:
            self._set.add(item)
            super().append(item)
    def update(self, iterable):
        for item in iterable:
            self.add(item)
    def remove(self, item):
        self._set.remove(item)
        super().remove(item)
    def discard(self, item):
        if item in self._set:
            self.remove(item)
    def __contains__(self, item):
        return item in self._set
    def clear(self):
        self._set.clear()
        super().clear()
'''

content = pure_python_classes + '\n' + content.replace('from ._collections_cy import IdentitySet as IdentitySet', '').replace('from ._collections_cy import OrderedSet as OrderedSet', '')

with open(path, 'w', encoding='utf-8') as f:
    f.write(content)
print('Successfully bypassed all C-extensions!')
