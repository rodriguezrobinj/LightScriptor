"""Dibuja páginas en un proceso aparte para los visores: PyMuPDF retiene el GIL y en la ventana cada cambio de página la
paraba. Solo se dibuja lo último pedido; lo anterior, si no ha empezado, no llega a hacerse."""
import multiprocessing
import queue


def _serve(jobs, results):
    parent = multiprocessing.parent_process()
    while True:
        job = None
        try:
            job = jobs.get(timeout=2)
            while True:  # lo que se pidió mientras tanto deja viejo a este
                job = jobs.get_nowait()
        except queue.Empty:
            if job is None:
                if parent is not None and not parent.is_alive():
                    return
                continue
        token, work, args = job
        try:
            results.put((token, work(*args), ""))
        except Exception as e:  # un PDF movido o dañado: el visor lo dice y sigue
            results.put((token, None, str(e) or type(e).__name__))


class Renderer:
    """ask pide un dibujo; poll devuelve (resultado, error) solo si es el del último ask, o None."""

    def __init__(self):
        self.jobs, self.results = multiprocessing.Queue(), multiprocessing.Queue()
        self.proc = multiprocessing.Process(target=_serve, args=(self.jobs, self.results), daemon=True)
        self.proc.start()
        self.token = self.seen = 0

    def ask(self, work, *args):
        self.token += 1
        self.jobs.put((self.token, work, args))

    @property
    def waiting(self):
        return self.seen < self.token

    def poll(self):
        while self.waiting:
            try:
                token, result, error = self.results.get_nowait()
            except queue.Empty:
                if not self.proc.is_alive():
                    self.seen = self.token
                    return None, "El proceso que dibuja las páginas se cerró. Vuelve a abrir la comparación."
                return None
            if token == self.token:
                self.seen = token
                return result, error
        return None

    def close(self):
        if self.proc.is_alive():
            self.proc.terminate()
        for q in (self.jobs, self.results):
            q.close()
            q.cancel_join_thread()
