"""Gramática mientras se escribe: una sola petición viva. Preguntar otra vez corta la anterior y su respuesta ya no llega."""
import http.client
import json
import queue
import socket
import threading
import urllib.parse
from contextlib import suppress

from lnc.motor import grammar

WAIT = {"local": 700, "custom": 900, "premium": 2500, "public": 4000}  # ms tras la última tecla: el gratuito admite 20 por minuto
TIMEOUT = 25


class LiveCheck:
    def __init__(self):
        self.turn, self.connection, self.answers = 0, None, queue.Queue()
        self.lock = threading.Lock()

    def cancel(self):
        """Corta lo que esté en camino."""
        with self.lock:
            self.turn += 1
            connection, self.connection = self.connection, None
        if connection is not None:
            with suppress(OSError, AttributeError):
                connection.sock.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                connection.close()

    def ask(self, texts, base, lang, user="", key="", limit=50_000, picky=False, tag=None):
        """Revisa texts en un hilo; poll da su resultado. tag vuelve con él."""
        self.cancel()
        turn = self.turn

        def work():
            try:
                found = grammar.check(texts, base, lang, user, key, limit, picky=picky, post=lambda b, fields: self._post(turn, b, fields))
                answer = {grammar.key(t): rows for t, rows in zip(texts, found) if rows is not None}, ""
            except grammar.GrammarError as e:
                answer = {}, str(e)
            except Exception as e:  # un hilo no puede llevarse la ventana por delante
                answer = {}, f"No se pudo revisar la gramática: {e or type(e).__name__}"
            if turn == self.turn:
                self.answers.put((turn, tag, *answer))
        threading.Thread(target=work, daemon=True, name="gramática").start()

    def poll(self):
        """(tag, {clave: fallos}, error) de la última pregunta, o None si aún no hay."""
        while True:
            try:
                turn, *answer = self.answers.get_nowait()
            except queue.Empty:
                return None
            if turn == self.turn:
                return tuple(answer)

    def _post(self, turn, base, fields):
        url = urllib.parse.urlsplit(base.rstrip("/") + "/v2/check")
        kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        connection = kind(url.hostname or "", url.port, timeout=TIMEOUT)
        with self.lock:
            if turn != self.turn:
                raise grammar.GrammarError("cancelada")
            self.connection = connection
        try:
            connection.request("POST", url.path, urllib.parse.urlencode(fields).encode("utf-8"),
                               {"Accept": "application/json", "User-Agent": "LightScriptor", "Content-Type": "application/x-www-form-urlencoded"})
            reply = connection.getresponse()
            data = reply.read()
            if reply.status != 200:
                raise grammar.GrammarError("LanguageTool pide esperar: demasiadas peticiones." if reply.status == 429 else
                                           f"LanguageTool respondió con un error ({reply.status}).")
            return json.loads(data)
        except (OSError, ValueError, http.client.HTTPException, AttributeError) as e:
            raise grammar.GrammarError("No se pudo hablar con LanguageTool.") from e
        finally:
            connection.close()
            with self.lock:
                if self.connection is connection:
                    self.connection = None
