"""Lo ya traducido que se puede aprovechar: igual o parecido, y de dónde sale."""
from lnc.motor.translate import key, similar


class Memory:
    def __init__(self):
        self.exact, self.sources = {}, {}  # clave -> [(texto, origen)], original -> clave

    def add(self, source, text, origin):
        source, text = " ".join(source.split()), text.strip()
        if source and text:
            found = self.exact.setdefault(key(source), [])
            self.sources[source] = key(source)
            if text not in [t for t, _ in found]:
                found.append((text, origin))

    def look(self, source, least=.7):
        """[(texto, origen, parecido)]: las traducciones de ese mismo original y, si no hay, la del que más se le parece."""
        source = " ".join(source.split())
        if found := self.exact.get(key(source)):
            return [(text, origin, 1.0) for text, origin in found]
        near = similar(source, self.sources, least)
        return [(text, origin, round(near[1], 2)) for text, origin in self.exact[self.sources[near[0]]]] if near else []
